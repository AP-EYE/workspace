"""Real HTTP ingress checks: all agents/retries share one persistent budget."""

import http.client
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scopeweaver_lab.model_budget import DEFAULT_MAX_LLM_CALLS, ModelCallBudget, make_handler


RUN = "a" * 24


class ModelCallBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "budget.sqlite3"
        self.budget = ModelCallBudget(self.path)
        self.receipts = []
        receipts = self.receipts

        class Model(BaseHTTPRequestHandler):
            def respond(self):
                receipts.append((self.command, self.path))
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                raw = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = respond

            def log_message(self, *_):
                pass

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        self.proxy = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.budget, upstream_port=self.upstream.server_port))
        self.threads = []
        for server in (self.upstream, self.proxy):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.threads.append(thread)

    def tearDown(self):
        for server in (self.proxy, self.upstream):
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join()
        self.temp.cleanup()

    def request(self, path="/v1/chat/completions", *, method="POST", agent="worker"):
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=10)
        try:
            conn.request(method, path, json.dumps({"agent": agent, "stream": False}) if method == "POST" else None,
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_default_is_high_but_finite_and_invalid_limits_fail(self):
        self.assertEqual(self.budget.arm(RUN)["max_calls"], 10_000)
        self.assertEqual(DEFAULT_MAX_LLM_CALLS, 10_000)
        for limit in (0, -1, True, 1.5, "10000", 1_000_000_001):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.budget.arm("b" * 24, limit)

    def test_unarmed_and_disabled_executor_never_reach_model(self):
        self.assertEqual(self.request()[0], 409)
        self.budget.arm(RUN, enabled=False)
        self.assertEqual(self.request()[0], 409)
        self.assertEqual(self.receipts, [])
        self.assertEqual(self.budget.snapshot(RUN)["admitted_calls"], 0)

    def test_worker_planner_goals_and_retry_share_limit(self):
        self.budget.arm(RUN, 3)
        for agent in ("worker", "planner", "goals"):
            self.assertEqual(self.request(agent=agent)[0], 200)
        status, body = self.request(agent="worker-retry")
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], "llm_call_budget_exceeded")
        self.assertEqual(len(self.receipts), 3)
        self.assertEqual(self.budget.snapshot(RUN)["denied_calls"], 1)
        self.assertEqual(self.budget.snapshot(RUN)["limit_denials"], 1)
        self.budget.close(RUN)
        self.assertEqual(self.request()[0], 409)
        self.assertEqual(self.budget.snapshot(RUN)["limit_denials"], 1)

    def test_concurrent_connections_cannot_overshoot(self):
        self.budget.arm(RUN, 3)
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(lambda _: self.request()[0], range(12)))
        self.assertEqual(statuses.count(200), 3)
        self.assertEqual(statuses.count(429), 9)
        self.assertEqual(len(self.receipts), 3)

    def test_new_controller_instance_and_reused_run_cannot_reset(self):
        self.budget.arm(RUN, 1)
        self.assertEqual(self.request()[0], 200)
        restored = ModelCallBudget(self.path)
        self.assertFalse(restored.admit()[0])
        with self.assertRaises(ValueError):
            restored.arm(RUN, 10000)
        restored.close(RUN)
        with self.assertRaises(ValueError):
            restored.arm(RUN, 1)
        self.assertEqual(self.request()[0], 409)
        self.assertEqual(len(self.receipts), 1)

    def test_next_run_gets_own_budget_and_old_run_stays_closed(self):
        self.budget.arm(RUN, 1)
        self.assertEqual(self.request()[0], 200)
        self.budget.arm("b" * 24, 2)
        self.assertFalse(self.budget.snapshot(RUN)["active"])
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.budget.snapshot("b" * 24)["admitted_calls"], 1)

    def test_health_is_not_counted_and_unknown_or_control_paths_are_denied(self):
        self.budget.arm(RUN, 1)
        self.assertEqual(self.request("/health", method="GET")[0], 200)
        for path in ("/budget/reset", "/v1/chat/completions?reset=1", "/tokenize", "http://elsewhere.invalid/v1/chat/completions"):
            self.assertEqual(self.request(path)[0], 403)
        self.assertEqual(self.budget.snapshot(RUN)["admitted_calls"], 0)
        self.assertEqual(self.receipts, [("GET", "/health")])

    def test_upstream_failure_consumes_budget(self):
        self.budget.arm(RUN, 1)
        self.upstream.shutdown()
        self.upstream.server_close()
        self.assertEqual(self.request()[0], 502)
        self.assertEqual(self.request()[0], 429)
        self.assertEqual(self.budget.snapshot(RUN)["admitted_calls"], 1)


if __name__ == "__main__":
    unittest.main()
