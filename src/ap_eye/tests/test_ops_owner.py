"""#233 operations link: stored events carry fingerprinted owners, and the live judgment uses them."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from ap_eye.collector.gateway import to_event
from ap_eye.ops import operations
from ap_eye.ops.live_analysis import OWNER_REASON, retained_input_start, semif_result
from ap_eye.screening.ownership import Ownership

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


if __name__ == "__main__":
    unittest.main()
