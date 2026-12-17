"""#233 operations link: stored events carry fingerprinted owners, and the live judgment uses them."""
from contextlib import nullcontext
from copy import deepcopy
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from ap_eye.collector.gateway import to_event
from ap_eye.model.stage2_generation import FACT_MODEL
from ap_eye.ops import live_analysis, mcp_context, operations, stage2_jobs
from ap_eye.ops.live_analysis import OWNER_REASON, retained_input_start, semif_result
from ap_eye.screening.ownership import Ownership
from ap_eye.tests.sample_rules import fixed_rules
from ap_eye.tests.test_collector_session import FakeES, doc

BASE = datetime(2026, 11, 25, tzinfo=timezone.utc)
# VulnShop (sr33jih/vulnshop): POST /api/auth/login -> {"token", "user": {"id"}}; GET /api/users/:id -> {"user"}
CONFIG = {"owners": {"GET /api/users/{id}": {"owner": "/user/id"}},
          "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}


def record(t, method, path, *, token=None, body=None, status=200):
    response = {"headers": {"content-type": "application/json"}, "body": {"bytes": 80, "logged": "full"}}
    if body is not None:
        response["body"]["content"] = body
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path,
                     "status": status, "request": {"headers": {"authorization": token} if token else {}},
                     "response": response})


def login(t, token, user):  # the login request itself has no Authorization header
    return record(t, "POST", "/api/auth/login",
                  body={"message": "ok", "token": token, "user": {"id": user, "email": f"u{user}@x.test"}})


def read(t, token, user):
    return record(t, "GET", f"/api/users/{user}", token=token,
                  body={"user": {"id": user, "email": f"u{user}@x.test", "credit_card": f"4111-{user}"}})


def normalize(events, ownership=CONFIG, **kwargs):
    with patch.object(operations, "list_apis", return_value=[]):
        return operations.normalize_events(None, events, ownership=Ownership(ownership) if ownership else None,
                                           **kwargs)


class NormalizeTests(unittest.TestCase):
    def test_vulnshop_flow_marks_the_foreign_read(self):
        rows, anonymous = normalize([login(0, "hmac:alice", 5), read(10, "hmac:alice", 5), read(20, "hmac:alice", 6)])
        self.assertEqual(anonymous, 1)  # the login request; its response still linked the token
        self.assertEqual([r["owner_is_other"] for r in rows], [0, 1])
        self.assertEqual([r["owner_status"] for r in rows], ["ok", "ok"])
        self.assertEqual(len(rows[0]["owners"][0]), 24)  # fingerprinted like the actor

    def test_unlinked_token_is_unknown(self):
        rows, _ = normalize([login(0, "hmac:alice", 5), read(10, "hmac:forged", 6)])
        self.assertEqual(rows[0]["owner_is_other"], -1)

    def test_stored_rows_keep_no_raw_values(self):
        rows, _ = normalize([login(0, "hmac:alice", 5), read(10, "hmac:alice", 6)])
        text = json.dumps(rows)
        for raw in ("hmac:alice", "u6@x.test", "4111-6", "credit_card"):
            self.assertNotIn(raw, text)
        # the owner ID itself only as a fingerprint (record_id is a separate, existing field)
        self.assertEqual(rows[0]["owners"], [operations.fingerprint(6)])

    def test_without_configuration_events_are_unchanged(self):
        rows, _ = normalize([login(0, "hmac:alice", 5), read(10, "hmac:alice", 6)], ownership=None)
        self.assertNotIn("owners", rows[0])
        self.assertNotIn("owner_is_other", rows[0])

    def test_logins_carry_over_between_reads(self):
        """Auto ingest reads the log a few lines at a time; the login may be in an earlier read."""
        identity = {}
        normalize([login(0, "hmac:alice", 5)], identity=identity)
        rows, _ = normalize([read(10, "hmac:alice", 6)], identity=identity)
        self.assertEqual(rows[0]["owner_is_other"], 1)
        self.assertNotIn("hmac:alice", json.dumps(identity))

    def test_masked_paths_still_match_the_owner_rules(self):
        """Auto ingest stores unregistered paths as /unmapped; the original path only matches rules."""
        events = [login(0, "hmac:alice", 5), read(10, "hmac:alice", 6)]
        masked = [{**event, "path": "/unmapped"} for event in events]
        rows, _ = normalize(masked, rule_paths=[event["path"] for event in events])
        self.assertEqual((rows[0]["api_id"], rows[0]["owner_is_other"]), ("GET /unmapped", 1))

    def test_identity_is_trimmed_to_the_newest_logins(self):
        identity = {}
        with patch.object(operations, "IDENTITY_LIMIT", 2):
            normalize([login(t, f"hmac:t{t}", t) for t in range(1, 5)], identity=identity)
        self.assertEqual(list(identity.values()), [operations.fingerprint(3), operations.fingerprint(4)])

    def test_configuration_file(self):
        with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": ""}):
            self.assertIsNone(operations.ownership_config())
        with tempfile.TemporaryDirectory() as folder:
            good, bad = os.path.join(folder, "good.json"), os.path.join(folder, "bad.json")
            with open(good, "w", encoding="utf-8") as handle:
                json.dump(CONFIG, handle)
            with open(bad, "w", encoding="utf-8") as handle:
                json.dump({"owners": {"GET /x": {}}}, handle)
            with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": good}):
                self.assertIsNotNone(operations.ownership_config().owner_rule("GET", "/api/users/6"))
            with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": bad}), self.assertRaises(ValueError):
                operations.ownership_config()


    def test_worker_reads_the_configuration_once_not_every_tick(self):
        """#244 리뷰: 워커는 기동 때 받은 설정을 틱마다 그대로 쓴다. 그 뒤에 파일을 옮기거나 깨도
        다시 읽지 않으므로 수집이 멈추지 않고, DB 잠금 안에서 파일을 열지도 않는다."""
        import threading
        from pathlib import Path
        from ap_eye.ops import auto_ingest
        startup = Ownership(CONFIG)
        stopped, seen = threading.Event(), []

        def tick(*_args, **kwargs):
            seen.append(kwargs["ownership"])
            if len(seen) == 3:
                stopped.set()
        with patch.object(auto_ingest, "ingest_once", side_effect=tick),                 patch.object(auto_ingest, "_record_failure"),                 patch.object(auto_ingest, "ownership_config", side_effect=AssertionError("read again")):
            auto_ingest.run_worker("dsn", Path("access.log"), "gateway", stopped, interval=0, ownership=startup)
        self.assertEqual(seen, [startup] * 3)

    def test_server_keeps_the_startup_configuration_for_the_worker(self):
        from ap_eye.ops.server import create_app
        from ap_eye.tests.test_inventory_store import DSN
        with tempfile.TemporaryDirectory() as folder:
            good = os.path.join(folder, "good.json")
            with open(good, "w", encoding="utf-8") as handle:
                json.dump(CONFIG, handle)
            with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": good}):
                app = create_app(DSN, test_source="owner-test")
        self.assertIsNotNone(app.state.ownership.owner_rule("GET", "/api/users/6"))  # file gone, object kept

    def test_cookie_session_login_links_on_the_operations_path(self):
        """#233: Memos (cookie session) through normalize_events, the path the server stores."""
        memos = {"owners": {"GET /api/memo/{id}": {"owner": "/data/creatorId"}},
                 "logins": {"POST /api/auth/signin": {"cookie": "memos_session", "user": "/data/id"}}}

        def event(t, method, path, *, cookie=None, set_cookie=None, body=None):
            return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path,
                             "status": 200, "request": {"headers": {"cookie": cookie} if cookie else {}},
                             "response": {"headers": {"content-type": "application/json",
                                                      **({"set-cookie": set_cookie} if set_cookie else {})},
                                          "body": {"bytes": 60, "logged": "full", "content": body}}})
        identity = {}
        rows, _ = normalize([event(0, "POST", "/api/auth/signin", set_cookie={"memos_session": "hmac:alice-s"},
                                   body={"data": {"id": 1}}),
                             event(10, "GET", "/api/memo/1", cookie={"memos_session": "hmac:alice-s"},
                                   body={"data": {"id": 1, "creatorId": 1}}),
                             event(20, "GET", "/api/memo/6", cookie={"memos_session": "hmac:alice-s"},
                                   body={"data": {"id": 6, "creatorId": 2}})], memos, identity=identity)
        self.assertEqual([row["owner_is_other"] for row in rows], [0, 1])  # the login itself is anonymous
        self.assertEqual(len(identity), 1)
        self.assertNotIn("alice-s", json.dumps(rows) + json.dumps(identity))

class LiveJudgmentTests(unittest.TestCase):
    def test_stored_rows_drive_the_owner_rule(self):
        """A new user reading someone else's profile: suspect without a baseline, named in the reason."""
        rows, _ = normalize([login(0, "hmac:alice", 5), read(10, "hmac:alice", 5), read(20, "hmac:alice", 6)])
        result, _ = semif_result(rows, api_id=rows[-1]["api_id"], actor=rows[-1]["actor"], start=BASE.isoformat(),
                                 seconds=300, coverage_start=BASE.isoformat(),
                                 coverage_end=(BASE + timedelta(seconds=300)).isoformat(), case_id="ops-owner")
        self.assertEqual((result["decision"], result["alert"]), ("suspect", True))
        self.assertTrue(result["reason"].startswith(OWNER_REASON))
        self.assertEqual(result["signals"]["owner_is_other"]["observed"]["owner_other_ratio"], 0.5)

    def test_adding_owner_keys_does_not_look_like_lost_evidence(self):
        """Upgrade: events stored without owner keys match the same requests read again with them."""
        events = [login(0, "hmac:alice", 5), read(10, "hmac:alice", 5), read(20, "hmac:alice", 6)]
        before, _ = normalize(events, ownership=None)
        after, _ = normalize(events)
        first = before[0]["timestamp"]
        unchanged = retained_input_start(first, before, {"events": before})
        self.assertEqual(retained_input_start(first, after, {"events": before}), unchanged)
        # owner_is_other depends on which logins a read saw, not on the request: no loss either
        relinked = [{**row, "owner_is_other": -1} for row in after]
        self.assertEqual(retained_input_start(first, relinked, {"events": after}), unchanged)
        # a request that really disappeared still moves the boundary
        self.assertGreater(retained_input_start(first, after[:1], {"events": after}), unchanged)


class _FakeStage2Conn:
    """In-memory connection for exercising Stage 1 evaluate_import + Stage 2 process_one without Postgres."""

    def __init__(self):
        self.records = {}
        self.audits = []
        self._one = None
        self._all = []

    def transaction(self):
        return nullcontext()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=()):
        self._one = None
        self._all = []
        text = " ".join(sql.split())
        if text.startswith("SELECT id, payload FROM ops_records WHERE kind='analysis'"):
            return self
        if text.startswith("SELECT payload FROM ops_records WHERE kind='ml_model'") or "kind='ml_model'" in text:
            return self
        if text.startswith("INSERT INTO ops_records") and "'analysis'" in text:
            key, username, payload_arg = params[0], params[1], params[2]
            self.records[key] = {"id": key, "kind": "analysis", "username": username, "payload": deepcopy(payload_arg.obj)}
            self._one = {"id": key}
        elif text.startswith("INSERT INTO ops_records") and params[1] == stage2_jobs.KIND:
            key, kind, username, payload = params
            self.records[key] = {"id": key, "kind": kind, "username": username, "payload": deepcopy(payload.obj), "at": BASE}
            self._one = deepcopy(self.records[key])
        elif text.startswith("SELECT id,username,payload FROM ops_records WHERE kind=%s") and params[0] == stage2_jobs.KIND:
            env = params[1]
            for rec in self.records.values():
                if rec["kind"] == stage2_jobs.KIND and rec["payload"].get("environment") == env and rec["payload"].get("state") == "pending":
                    self._one = {"id": rec["id"], "username": rec["username"], "payload": deepcopy(rec["payload"])}
                    break
        elif text.startswith("SELECT payload FROM ops_records WHERE kind='analysis' AND id=%s"):
            rec = self.records.get(params[0])
            self._one = {"payload": deepcopy(rec["payload"])} if rec else None
        elif text.startswith("SELECT id FROM ops_records WHERE kind='analysis' AND id=%s FOR UPDATE"):
            rec = self.records.get(params[0])
            self._one = {"id": rec["id"]} if rec else None
        elif text.startswith("UPDATE ops_records SET payload=%s"):
            payload_arg, key = params[0], params[1]
            self.records[key]["payload"] = deepcopy(payload_arg.obj)
        elif text.startswith("INSERT INTO audit_log"):
            self.audits.append(params)
        return self

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._all


class Stage1AndStage2ConsistencyTests(unittest.TestCase):
    """#259: 1차와 2차(직접/MCP)가 기동 시점 소유자 스냅샷을 공유하며, #288 Active 호환성을 유지한다."""

    def test_stage1_and_stage2_keep_startup_snapshot_after_file_edit(self):
        from ap_eye.tests.test_stage2_connector import CONFIG as MODEL_CONFIG
        v1 = {
            "owners": {"GET /api/docs/{id}": {"owner": "/writer", "owner_only": True}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/memberNo"}},
        }
        v2 = {
            "owners": {"GET /api/docs/{id}": {"owner": "/otherOwner", "owner_only": False}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/otherUser"}},
        }
        token = "hmac:alice-token"
        login_ev = to_event({
            "time": "2026-11-25T00:00:00Z", "method": "POST", "path": "/api/signin", "status": 200,
            "request": {"headers": {}},
            "response": {"headers": {"content-type": "application/json"},
                         "body": {"bytes": 80, "logged": "full", "content": {"jwt": token, "memberNo": 10}}},
        })
        anchor_ev = to_event({
            "time": "2026-11-25T00:00:10Z", "method": "GET", "path": "/api/docs/2", "status": 200,
            "request": {"id": "a" * 32, "headers": {"authorization": token}},
            "response": {"headers": {"content-type": "application/json"},
                         "body": {"bytes": 80, "logged": "full",
                                  "content": {"id": 2, "writer": 20, "otherOwner": 10}}},
        })
        search = FakeES([
            doc(0, "/api/signin", "login", method="POST", body={"jwt": token, "memberNo": 10}),
            doc(0, "/api/docs/2", "a" * 32, auth=token, body={"id": 2, "writer": 20, "otherOwner": 10}),
        ])
        with tempfile.TemporaryDirectory() as folder:
            cfg_path = os.path.join(folder, "ownership.json")
            with open(cfg_path, "w", encoding="utf-8") as handle:
                json.dump(v1, handle)
            with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": cfg_path}):
                startup = operations.ownership_config()
            # 기동 뒤 파일을 v2로 덮어써도 1차와 2차는 기동 시 스냅샷(v1)을 일관되게 쓴다.
            with open(cfg_path, "w", encoding="utf-8") as handle:
                json.dump(v2, handle)

            with patch.dict(os.environ, {
                "AP_EYE_OWNERSHIP": cfg_path,
                "AP_EYE_FIRST_STAGE": "semif",
                "AP_EYE_SESSION_ENRICHMENT": "1",
                "AP_EYE_ES_MCP": "0",
            }):
                with patch.object(operations, "list_apis", return_value=[]):
                    rows, _ = operations.normalize_events(None, [login_ev, anchor_ev], ownership=startup)
                self.assertEqual(rows[0]["owner_is_other"], 1)

                conn = _FakeStage2Conn()
                batch = {
                    "environment": "observed", "source_id": "src-1", "source_name": "test-gw",
                    "events": rows, "ml_requests": [],
                }
                with patch.object(live_analysis, "enqueue") as mock_enqueue:
                    saved = live_analysis.evaluate_import(
                        conn, "batch-1", batch, "ana", fixed_rules(), None, ownership=startup,
                    )
                self.assertEqual(saved, 1)
                analysis_id, analysis_payload = mock_enqueue.call_args.args[1], mock_enqueue.call_args.args[2]
                self.assertTrue(analysis_payload["result"]["alert"])
                self.assertTrue(analysis_payload["result"]["detail"]["owner_rule_triggered"])

                # 2차 직접 경로(stage2_jobs.process_one -> session_context.enrich)
                job_id = "stage2:direct"
                sig = stage2_jobs.source_signature(analysis_payload)
                conn.records[analysis_id] = {"id": analysis_id, "kind": "analysis", "username": "ana", "payload": analysis_payload}
                _, _, route = stage2_jobs.routing_inputs(analysis_payload)
                prepared = stage2_jobs.prepare_routed_input(
                    analysis_payload["rule_result"], analysis_payload["ml_result"], route,
                    semif=analysis_payload["result"], screen=analysis_payload.get("screen"),
                )
                conn.records[job_id] = {
                    "id": job_id, "kind": stage2_jobs.KIND, "username": "ana",
                    "payload": {
                        "analysis_id": analysis_id, "source_signature": sig,
                        "signature_version": stage2_jobs.SIGNATURE_VERSION, "fingerprint": "fp-1",
                        "environment": "observed", "input": prepared, "input_digest": stage2_jobs.digest(prepared),
                        "config": dict(MODEL_CONFIG), "attempt": 1, "first_stage_state": "suspect",
                        "state": "pending", "reason": None, "result": None, "model_calls": 0,
                        "elapsed_seconds": 0, "analyzer_version": stage2_jobs.ANALYZER_VERSION,
                        "validation_error": None, "session_request_id": "a" * 32,
                        "session_required": True, "session_deadline": 10**12,
                        "ownership_snapshot": {
                            "provenance": {"source": "env", "revision": startup.revision},
                            "config": startup.to_dict(),
                        },
                    },
                }
                with patch("ap_eye.ops.session_context.es_search", return_value=search):
                    self.assertTrue(stage2_jobs.process_one(conn, "observed", ownership=startup))
                direct_job = conn.records[job_id]["payload"]
                self.assertEqual(direct_job["state"], "completed")
                self.assertEqual(direct_job["result"]["model"], FACT_MODEL)
                self.assertEqual(direct_job["result"]["analysis"]["decision"], "BOLA")
                self.assertEqual(direct_job["input"]["session"]["ownership_revision"], startup.revision)
                self.assertEqual(direct_job["input"]["session"]["events"][1]["resp"]["owner_is_other"], 1)

                # 2차 MCP 경로(stage2_jobs.process_one -> mcp_context.enrich -> AP_EYE_OWNERSHIP_JSON -> es_mcp)
                os.environ["AP_EYE_ES_MCP"] = "1"
                conn.records[job_id]["payload"]["state"] = "pending"
                conn.records[job_id]["payload"]["input"] = deepcopy(prepared)
                captured_envs = []
                real_mcp_enrich = mcp_context.enrich

                def fake_mcp_enrich(prep, req_id, cfg, trace, *, ownership, evidence_config):
                    from ap_eye.collector.es_mcp import fetch_session
                    captured = {}
                    # mcp_context와 동일하게 AP_EYE_OWNERSHIP 대신 AP_EYE_OWNERSHIP_JSON을 전달하는지 검증
                    def spy_stdio(params):
                        captured.update(params.env or {})
                        raise OSError("stop")
                    with patch("ap_eye.ops.mcp_context.stdio_client", side_effect=spy_stdio):
                        try:
                            real_mcp_enrich(prep, req_id, cfg, {}, backend=object(), ownership=ownership,
                                            evidence_config=evidence_config)
                        except mcp_context.MCPContextError:
                            pass
                    captured_envs.append(captured)
                    policy = "AP_EYE_OWNERSHIP_EVIDENCE_JSON"
                    self.assertEqual(json.loads(captured[policy]), [startup.revision[:12], None])
                    with patch.dict(os.environ, {k: captured[k] for k in ("AP_EYE_OWNERSHIP_JSON", policy)}), \
                         patch("ap_eye.collector.es_mcp.es_search", return_value=search):
                        fetched = fetch_session(req_id)
                    trace.update(status="ok", context_model_calls=1)
                    return {**prep, "schema_version": "ap-eye.stage2-input/2", "session": fetched["session"]}

                with patch("ap_eye.ops.mcp_context.enrich", side_effect=fake_mcp_enrich):
                    self.assertTrue(stage2_jobs.process_one(conn, "observed", ownership=startup))
                mcp_job = conn.records[job_id]["payload"]
                self.assertEqual(mcp_job["state"], "completed")
                self.assertEqual(mcp_job["input"]["session"]["ownership_revision"], startup.revision)
                self.assertNotIn("AP_EYE_OWNERSHIP", captured_envs[0])
                self.assertEqual(mcp_job["input"]["session"]["events"][1]["resp"]["owner_is_other"], 1)

    def test_stage2_jobs_process_one_uses_enqueued_ownership_snapshot(self):
        from ap_eye.tests.test_stage2_connector import Backend, CONFIG as MODEL_CONFIG
        cfg = {
            "owners": {"GET /api/docs/{id}": {"owner": "/writer", "owner_only": True}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/memberNo"}},
        }
        resolved_obj = Ownership(cfg)

        class ChangedActive:
            def __init__(self):
                self.calls = 0

            def resolve(self, _conn):
                self.calls += 1
                raise AssertionError("worker must not read ownership after enqueue")

        active = ChangedActive()
        conn = _FakeStage2Conn()
        analysis_payload = {
            "environment": "observed", "source_id": "s", "source_name": "n", "api_id": "GET /api/docs/{id}",
            "actor": "hmac:a", "start": "2026-11-25T00:00:00Z", "duration_seconds": 300, "batch_id": "b",
            "rules_digest": "d" * 64, "rules_revision": None, "first_stage_selector": "rules",
            "input_digest": "i" * 64, "result": {"status": "ok", "alert": True, "decision": "suspect"},
            "rule_result": {"status": "ok", "alert": True, "decision": "suspect", "observed": {"requests": 2}},
            "ml_result": {"status": "not_run"}, "window_verified": False, "anchor_request_id": "a" * 32,
        }
        sig = stage2_jobs.source_signature(analysis_payload)
        conn.records["a-1"] = {"id": "a-1", "kind": "analysis", "username": "ana", "payload": analysis_payload}
        _, _, route = stage2_jobs.routing_inputs(analysis_payload)
        prepared = stage2_jobs.prepare_routed_input(analysis_payload["rule_result"], analysis_payload["ml_result"], route)
        conn.records["job-active"] = {
            "id": "job-active", "kind": stage2_jobs.KIND, "username": "ana",
            "payload": {
                "analysis_id": "a-1", "source_signature": sig,
                "signature_version": stage2_jobs.SIGNATURE_VERSION, "fingerprint": "fp-2",
                "environment": "observed", "input": prepared, "input_digest": stage2_jobs.digest(prepared),
                "config": dict(MODEL_CONFIG), "attempt": 1, "first_stage_state": "suspect",
                "state": "pending", "reason": None, "result": None, "model_calls": 0,
                "elapsed_seconds": 0, "analyzer_version": stage2_jobs.ANALYZER_VERSION,
                "validation_error": None, "session_request_id": "a" * 32,
                "session_required": True, "session_deadline": 10**12,
                "ownership_snapshot": {
                    "provenance": {"source": "saved", "version": "ver-1", "revision": resolved_obj.revision},
                    "config": resolved_obj.to_dict(),
                },
            },
        }
        seen_ownerships = []

        def fake_enrich(prep, _req_id, *, ownership=None, evidence_config=None):
            self.assertEqual(evidence_config, (resolved_obj.revision[:12],))
            seen_ownerships.append(ownership)
            return {**prep, "schema_version": "ap-eye.stage2-input/2",
                    "session": {"schema_version": "ap-eye.session-summary/1", "events": []}}

        with patch.dict(os.environ, {"AP_EYE_ES_MCP": "0"}), \
             patch("ap_eye.ops.session_context.enrich", side_effect=fake_enrich):
            self.assertTrue(stage2_jobs.process_one(conn, "observed", backend=Backend(), ownership=active))
        self.assertEqual(active.calls, 0)
        self.assertEqual(len(seen_ownerships), 1)
        self.assertEqual((seen_ownerships[0].revision, seen_ownerships[0].to_dict()),
                         (resolved_obj.revision, resolved_obj.to_dict()))

    def test_server_create_app_passes_active_ownership_to_stage2_worker(self):
        from fastapi.testclient import TestClient
        from ap_eye.ops.server import _run_stage2_after_gate, create_app
        from ap_eye.tests.test_inventory_store import DSN
        with tempfile.TemporaryDirectory() as folder:
            good = os.path.join(folder, "good.json")
            with open(good, "w", encoding="utf-8") as handle:
                json.dump(CONFIG, handle)
            with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": good, "AP_EYE_AUTO_INGEST": "0"}):
                app = create_app(DSN, test_source="owner-test")
        captured = []

        class FakeThread:
            def __init__(self, target=None, args=(), kwargs=None, **_rest):
                captured.append((target, args, dict(kwargs or {})))

            def start(self):
                pass

            def join(self, timeout=None):
                pass

        with patch("ap_eye.ops.server.connect", return_value=_FakeStage2Conn()), \
             patch("ap_eye.ops.auth.ensure_schema"), \
             patch.object(app.state.artex_runs, "recover"), \
             patch.object(app.state.artex_runs, "close"), \
             patch("ap_eye.ops.server.threading.Thread", side_effect=FakeThread):
            with TestClient(app):
                pass

        self.assertEqual(len(captured), 1)
        self.assertIs(captured[0][0], _run_stage2_after_gate)
        self.assertIs(captured[0][1][0], stage2_jobs.run_worker)
        self.assertIs(captured[0][2]["ownership"], app.state.active_ownership)


if __name__ == "__main__":
    unittest.main()
