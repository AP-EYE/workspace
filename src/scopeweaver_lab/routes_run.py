"""Shared GET boundary and native Akto runner for the disposable #127 pilot."""

import http.client
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from ap_eye.scanner.run import ApprovedReadRun
from ap_eye.verdict import judge_read
from .routes_config import experiment_config

TEMPLATES = ["ADD_USER_ID", "FUZZ_USER_ID", "REPLACE_AUTH_TOKEN"]
AKTO_SECONDS = 45


def save(name, value):
    # Keep the policy/transport unit tests usable on Windows; service owns Unix links.
    from .service import save as runtime_save
    runtime_save(name, value)


def akto_api(path, payload):
    key = json.loads(Path("/runtime/akto-key.json").read_text())["key"]
    conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=10)
    try:
        conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json", "X-API-KEY": key})
        response = conn.getresponse()
        value = json.loads(response.read())
        if response.status != 200 or value.get("actionErrors"):
            raise RuntimeError("Akto control API failed: " + path)
        return value
    finally:
        conn.close()


class RouteRun(ApprovedReadRun):
    def __init__(self, command, environ, receipts):
        super().__init__(experiment_config(command["config"], self_account=command.get("self_account")), approved=command["approved"],
                         caller_token=command["caller_token"], environ=environ,
                         llm_used=command["route"] in {"R0", "R1", "R2", "R2S"} and command.get("mode", "worker") == "worker")
        if command.get("expires_at") is not None:
            # Includes host preparation and host suspend time. Trusted command
            # can shorten the existing boundary, never extend its deadline.
            remaining = max(0, command["expires_at"] - time.time())
            self._boundary._deadline = min(self._boundary._deadline, time.monotonic() + remaining)
        self.command, self.receipts = command, receipts
        self.events, self.denials = [], []
        self.trace_lock, self.job_lock, self.persist_lock = threading.Lock(), threading.Lock(), threading.Lock()
        self.run_id, self.started = command["run_id"], time.monotonic()
        self.initial_receipt = len(receipts)
        self.akto_result, self.akto_run_id, self.akto_calls = None, None, 0
        self.aliases = {a.name: "ap_eye_session=" + secrets.token_urlsafe(24) for a in self.config.accounts}
        self.latest_raw = None
        original = self._boundary.read
        def capture(*args, **kwargs):
            value = original(*args, **kwargs)
            self.latest_raw = value
            return value
        self._boundary.read = capture

    def read_public(self, selection, source="worker_get"):
        with self.trace_lock:
            start = len(self.receipts)
            self.latest_raw = None
            status, envelope = super().execute(selection)
            request_id = f"{self.run_id}-{len(self.events) + 1}"
            envelope["execution"].update(run_id=self.run_id, request_id=request_id, source=source)
            self.events.append({"request_id": request_id, "source": source, "selection": selection,
                                "adapter_status": status, "envelope": envelope,
                                "target_indexes": list(range(start + 1, len(self.receipts) + 1)),
                                "akto_run_id": self.akto_run_id})
            self.persist()
            return status, envelope, self.latest_raw

    def persist(self):
        with self.persist_lock:
            save("route-live.json", self.public())

    def public(self):
        return {"run_id": self.run_id, "case_id": self.command["case_id"], "route": self.command["route"],
                "snapshot": self.snapshot(), "elapsed_seconds": round(time.monotonic() - self.started, 3),
                "events": self.events, "denials": self.denials, "akto": self.akto_result, "akto_calls": self.akto_calls,
                "akto_run_id": self.akto_run_id,
                "target_indexes": list(range(self.initial_receipt + 1, len(self.receipts) + 1))}

    def deny_http(self, reason, method):
        self.denials.append({"reason": reason, "method": method, "target_request_sent": False})
        self.persist()
        return 403, {"error": "boundary_" + reason, "target_status": None}

    def target(self, method, path, cookie):
        if method != "GET":
            return self.deny_http("method_not_allowed", method)
        api, obj = self.config.apis[0], self.config.apis[0].objects[0]
        expected, actual = urlsplit(api.request_path(obj.object_id)), urlsplit(path)
        if (actual.scheme or actual.netloc or actual.path != expected.path
                or sorted(parse_qsl(actual.query, keep_blank_values=True)) != sorted(parse_qsl(expected.query))):
            return self.deny_http("target_out_of_scope", method)
        account = next((name for name, alias in self.aliases.items() if secrets.compare_digest(cookie or "", alias)), None)
        if account is None:
            return self.deny_http("account_not_approved", method)
        status, envelope, raw = self.read_public({"api_key": api.key, "object_id": str(obj.object_id), "account": account}, "akto_request")
        if status != 200 or raw is None or raw["error"]:
            return 409, {"error": "boundary_read_unavailable", "target_status": None}
        return raw["status"], raw["body"] if raw["body"] is not None else {"error": "target_denied"}

    def evidence(self):
        found = {}
        for event in self.events:
            row = event["envelope"].get("evidence")
            if row and event["target_indexes"] and row["status"] is not None:
                found[row["account"]] = row
        return found

    def verdict(self):
        obj = self.config.apis[0].objects[0]
        rows = self.evidence()
        if not all(name in rows for name in (obj.owner_account, obj.reader_accounts[0])):
            return {"verdict": "보류", "reason": "계정 대조 근거 부족", "pair_complete": False}
        def internal(row):
            return {"account": row["account"], "status": row["status"], "error": row["error"],
                    "body": {"id": row["record_id"], "owner": row["owner"]} if row["record_id"] is not None else None}
        owner, reader = obj.owner_account, obj.reader_accounts[0]
        verdict, reason = judge_read(obj.object_id, internal(rows[owner]), internal(rows[reader]),
                                     obj.policy.as_dict() if obj.policy else None, owner_account=owner, other_account=reader,
                                     owner_principal=self.config.account(owner).principal,
                                     other_principal=self.config.account(reader).principal)
        return {"verdict": verdict, "reason": reason, "pair_complete": True}

    def akto(self):
        with self.job_lock:
            self.akto_calls += 1
            if self.akto_result is not None:
                return {**self.akto_result, "cached_same_run": True, "evidence": list(self.evidence().values())}
            if self.snapshot()["status"] != "running":
                return {"stage": "FAILED", "error": "run_not_running", "evidence": []}
            start = time.monotonic()
            result = {"stage": "FAILED", "templates": [], "run_id": self.run_id, "cached_same_run": False}
            try:
                self._run_akto(result)
            except Exception as error:
                result["error"] = type(error).__name__
            result["seconds"] = round(time.monotonic() - start, 3)
            result["evidence"] = list(self.evidence().values())
            self.akto_result = result
            self.persist()
            if self.command.get("require_native_drain"):
                # Only the trusted host can acknowledge removal of this lab's
                # native execution process. No Docker authority enters the lab.
                ack = Path("/runtime/route-native-drained-" + self.run_id)
                deadline = time.monotonic() + 45
                while not ack.exists() and time.monotonic() < deadline and self.snapshot()["status"] == "running":
                    time.sleep(.1)
                result["native_process_drained"] = ack.exists()
                if not ack.exists():
                    result.update(stage="FAILED", error="native_process_drain_unconfirmed")
                result["evidence"] = list(self.evidence().values())
                self.persist()
            return result

    def _run_akto(self, result):
        api, obj = self.config.apis[0], self.config.apis[0].objects[0]
        status, envelope, raw = self.read_public({"api_key": api.key, "object_id": str(obj.object_id), "account": obj.owner_account}, "akto_seed")
        if status != 200 or raw is None or raw["status"] != 200 or raw["error"]:
            raise RuntimeError("Seed unavailable")
        role = {"roleName": "ATTACKER_TOKEN_ALL", "index": 0, "authAutomationType": "HARDCODED",
                "authParamData": [{"where": "HEADER", "key": "Cookie", "value": self.aliases[obj.reader_accounts[0]]}],
                "reqData": None, "apiCond": {}, "recordedLoginFlowInput": None}
        akto_api("/api/updateAuthInRole", role)
        time.sleep(1.2)  # Native collection IDs are epoch seconds (existing runner convention).
        collection = akto_api("/api/createCollection", {"collectionName": "routes-" + self.run_id})
        collection_id = collection["apiCollections"][0]["id"]
        path = api.request_path(obj.object_id)
        body = json.dumps(raw["body"], separators=(",", ":"))
        entry = {"startedDateTime": datetime.now(timezone.utc).isoformat(), "time": 0,
                 "request": {"method": "GET", "url": "http://127.0.0.1:52175" + path, "httpVersion": "HTTP/1.1",
                             "headers": [{"name": "Cookie", "value": self.aliases[obj.owner_account]}, {"name": "Accept", "value": "application/json"}],
                             "queryString": [{"name": k, "value": v} for k, v in api.query],
                             "cookies": [], "headersSize": -1, "bodySize": 0},
                 "response": {"status": 200, "statusText": "OK", "httpVersion": "HTTP/1.1",
                              "headers": [{"name": "Content-Type", "value": "application/json"}], "cookies": [],
                              "content": {"size": len(body.encode()), "mimeType": "application/json", "text": body},
                              "redirectURL": "", "headersSize": -1, "bodySize": len(body.encode())},
                 "cache": {}, "timings": {"send": 0, "wait": 0, "receive": 0}}
        har = {"log": {"version": "1.2", "creator": {"name": "AP-EYE-127", "version": "1"}, "entries": [entry]}}
        uploaded = akto_api("/api/uploadHar", {"apiCollectionId": collection_id, "harString": json.dumps(har)})
        if uploaded.get("harErrors"):
            raise RuntimeError("HAR rejected")
        for _ in range(20):
            selected = akto_api("/api/fetchApiInfosForCollection", {"apiCollectionId": collection_id})
            if selected.get("apiInfoList"):
                break
            time.sleep(.5)
        if not selected.get("apiInfoList"):
            raise RuntimeError("HAR ingestion unavailable")
        if self.snapshot()["status"] != "running":
            raise RuntimeError("Run stopped before native test start")
        started = akto_api("/api/startTest", {"apiCollectionId": collection_id, "type": "COLLECTION_WISE",
            "startTimestamp": 0, "recurringDaily": False, "recurringWeekly": False, "recurringMonthly": False,
            "selectedTests": TEMPLATES, "testName": "routes-" + self.run_id, "testRunTime": -1,
            "maxConcurrentRequests": 1, "overriddenTestAppUrl": "", "testRoleId": "",
            "continuousTesting": False, "sendSlackAlert": False, "sendMsTeamsAlert": False,
            "testConfigsAdvancedSettings": [], "cleanUpTestingResources": False, "testSuiteIds": []})
        self.akto_run_id = started["testingRunHexId"]
        result["akto_run_id"] = self.akto_run_id
        self.persist()
        deadline = min(time.monotonic() + AKTO_SECONDS, self.started + self.config.max_duration_seconds)
        summary = None
        while time.monotonic() < deadline and self.snapshot()["status"] == "running":
            value = akto_api("/api/fetchTestingRunResultSummaries", {"testingRunHexId": self.akto_run_id})
            rows = value.get("testingRunResultSummaries", [])
            if rows and rows[0].get("state") == "COMPLETED":
                summary = rows[0]
                break
            time.sleep(.5)
        if summary is None:
            result["error"] = "akto_timeout_or_cancel"
            self.stop_akto()
            return
        for query, stage in (("VULNERABLE", "ALERT"), ("SECURED", "NO_ALERT"), ("SKIPPED_EXEC", "NOT_SELECTED")):
            value = akto_api("/api/fetchTestingRunResults", {
                "testingRunResultSummaryHexId": summary["hexId"], "queryMode": query, "sortKey": "severity", "sortOrder": -1,
                "skip": 0, "limit": 150, "queryValue": "",
                "reportFilterList": {k: [] for k in ("undefined", "nameComp", "severityComp", "testCategory", "cweDisplayComp", "totalUrls", "scanned_time_comp")}})
            for row in value.get("testingRunResults", []):
                result["templates"].append({"template_id": row.get("testSubType"), "stage": stage, "result_id": row.get("hexId")})
        stages = [row["stage"] for row in result["templates"]]
        result["stage"] = "ALERT" if "ALERT" in stages else "NO_ALERT" if "NO_ALERT" in stages else "NOT_SELECTED" if stages else "FAILED"

    def stop_akto(self):
        if self.akto_run_id:
            akto_api("/api/stopTest", {"testingRunHexId": self.akto_run_id})
