"""Real HTTP calls verify approval, shared budgets, lifecycle and public evidence."""

import http.client
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from ap_eye.guard import ScopeDenied
from ap_eye.scanner.http import LocalReadAdapter, _Server
from ap_eye.scanner.run import ApprovedReadRun
from ap_eye.targets import parse_config
from ap_eye.tests.test_configured_scan import SECRETS, configuration


SELECTION = {"api_key": "notes", "object_id": 9, "account": "writer"}


class AdapterHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.received = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                cls.received.append((self.command, self.path, dict(self.headers)))
                status, body, extra = cls.reply(self.path, self.headers)
                if status is None:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(raw)))
                    for name, value in extra.items():
                        self.send_header(name, value)
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass

            do_POST = do_PUT = do_DELETE = do_GET

            def log_message(self, *_args):
                pass

        cls.target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
        cls.target_thread = threading.Thread(target=cls.target.serve_forever, daemon=True)
        cls.target_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.target.shutdown()
        cls.target.server_close()
        cls.target_thread.join()

    def setUp(self):
        self.received.clear()
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": 42}}, {})
        self.data = configuration(self.target.server_port)
        self.token = secrets.token_urlsafe(32)

    def start(self, *, data=None, environ=None):
        run = ApprovedReadRun(parse_config(data or self.data), approved=True, caller_token=self.token,
                              environ=SECRETS if environ is None else environ, llm_used=False)
        adapter = LocalReadAdapter(run).__enter__()
        self.addCleanup(adapter.close)
        return run, adapter

    def request(self, adapter, selection=None, *, token=None, method="POST", path=None, raw=None, headers=None):
        url = urlsplit(adapter.url)
        body = raw if raw is not None else json.dumps(SELECTION if selection is None else selection).encode()
        request_headers = {"Content-Type": "application/json"}
        credential = self.token if token is None else token
        if credential:
            request_headers["Authorization"] = "Bearer " + credential
        request_headers.update(headers or {})
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
        try:
            connection.request(method, path or url.path, body=body, headers=request_headers)
            response = connection.getresponse()
            raw_result = response.read()
            return response.status, json.loads(raw_result) if raw_result else {}
        finally:
            connection.close()

    def framed_request(self, adapter, extra, *, raw=None):
        url = urlsplit(adapter.url)
        body = raw or json.dumps(SELECTION).encode()
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
        try:
            connection.putrequest("POST", url.path, skip_host=True, skip_accept_encoding=True)
            for name, value in [("Host", url.netloc), ("Authorization", "Bearer " + self.token),
                                ("Content-Type", "application/json"), ("Content-Length", str(len(body))), *extra]:
                connection.putheader(name, value)
            connection.endheaders(body)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_unapproved_or_invalid_credentials_send_zero_target_requests(self):
        config = parse_config(self.data)
        with self.assertRaises(ScopeDenied):
            ApprovedReadRun(config, caller_token=self.token, environ=SECRETS)
        for env in ({}, {**SECRETS, "TEST_READER": SECRETS["TEST_OWNER"]}):
            with self.assertRaises(ValueError):
                ApprovedReadRun(config, approved=True, caller_token=self.token, environ=env)
        for token in ("", "short", "x" * 43 + "\n", "한" * 43):
            with self.assertRaises(ValueError):
                ApprovedReadRun(config, approved=True, caller_token=token, environ=SECRETS)
        self.assertEqual(self.received, [])

    def test_two_accounts_use_get_and_the_shared_five_field_contract(self):
        self.data["apis"][0]["objects"][0]["id"] = "9"
        run, adapter = self.start()
        rows = []
        for name in ("writer", "reader"):
            status, value = self.request(adapter, {**SELECTION, "account": name})
            self.assertEqual(status, 200)
            self.assertEqual(value["context"], {"api_key": "notes", "api_id": "GET /notes/{id}", "record_id": "9"})
            self.assertEqual(value["evidence"], {"account": name, "status": 200, "record_id": 9,
                                                "owner": "42", "error": None})
            self.assertNotIn("verdict", value)
            rows.append(value)
        self.assertEqual(rows[-1]["execution"], {"evidence_version": 1, "scanner": "get_adapter",
                                                 "adapter_version": "1", "llm_used": False})
        self.assertEqual(run.snapshot()["requests_sent"], 2)
        self.assertEqual([(m, p) for m, p, _ in self.received], [("GET", "/notes/9")] * 2)
        self.assertEqual([h["Authorization"] for _, _, h in self.received],
                         ["Bearer " + SECRETS[key] for key in ("TEST_OWNER", "TEST_READER")])
        self.assertNotIn(self.token, json.dumps(self.received))

    def test_missing_wrong_or_previous_run_token_cannot_select_a_run(self):
        _, adapter = self.start()
        for token in ("", "wrong", secrets.token_urlsafe(32)):
            self.assertEqual(self.request(adapter, token=token), (401, {"error": "unauthorized"}))
        self.assertEqual(self.request(adapter, {**SELECTION, "run_id": "approved-run", "approved": True})[0], 400)
        old_token = self.token
        self.token = secrets.token_urlsafe(32)
        _, other_adapter = self.start()
        self.assertEqual(self.request(other_adapter, token=old_token)[0], 401)
        self.assertEqual(self.received, [])

    def test_model_cannot_override_url_headers_method_approval_or_limits(self):
        _, adapter = self.start()
        changes = {"url": "http://127.0.0.1:1/secret", "headers": {"Authorization": "secret"},
                   "method": "POST", "approved": True, "run_id": "forged", "max_requests": 999,
                   "max_duration_seconds": 999, "config": self.data, "llm_used": False}
        for key, value in changes.items():
            with self.subTest(key=key):
                self.assertEqual(self.request(adapter, {**SELECTION, key: value})[0], 400)
        self.assertEqual(self.received, [])

    def test_strict_json_and_identifier_types_reject_ambiguous_inputs(self):
        _, adapter = self.start()
        for value in (None, True, 9.0, [], {}, "../9", "9\n", "x" * 129):
            with self.subTest(value=value):
                self.assertEqual(self.request(adapter, {**SELECTION, "object_id": value})[0], 400)
        for value in ({}, [], {**SELECTION, "api_key": []}, {**SELECTION, "account": 1}):
            self.assertEqual(self.request(adapter, value)[0], 400)
        for raw in (b'{"account":"reader","account":"writer","api_key":"notes","object_id":9}',
                    b'{"api_key":"notes","account":"writer","object_id":NaN}',
                    b'null', b'not-json', b'\xff', b'[' * 1100 + b']' * 1100, b' ' * 4097):
            self.assertEqual(self.request(adapter, raw=raw)[0], 400)
        self.assertEqual(self.received, [])

    def test_scope_and_account_denials_do_not_fabricate_target_403(self):
        run, adapter = self.start()
        for key, value in (("api_key", "unknown"), ("object_id", 10)):
            status, result = self.request(adapter, {**SELECTION, key: value})
            self.assertEqual(status, 403)
            self.assertEqual(result["evidence"], {"account": "writer", "status": None, "record_id": None,
                                                 "owner": None, "error": "guard_target_out_of_scope"})
            self.assertIsNone(result["context"])
        status, result = self.request(adapter, {**SELECTION, "account": "unapproved"})
        self.assertEqual(status, 403)
        self.assertIsNone(result["evidence"])
        self.assertEqual(run.snapshot()["requests_sent"], 0)
        self.assertEqual(self.received, [])

    def test_configured_account_not_approved_for_this_object_is_rejected(self):
        self.data["accounts"].append({"name": "third", "principal": "55",
                                      "auth": {"type": "bearer", "env": "TEST_THIRD"}})
        _, adapter = self.start(environ={**SECRETS, "TEST_THIRD": "third-secret"})
        status, result = self.request(adapter, {**SELECTION, "account": "third"})
        self.assertEqual(status, 403)
        self.assertEqual(result["evidence"]["error"], "guard_account_not_approved")
        self.assertIsNone(result["evidence"]["status"])
        self.assertEqual(self.received, [])

    def test_internal_methods_routes_and_browser_requests_cannot_send_target_requests(self):
        _, adapter = self.start()
        for method in ("GET", "PUT", "POST", "DELETE", "PATCH", "OPTIONS"):
            path = "/v1/approve" if method == "POST" else "/v1/read"
            self.assertIn(self.request(adapter, method=method, path=path)[0], (404, 405))
        for path in ("/v1/read?approved=true", "/v1/reset", "/v1/cancel", "/v1/read/"):
            self.assertEqual(self.request(adapter, path=path)[0], 404)
        for headers in ({"Origin": "http://localhost"}, {"Host": "attacker.example"}):
            self.assertEqual(self.request(adapter, headers=headers)[0], 403)
        self.assertEqual(self.received, [])

    def test_ambiguous_http_framing_and_duplicate_authentication_are_rejected(self):
        _, adapter = self.start()
        for extra in ([('Content-Length', '1')], [('Authorization', 'Bearer ' + self.token)],
                      [('Transfer-Encoding', 'chunked')], [('Content-Encoding', 'gzip')],
                      [('Expect', '100-continue')], [('Content-Type', 'application/json')],
                      [('Host', 'evil.test')]):
            self.assertIn(self.framed_request(adapter, extra)[0], (400, 401, 403))
        self.assertEqual(self.request(adapter, headers={"Content-Length": "9" * 5000})[0], 400)
        self.assertEqual(self.received, [])

    def test_concurrent_calls_and_retries_share_one_budget(self):
        run, adapter = self.start()
        gate = threading.Barrier(8)
        def call(_):
            gate.wait(timeout=5)
            return self.request(adapter)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(call, range(8)))
        self.assertEqual(sum(status == 200 for status, _ in results), 2)
        self.assertEqual(sum(status == 409 for status, _ in results), 6)
        self.assertEqual(len(self.received), 2)
        for _ in range(3):
            status, result = self.request(adapter)
            self.assertEqual(status, 409)
            self.assertEqual(result["evidence"]["error"], "guard_request_budget_exceeded")
        self.assertEqual(len(self.received), 2)
        self.assertEqual(run.snapshot(), {"status": "failed", "stop_reason": "request_budget_exceeded", "requests_sent": 2})

    def test_deadline_is_not_renewed_by_a_tool_call(self):
        self.data.update(max_duration_seconds=1, timeout_seconds=1)
        run, adapter = self.start()
        time.sleep(0.6)
        self.assertEqual(self.request(adapter)[0], 200)
        time.sleep(0.5)
        status, value = self.request(adapter)
        self.assertEqual(status, 409)
        self.assertEqual(value["evidence"]["error"], "guard_time_budget_exceeded")
        self.assertEqual(run.snapshot()["stop_reason"], "time_budget_exceeded")
        self.assertEqual(len(self.received), 1)

    def test_deadline_expiring_during_target_response_prevents_followup_requests(self):
        self.data.update(max_duration_seconds=1, timeout_seconds=1)
        release = threading.Event()
        self.addCleanup(release.set)
        def delayed_reply(path, headers):
            release.wait(2)
            return 200, {"data": {"id": 9, "creatorId": 42}}, {}
        type(self).reply = delayed_reply
        run, adapter = self.start()
        status, value = self.request(adapter)
        release.set()
        self.assertEqual(status, 200)
        self.assertIn(value["evidence"]["error"], ("transport_error", "time_budget_exceeded"))
        self.assertIsNone(value["evidence"]["record_id"])
        self.assertEqual(self.request(adapter)[0], 409)
        self.assertEqual(run.snapshot()["status"], "failed")
        self.assertEqual(len(self.received), 1)

    def test_cancel_revokes_queued_calls_and_drains_the_admitted_request(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow_reply(path, headers):
            entered.set()
            release.wait(3)
            return 200, {"data": {"id": 9, "creatorId": 42}}, {}
        type(self).reply = slow_reply
        run, adapter = self.start()
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(self.request, adapter)
            self.assertTrue(entered.wait(2))
            queued = pool.submit(self.request, adapter)
            cancelled = pool.submit(run.cancel)
            deadline = time.monotonic() + 2
            while run.snapshot()["status"] == "running" and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(run.snapshot()["stop_reason"], "cancelled")
            release.set()
            self.assertEqual(first.result(timeout=3)[0], 200)
            cancelled.result(timeout=3)
            self.assertEqual(queued.result(timeout=3)[0], 409)
        self.assertEqual(self.request(adapter)[0], 409)
        self.assertEqual(len(self.received), 1)

    def test_completed_failed_and_cancelled_runs_never_restart(self):
        for operation, expected in (("finish", "completed"), ("fail", "failed"), ("cancel", "failed")):
            with self.subTest(operation=operation):
                run, adapter = self.start()
                getattr(run, operation)()
                status, value = self.request(adapter)
                self.assertEqual(status, 409)
                self.assertEqual(value["run"]["status"], expected)
                self.assertEqual(value["evidence"]["error"], "adapter_unavailable")
                self.assertIsNone(value["evidence"]["status"])
                run.finish()
                self.assertEqual(run.snapshot()["status"], expected)
        self.assertEqual(self.received, [])

    def test_finish_drains_inflight_timeout_without_claiming_completion(self):
        self.data.update(max_duration_seconds=1, timeout_seconds=1)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def delayed_reply(path, headers):
            entered.set()
            release.wait(2)
            return 200, {"data": {"id": 9, "creatorId": 42}}, {}
        type(self).reply = delayed_reply
        run, adapter = self.start()
        with ThreadPoolExecutor(max_workers=2) as pool:
            response = pool.submit(self.request, adapter)
            self.assertTrue(entered.wait(1))
            finishing = pool.submit(run.finish)
            status, value = response.result(timeout=3)
            finishing.result(timeout=3)
        release.set()
        self.assertEqual(status, 200)
        self.assertEqual(value["run"]["status"], "failed")
        self.assertEqual(run.snapshot()["stop_reason"], "time_budget_exceeded")
        self.assertEqual(self.request(adapter)[0], 409)
        self.assertEqual(len(self.received), 1)

    def test_disconnected_caller_does_not_refund_or_restart_the_budget(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def delayed_reply(path, headers):
            entered.set()
            release.wait(2)
            return 200, {"data": {"id": 9, "creatorId": 42}}, {}
        type(self).reply = delayed_reply
        run, adapter = self.start()
        url = urlsplit(adapter.url)
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=3)
        connection.request("POST", url.path, body=json.dumps(SELECTION),
                           headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token})
        self.assertTrue(entered.wait(1))
        connection.close()
        release.set()
        self.assertEqual(self.request(adapter)[0], 200)
        self.assertEqual(self.request(adapter)[0], 409)
        self.assertEqual(run.snapshot()["requests_sent"], 2)
        self.assertEqual(len(self.received), 2)

    def test_target_denial_and_mapping_failures_remain_target_evidence(self):
        self.data["max_requests"] = 6
        _, adapter = self.start()
        for target_status, body, error in ((403, {}, None), (404, {}, None),
                                           (200, b'not-json', "invalid_json"),
                                           (200, {"unexpected": []}, "response_mapping_failed"),
                                           (200, {"data": {"id": 10, "creatorId": 42}}, "object_missing"),
                                           (200, {"data": [{"id": 9, "creatorId": 42}] * 2}, "ambiguous_object")):
            type(self).reply = lambda p, h: (target_status, body, {})
            status, value = self.request(adapter)
            self.assertEqual(status, 200)
            self.assertEqual(value["evidence"]["status"], target_status)
            self.assertEqual(value["evidence"]["error"], error)
            self.assertIsNone(value["evidence"]["record_id"])
            self.assertIsNone(value["evidence"]["owner"])
        self.assertEqual(len(self.received), 6)

    def test_transport_failures_consume_budget_and_are_not_target_denials(self):
        type(self).reply = lambda path, headers: (None, None, {})
        run, adapter = self.start()
        for _ in range(2):
            status, value = self.request(adapter)
            self.assertEqual(status, 200)
            self.assertIsNone(value["evidence"]["status"])
            self.assertEqual(value["evidence"]["error"], "transport_error")
        self.assertEqual(self.request(adapter)[0], 409)
        self.assertEqual(run.snapshot()["requests_sent"], 2)
        self.assertEqual(len(self.received), 2)

    def test_redirect_is_not_followed(self):
        type(self).reply = lambda path, headers: (302, {}, {"Location": "/not-approved"})
        _, adapter = self.start()
        status, value = self.request(adapter)
        self.assertEqual(status, 200)
        self.assertEqual(value["evidence"]["status"], 302)
        self.assertEqual(value["evidence"]["error"], "redirect_blocked")
        self.assertEqual(len(self.received), 1)

    def test_escaped_surrogate_owner_round_trips_as_json(self):
        type(self).reply = lambda path, headers: (200, b'{"data":{"id":9,"creatorId":"\\ud800"}}', {})
        _, adapter = self.start()
        status, value = self.request(adapter)
        self.assertEqual(status, 200)
        self.assertEqual(value["evidence"], {"account": "writer", "status": 200, "record_id": 9,
                                            "owner": "\ud800", "error": None})
        self.assertEqual(len(self.received), 1)

    def test_reflected_credentials_raw_content_and_caller_token_are_never_published(self):
        for account in self.data["accounts"]:
            account["auth"]["type"] = "cookie"
        env = {"TEST_OWNER": "session=owner-secret; flag=A", "TEST_READER": "session=reader-secret; consent=on"}
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": "A", "secret": env},
                                                       "raw-private": "DO_NOT_PUBLISH"}, {})
        _, adapter = self.start(environ=env)
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            status, result = self.request(adapter)
        self.assertEqual(status, 200)
        self.assertEqual(result["evidence"]["owner"], "[REDACTED]")
        self.assertEqual(result["execution"]["scanner"], "get_adapter")
        encoded = json.dumps(result) + output.getvalue()
        for secret in (*env.values(), "owner-secret", "reader-secret", "DO_NOT_PUBLISH", self.token):
            self.assertNotIn(secret, encoded)

    def test_unexpected_adapter_failure_is_terminal_and_sanitized(self):
        run, adapter = self.start()
        output = io.StringIO()
        with patch.object(run._boundary, "read", side_effect=RuntimeError("DO_NOT_PUBLISH " + self.token)), \
                redirect_stdout(output), redirect_stderr(output):
            status, result = self.request(adapter)
        self.assertEqual(status, 503)
        self.assertEqual(result["evidence"]["error"], "adapter_invalid_response")
        self.assertEqual(result["run"]["stop_reason"], "adapter_error")
        self.assertNotIn(self.token, json.dumps(result) + output.getvalue())
        self.assertEqual(self.request(adapter)[0], 409)
        self.assertEqual(self.received, [])

    def test_environment_changes_do_not_replace_approved_credentials(self):
        env = dict(SECRETS)
        _, adapter = self.start(environ=env)
        env["TEST_OWNER"] = "not-approved"
        self.assertEqual(self.request(adapter)[0], 200)
        self.assertEqual(self.received[0][2]["Authorization"], "Bearer " + SECRETS["TEST_OWNER"])

    def test_close_releases_listener_and_threads_and_revokes_run(self):
        run, adapter = self.start()
        port = urlsplit(adapter.url).port
        adapter.close()
        adapter.close()
        self.assertFalse(adapter._thread.is_alive())
        self.assertEqual(run.snapshot()["stop_reason"], "cancelled")
        with socket.socket() as connection:
            connection.settimeout(0.2)
            self.assertNotEqual(connection.connect_ex(("127.0.0.1", port)), 0)
        self.assertEqual(self.received, [])

    def assert_close_interrupts_slow_client(self, phase, *, expire=False):
        if expire:
            self.data.update(max_duration_seconds=1, timeout_seconds=1)
        run, adapter = self.start()
        port = urlsplit(adapter.url).port
        entered, stop, closed = threading.Event(), threading.Event(), threading.Event()
        handlers, close_errors = [], []
        handler = adapter._server.RequestHandlerClass
        setup = handler.setup

        def observe_setup(instance):
            setup(instance)
            handlers.append(threading.current_thread())
            if phase == "headers":
                entered.set()

        def authorize(token):
            accepted = original_authorize(token)
            if accepted:
                entered.set()
            return accepted

        handler.setup = observe_setup
        original_authorize = run.authorized
        if phase == "body":
            run.authorized = authorize
        client = socket.create_connection(("127.0.0.1", port), timeout=1)
        closer = dripper = None
        try:
            if phase == "headers":
                client.sendall(b"POST /v1/read HTTP/1.0\r\nHost: ")
            else:
                client.sendall((f"POST /v1/read HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n"
                                f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
                                "Content-Length: 4096\r\n\r\n{").encode("ascii"))

            def drip():
                while not stop.wait(0.02):
                    try:
                        client.sendall(b" ")
                    except OSError:
                        return

            def close_adapter():
                try:
                    adapter.close()
                except Exception as error:
                    close_errors.append(error)
                finally:
                    closed.set()

            dripper = threading.Thread(target=drip, daemon=True)
            dripper.start()
            self.assertTrue(entered.wait(1), "Slow client did not reach its HTTP read")
            if expire:
                deadline = time.monotonic() + 2
                while run.snapshot()["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(run.snapshot()["stop_reason"], "time_budget_exceeded")
            closer = threading.Thread(target=close_adapter)
            closer.start()
            self.assertTrue(closed.wait(1), f"Adapter close waited for the slow {phase} client")
            self.assertEqual(close_errors, [])
            self.assertFalse(adapter._thread.is_alive())
            self.assertTrue(handlers)
            self.assertTrue(all(not thread.is_alive() for thread in handlers))
            self.assertFalse(adapter._server.daemon_threads)
            self.assertEqual(run.snapshot()["stop_reason"], "time_budget_exceeded" if expire else "cancelled")
            self.assertEqual(run.snapshot()["requests_sent"], 0)
            with socket.socket() as probe:
                probe.settimeout(0.2)
                self.assertNotEqual(probe.connect_ex(("127.0.0.1", port)), 0)
            self.assertEqual(self.received, [])
        finally:
            stop.set()
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()
            if dripper is not None:
                dripper.join(timeout=2)
            if closer is not None:
                closer.join(timeout=4)

    def test_close_interrupts_slow_headers(self):
        self.assert_close_interrupts_slow_client("headers")

    def test_close_interrupts_slow_body(self):
        self.assert_close_interrupts_slow_client("body")

    def test_deadline_cleanup_interrupts_slow_headers(self):
        self.assert_close_interrupts_slow_client("headers", expire=True)

    def test_deadline_cleanup_interrupts_slow_body(self):
        self.assert_close_interrupts_slow_client("body", expire=True)

    def test_cli_requires_approval_and_exits_after_its_deadline(self):
        self.data.update(max_duration_seconds=1, timeout_seconds=1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "target.json"
            path.write_text(json.dumps(self.data), encoding="utf-8")
            command = [sys.executable, "-B", "-m", "ap_eye.scanner", "--config", str(path), "--port", "0"]
            env = {**os.environ, **SECRETS, "AP_EYE_ADAPTER_TOKEN": self.token, "PYTHONUTF8": "1"}
            source = Path(__file__).resolve().parents[2]
            denied = subprocess.run(command, cwd=source, env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(denied.returncode, 2, denied.stderr)
            self.assertNotIn("AP_EYE_ADAPTER_READY", denied.stdout)
            completed = subprocess.run([*command, "--approve"], cwd=source, env=env,
                                       capture_output=True, text=True, timeout=5)
            self.assertEqual(completed.returncode, 3, completed.stderr)
            self.assertIn("AP_EYE_ADAPTER_READY http://127.0.0.1:", completed.stdout)
            self.assertIn("status=failed reason=time_budget_exceeded requests_sent=0", completed.stdout)
            for secret in (*SECRETS.values(), self.token):
                self.assertNotIn(secret, denied.stdout + denied.stderr + completed.stdout + completed.stderr)
        self.assertEqual(self.received, [])


class AdapterShutdownTests(unittest.TestCase):
    def test_shutdown_drains_pending_input_after_half_close_before_closing(self):
        events = []

        class PendingSocket:
            def shutdown(self, direction):
                events.append(("shutdown", direction))

            def settimeout(self, timeout):
                if not 0 < timeout <= 0.1:
                    raise AssertionError("Shutdown drain must have a short timeout")

            def recv(self, size):
                events.append(("recv", size))
                return b"pending" if events.count(("recv", size)) == 1 else b""

            def close(self):
                events.append(("close", None))

        request = PendingSocket()
        server = object.__new__(_Server)
        server._clients_lock = threading.Lock()
        server._clients = {request}
        server.shutdown_request(request)

        self.assertEqual(events[0], ("shutdown", socket.SHUT_WR))
        self.assertEqual([event[0] for event in events], ["shutdown", "recv", "recv", "close"])
        self.assertNotIn(request, server._clients)


if __name__ == "__main__":
    unittest.main()
