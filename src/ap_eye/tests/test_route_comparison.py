"""Real local transport checks for the shared experimental Akto/Worker boundary."""

import json
import secrets
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from scopeweaver_lab.routes_cases import cases, configuration
from scopeweaver_lab.routes_run import RouteRun


class RouteComparisonTests(unittest.TestCase):
    def setUp(self):
        self.receipts = []
        receipts = self.receipts
        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                receipts.append({"method": self.command, "path": self.path})
                data = json.dumps({"data": [{"id": 6, "creatorId": 2, "content": "private-content"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.saved = patch("scopeweaver_lab.routes_run.save")
        self.saved.start()

    def tearDown(self):
        self.saved.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def run_case(self, *, requests=2, approved=True):
        config = configuration(cases()[4], requests=requests)
        config["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        command = {"config": config, "approved": approved, "caller_token": secrets.token_urlsafe(48),
                   "case_id": "C05", "run_id": "test", "route": "R1"}
        return RouteRun(command, {"AP_EYE_MEMOS_ALICE_COOKIE": "real=alice-private",
                                  "AP_EYE_MEMOS_BOB_COOKIE": "real=bob-private"}, self.receipts)

    def test_rejects_unapproved_before_network(self):
        with self.assertRaises(ValueError):
            self.run_case(approved=False)
        self.assertEqual(self.receipts, [])

    def test_native_and_worker_share_budget_and_stop(self):
        run = self.run_case()
        path = "/api/memo?creatorId=2&visibility=PRIVATE"
        code, _, _ = run.read_public({"api_key": "read", "object_id": "6", "account": "bob"}, "akto_seed")
        self.assertEqual(code, 200)
        self.assertEqual(run.target("GET", path, run.aliases["alice"])[0], 200)
        self.assertEqual(run.verdict()["verdict"], "BOLA")
        code, row, _ = run.read_public({"api_key": "read", "object_id": "6", "account": "bob"})
        self.assertEqual(code, 409)
        self.assertIsNone(row["evidence"]["status"])
        self.assertEqual(len(self.receipts), 2)
        run.finish()
        self.assertEqual(run.target("GET", path, run.aliases["alice"])[0], 409)
        self.assertEqual(len(self.receipts), 2)

    def test_native_write_path_account_denials_do_not_reach_target(self):
        run = self.run_case()
        valid = "/api/memo?creatorId=2&visibility=PRIVATE"
        for method, path, cookie in [
            ("POST", valid, run.aliases["bob"]), ("GET", valid, "real=bob-private"),
            ("GET", valid, ""), ("GET", "http://example.invalid" + valid, run.aliases["bob"]),
            ("GET", valid + "&creatorId=2", run.aliases["bob"]),
            ("GET", "/api/memo/../user", run.aliases["bob"]),
        ]:
            self.assertEqual(run.target(method, path, cookie)[0], 403)
        self.assertEqual(self.receipts, [])
        self.assertEqual(len(run.denials), 6)

    def test_no_alert_and_repeated_tool_never_create_missing_evidence(self):
        run = self.run_case()
        def native(result):
            run.read_public({"api_key": "read", "object_id": "6", "account": "bob"}, "akto_seed")
            result["stage"] = "NO_ALERT"
        with patch.object(run, "_run_akto", side_effect=native) as job:
            first, second = run.akto(), run.akto()
        self.assertEqual(job.call_count, 1)
        self.assertFalse(first["cached_same_run"])
        self.assertTrue(second["cached_same_run"])
        self.assertEqual(len(self.receipts), 1)
        self.assertEqual(run.verdict()["verdict"], "보류")
        public = json.dumps(run.public())
        self.assertNotIn("alice-private", public)
        self.assertNotIn("bob-private", public)
        self.assertNotIn("private-content", public)
        self.assertNotIn("ap_eye_session", public)

    def test_deadline_is_shared_with_native_egress(self):
        run = self.run_case()
        run._boundary._deadline = 0
        code, body = run.target("GET", "/api/memo?creatorId=2&visibility=PRIVATE", run.aliases["alice"])
        self.assertEqual(code, 409)
        self.assertIsNone(body["target_status"])
        self.assertEqual(self.receipts, [])

    def test_host_deadline_includes_preparation_and_cannot_be_extended(self):
        config = configuration(cases()[4])
        config["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        command = {"config": config, "approved": True, "caller_token": secrets.token_urlsafe(48),
                   "case_id": "C05", "run_id": "test", "route": "R0", "expires_at": time.time() - 1}
        run = RouteRun(command, {"AP_EYE_MEMOS_ALICE_COOKIE": "real=alice-private",
                                "AP_EYE_MEMOS_BOB_COOKIE": "real=bob-private"}, self.receipts)
        status, _, _ = run.read_public({"api_key": "read", "object_id": "6", "account": "bob"})
        self.assertEqual(status, 409)
        self.assertEqual(self.receipts, [])

    def test_self_control_native_and_worker_cannot_select_other_account(self):
        config = configuration(cases()[4])
        config["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        command = {"config": config, "approved": True, "caller_token": secrets.token_urlsafe(48),
                   "case_id": "C09", "run_id": "self", "route": "R1", "self_account": "bob"}
        run = RouteRun(command, {"AP_EYE_MEMOS_BOB_COOKIE": "real=bob-private"}, self.receipts)
        self.assertEqual(set(run.aliases), {"bob"})
        self.assertEqual(run.read_public({"api_key": "read", "object_id": "6", "account": "alice"})[0], 403)
        self.assertEqual(self.receipts, [])
        self.assertEqual(run.read_public({"api_key": "read", "object_id": "6", "account": "bob"})[0], 200)
        self.assertEqual(run.verdict()["verdict"], "정상")
        self.assertTrue(run.verdict()["pair_complete"])


if __name__ == "__main__":
    unittest.main()
