"""Real loopback HTTP counterexamples for the configurable execution boundary."""

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ap_eye.dashboard.server import make_handler
from ap_eye.guard import ScanBoundary, ScopeDenied
from ap_eye.scan import run_configured, scan_target
from ap_eye.targets import parse_config


SECRETS = {"TEST_OWNER": "owner-secret-123", "TEST_READER": "reader-secret-456"}


def configuration(port=1):
    return {
        "version": 1, "name": "test-app", "base_url": f"http://127.0.0.1:{port}", "max_requests": 2,
        "accounts": [
            {"name": "writer", "principal": "42", "auth": {"type": "bearer", "env": "TEST_OWNER"}},
            {"name": "reader", "principal": "7", "auth": {"type": "bearer", "env": "TEST_READER"}},
        ],
        "apis": [{"key": "notes", "method": "GET", "path": "/notes/{id}",
                  "response": {"items": "/data", "id": "/id", "owner": "/creatorId"},
                  "objects": [{"id": 9, "owner_account": "writer", "reader_accounts": ["reader"],
                               "policy": {"owner": "42", "visibility": "private", "allowed_readers": ["42"]}}]}],
    }


class ConfigTests(unittest.TestCase):
    def test_merchant_api_key_is_fixed_header_not_arbitrary_header(self):
        data = configuration()
        data["accounts"][0]["auth"]["type"] = "merchant_api_key"
        self.assertEqual(parse_config(data).accounts[0].auth_type, "merchant_api_key")
        for auth in ({"type": "api_key", "env": "TEST_OWNER", "header": "X-Other"},
                     {"type": "merchant_api_key", "env": "TEST_OWNER", "header": "X-Other"}):
            changed = configuration()
            changed["accounts"][0]["auth"] = auth
            with self.subTest(auth=auth), self.assertRaises(ValueError):
                parse_config(changed)

    def test_nonlocal_and_ambiguous_origins_rejected(self):
        for url in ("http://example.test", "http://192.0.2.1", "http://127.0.0.1.example.test", "http://2130706433",
                    "http://127.0.0.1@evil.test", "http://user:secret@127.0.0.1", "http://127.0.0.1/path",
                    "http://127.0.0.1?token=secret", "http://127.0.0.1#x", "file:///etc/passwd",
                    "http://127.0.0.1:0", "http://127.0.0.1\n", "http://[::ffff:127.0.0.1]",
                    "http://[::1%lo0]"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_config({**configuration(), "base_url": url})

    def test_localhost_pinned_and_ipv6_loopback_supported(self):
        self.assertEqual(parse_config({**configuration(), "base_url": "http://localhost:5432"}).host, "127.0.0.1")
        self.assertEqual(parse_config({**configuration(), "base_url": "http://[::1]:5432"}).host, "::1")

    def test_write_and_path_escapes_rejected(self):
        for path in ("//evil.test/", "/../x", "/a/./x", "/%2e%2e/x", "/a\\x", "/x?token=secret",
                     "/{id}/{other}", "/{bad:format}"):
            data = configuration()
            data["apis"][0]["path"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                parse_config(data)
        data = configuration()
        data["apis"][0]["method"] = "POST"
        with self.assertRaises(ValueError):
            parse_config(data)

    def test_budget_credential_literals_and_unknown_fields_rejected(self):
        changes = [lambda d: d.update(max_requests=1), lambda d: d.update(max_requests=True),
                   lambda d: d["accounts"][0]["auth"].update(value="secret"),
                   lambda d: d["accounts"][1].update(principal="42"),
                   lambda d: d["apis"][0]["objects"][0].update(id="../elsewhere"),
                   lambda d: d["apis"][0]["objects"][0].update(reader_accounts=["writer"]),
                   lambda d: d["apis"][0]["response"].update(owner="/bad~2pointer"),
                   lambda d: d.update(follow_redirects=True)]
        for change in changes:
            data = configuration()
            change(data)
            with self.assertRaises(ValueError):
                parse_config(data)

    def test_no_credentials_or_approval_never_opens_connection(self):
        config = parse_config(configuration())
        with patch("ap_eye.guard.boundary.http.client.HTTPConnection") as connection:
            with self.assertRaises(ScopeDenied):
                scan_target(config, environ=SECRETS)
            for env in ({}, {**SECRETS, "TEST_READER": "bad\r\nX: injected"},
                        {**SECRETS, "TEST_READER": SECRETS["TEST_OWNER"]}):
                with self.assertRaises(ValueError):
                    scan_target(config, approved=True, environ=env)
            connection.assert_not_called()


class ScanHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls = []
        cls.reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": 42}}, {})

        class App(BaseHTTPRequestHandler):
            def do_GET(self):
                cls.calls.append((self.path, dict(self.headers)))
                status, body, headers = cls.reply(self.path, self.headers)
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), App)
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join()

    def setUp(self):
        self.calls.clear()
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": 42}}, {})
        self.data = configuration(self.server.server_port)

    def scan(self, data=None, environ=None):
        return scan_target(parse_config(data or self.data), approved=True, environ=environ or SECRETS)

    def test_real_requests_use_configured_id_account_and_owner_mapping(self):
        result = self.scan()
        self.assertEqual(result["findings"][0]["verdict"], "BOLA")
        self.assertEqual(result["requests_sent"], 2)
        self.assertEqual([p for p, _ in self.calls], ["/notes/9", "/notes/9"])
        self.assertEqual(self.calls[0][1]["Authorization"], "Bearer " + SECRETS["TEST_OWNER"])
        self.assertEqual(self.calls[1][1]["Authorization"], "Bearer " + SECRETS["TEST_READER"])
        ids = [headers["X-Request-ID"] for _, headers in self.calls]
        self.assertEqual(len(set(ids)), 2)
        self.assertTrue(all(len(value) == 32 for value in ids))

    def test_request_event_write_failure_prevents_http_send(self):
        def fail(_event):
            raise RuntimeError('ledger_unavailable')

        boundary = ScanBoundary(parse_config(self.data), approved=True, environ=SECRETS,
                                on_request_event=fail)
        with self.assertRaisesRegex(RuntimeError, 'ledger_unavailable'):
            boundary.read('notes', 9, 'writer')
        self.assertEqual(self.calls, [])
        self.assertEqual(boundary.requests_sent, 0)

    def test_transport_error_retains_request_id_and_outcome(self):
        events = []
        boundary = ScanBoundary(parse_config(self.data), approved=True, environ=SECRETS,
                                on_request_event=events.append)
        with patch('ap_eye.guard.boundary.http.client.HTTPConnection.request', side_effect=OSError):
            result = boundary.read('notes', 9, 'writer')
        self.assertEqual(result['error'], 'transport_error')
        self.assertEqual([event['phase'] for event in events], ['attempt_started', 'transport_error'])
        self.assertEqual({event['correlation_id'] for event in events}, {result['correlation_id']})
        self.assertEqual(self.calls, [])

    def test_shared_evidence_preserves_configured_report_contract(self):
        # Requested ID remains a string; the target's observed ID remains an int.
        self.data["apis"][0]["objects"][0]["id"] = "9"
        with tempfile.TemporaryDirectory() as directory:
            result = run_configured(parse_config(self.data), Path(directory), approved=True, environ=SECRETS)
            persisted = json.loads((Path(directory) / "report.json").read_text(encoding="utf-8"))
            markdown = (Path(directory) / "report.md").read_text(encoding="utf-8")
        scan = result["active_scan"]
        self.assertEqual(persisted, result)
        finding = scan["findings"][0]
        self.assertEqual({k: v for k, v in finding.items() if k != "evidence"}, {
            "api_id": "GET /notes/{id}", "api_key": "notes", "path": "/notes/9", "record_id": "9",
            "owner_account": "writer",
            "verdict": "BOLA", "reason": "비공개 writer 소유 객체를 허용되지 않은 reader도 조회함",
            "access_policy": {"owner": "42", "visibility": "private", "allowed_readers": ["42"]},
        })
        for row, alias in zip(finding["evidence"], ("writer", "reader")):
            self.assertEqual({k: v for k, v in row.items() if k != "observed_at"}, {
                "account": alias, "status": 200, "record_id": 9, "owner": 42, "error": None,
                "visibility": None, "facts": [], "fields": [], "extraction": {"record_id": "value", "owner": "value", "visibility": "not_configured"}})
            self.assertIsInstance(row["observed_at"], str)
        self.assertEqual(scan["requests_sent"], 2)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(scan["engine"], "deterministic evidence check; no LLM was invoked")
        self.assertEqual({k: scan["execution"][k] for k in ("evidence_version", "scanner", "adapter_version", "llm_used")},
                         {"evidence_version": 3, "scanner": "configured", "adapter_version": None, "llm_used": False})
        self.assertEqual(scan["context"]["accounts"][0]["principal"],
                         {"value": "42", "source": "operator_config", "verification": "unverified"})
        self.assertIn("writer: HTTP 200, 객체 9, 소유자 42, 오류 없음", markdown)
        self.assertIn("reader: HTTP 200, 객체 9, 소유자 42, 오류 없음", markdown)

    def test_cookie_and_django_token_auth(self):
        for auth_type, header, prefix in (("cookie", "Cookie", ""), ("token", "Authorization", "Token ")):
            data = copy.deepcopy(self.data)
            for account in data["accounts"]:
                account["auth"]["type"] = auth_type
            self.calls.clear()
            env = {"TEST_OWNER": "session=owner-value", "TEST_READER": "session=reader-value"}
            self.scan(data, env)
            self.assertEqual(self.calls[0][1][header], prefix + env["TEST_OWNER"])

    def test_merchant_api_key_stays_in_allowlisted_header_and_out_of_report(self):
        for account in self.data["accounts"]:
            account["auth"]["type"] = "merchant_api_key"
        result = self.scan()
        self.assertEqual(result["requests_sent"], 2)
        self.assertEqual(self.calls[0][1]["X-Merchant-Api-Key"], SECRETS["TEST_OWNER"])
        self.assertEqual(self.calls[1][1]["X-Merchant-Api-Key"], SECRETS["TEST_READER"])
        self.assertNotIn("Authorization", self.calls[0][1])
        self.assertNotIn("Cookie", self.calls[0][1])
        self.assertNotIn(SECRETS["TEST_OWNER"], json.dumps(result))
        self.assertNotIn(SECRETS["TEST_READER"], json.dumps(result))

    def test_public_evidence_is_redacted_once_with_short_cookie_values(self):
        for account in self.data["accounts"]:
            account["auth"]["type"] = "cookie"
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": "A"}}, {})
        result = self.scan(environ={"TEST_OWNER": "session=owner-secret; flag=A",
                                    "TEST_READER": "session=reader-secret"})
        self.assertEqual(result["findings"][0]["verdict"], "보류")
        for row in result["findings"][0]["evidence"]:
            self.assertIsNone(row["owner"])
            self.assertEqual(row["extraction"]["owner"], "redacted")
            self.assertEqual((row["status"], row["record_id"], row["error"]), (200, 9, None))

    def test_execution_identifiers_do_not_change_when_cookie_values_overlap(self):
        for account in self.data["accounts"]:
            account["auth"]["type"] = "cookie"
        result = self.scan(environ={"TEST_OWNER": "session=owner-secret; consent=on",
                                    "TEST_READER": "session=reader-secret"})
        self.assertEqual({k: result["execution"][k] for k in ("evidence_version", "scanner", "adapter_version", "llm_used")},
                         {"evidence_version": 3, "scanner": "configured", "adapter_version": None, "llm_used": False})
        self.assertEqual(result["execution"]["extractor_version"], "json-pointer/3")
        self.assertEqual(result["findings"][0]["verdict"], "BOLA")
        self.assertEqual(result["requests_sent"], 2)

    def test_fixed_verdict_and_error_codes_survive_cookie_value_collisions(self):
        for account in self.data["accounts"]:
            account["auth"]["type"] = "cookie"
        environ = {"TEST_OWNER": "session=owner-secret; consent=on; flag=A",
                   "TEST_READER": "session=reader-secret"}
        self.assertEqual(self.scan(environ=environ)["findings"][0]["verdict"], "BOLA")
        type(self).reply = lambda path, headers: (200, {"unexpected": []}, {})
        finding = self.scan(environ=environ)["findings"][0]
        self.assertEqual(finding["verdict"], "보류")
        for evidence in finding["evidence"]:
            self.assertEqual(evidence["error"], "response_mapping_failed")
            self.assertIsNone(evidence["record_id"])
            self.assertIsNone(evidence["owner"])

    def test_rejected_requests_and_exhausted_budget_do_not_reach_server(self):
        boundary = ScanBoundary(parse_config(self.data), approved=True, environ=SECRETS)
        cases = [("notes", 10, "writer", "GET"), ("notes", 9, "unknown", "GET"),
                 ("elsewhere", 9, "writer", "GET"), ("notes", 9, "writer", "DELETE")]
        for key, object_id, account, method in cases:
            with self.assertRaises(ScopeDenied), redirect_stdout(io.StringIO()) as log:
                boundary.read(key, object_id, account, method=method)
            self.assertIn("SCAN_GUARD_DENY", log.getvalue())
        self.assertEqual(self.calls, [])
        boundary.read("notes", 9, "writer")
        boundary.read("notes", 9, "reader")
        with self.assertRaises(ScopeDenied):
            boundary.read("notes", 9, "writer")
        self.assertEqual(len(self.calls), 2)

    def test_expired_time_budget_prevents_next_request(self):
        boundary = ScanBoundary(parse_config(self.data), approved=True, environ=SECRETS)
        with patch("ap_eye.guard.boundary.time.monotonic", return_value=float("inf")):
            with self.assertRaises(ScopeDenied):
                boundary.read("notes", 9, "writer")
        self.assertEqual(self.calls, [])

    def test_total_deadline_interrupts_a_dripping_http10_body(self):
        stopped = threading.Event()

        class SlowApp(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                try:
                    for _ in range(100):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        if stopped.wait(0.05):
                            break
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), SlowApp)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        data = configuration(server.server_port)
        data.update(max_duration_seconds=1, timeout_seconds=5)
        boundary = ScanBoundary(parse_config(data), approved=True, environ=SECRETS)
        try:
            started = time.monotonic()
            response = boundary.read("notes", 9, "writer")
            self.assertLess(time.monotonic() - started, 2.5)
            self.assertIn(response["error"], {"time_budget_exceeded", "transport_error"})
            self.assertIsNone(response["body"])
            with self.assertRaises(ScopeDenied):
                boundary.read("notes", 9, "reader")
            self.assertEqual(boundary.requests_sent, 1)
        finally:
            stopped.set()
            server.shutdown()
            server.server_close()
            worker.join()

    def test_proxy_environment_and_set_cookie_cannot_change_scope_or_account(self):
        for account in self.data["accounts"]:
            account["auth"]["type"] = "cookie"
        env = {"TEST_OWNER": "session=owner-value", "TEST_READER": "session=reader-value"}
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": 42}},
                                                  {"Set-Cookie": "session=server-overwrite"})
        proxy = "http://127.0.0.1:1"
        with patch.dict(os.environ, {"HTTP_PROXY": proxy, "http_proxy": proxy, "ALL_PROXY": proxy,
                                     "NO_PROXY": "", "no_proxy": ""}):
            result = self.scan(environ=env)
        self.assertEqual(result["findings"][0]["verdict"], "BOLA")
        self.assertEqual([headers["Cookie"] for _, headers in self.calls],
                         [env["TEST_OWNER"], env["TEST_READER"]])

    def test_public_shared_and_unknown_policy(self):
        for visibility, readers, expected in (("public", ["42"], "정상"),
                                              ("shared", ["42", "7"], "정상"),
                                              ("shared", ["42"], "BOLA")):
            self.data["apis"][0]["objects"][0]["policy"].update(visibility=visibility, allowed_readers=readers)
            finding = self.scan()["findings"][0]
            self.assertEqual(finding["verdict"], expected)
            if expected == "BOLA":
                # 공유 객체의 BOLA 이유를 "비공개"로 적지 않는다
                self.assertNotIn("비공개", finding["reason"])
                self.assertIn("공유 대상이 아닌", finding["reason"])
        self.data["apis"][0]["objects"][0].pop("policy")
        self.assertEqual(self.scan()["findings"][0]["verdict"], "보류")

    def test_denied_other_is_normal_but_failed_owner_and_401_are_hold(self):
        for status, expected in ((403, "정상"), (404, "정상"), (401, "보류"), (500, "보류")):
            type(self).reply = lambda path, headers: ((status, {}, {}) if headers["Authorization"].endswith("456")
                                                     else (200, {"data": {"id": 9, "creatorId": 42}}, {}))
            self.assertEqual(self.scan()["findings"][0]["verdict"], expected)
        type(self).reply = lambda path, headers: (403, {}, {})
        self.assertEqual(self.scan()["findings"][0]["verdict"], "보류")

    def test_redirect_is_not_followed_even_to_same_origin(self):
        type(self).reply = lambda path, headers: (302, {}, {"Location": "/outside"})
        result = self.scan()
        self.assertEqual([p for p, _ in self.calls], ["/notes/9", "/notes/9"])
        self.assertEqual(result["findings"][0]["verdict"], "보류")
        self.assertEqual(result["findings"][0]["evidence"][0]["error"], "redirect_blocked")

    def test_invalid_large_or_mismatched_responses_are_hold(self):
        self.data["max_response_bytes"] = 128
        for body in (b"not json", b"x" * 129, {"data": {"id": 11, "creatorId": 42}},
                     {"data": {"id": 9, "creatorId": 7}}, {"data": {"id": 9}}):
            type(self).reply = lambda path, headers: (200, body, {})
            self.assertEqual(self.scan()["findings"][0]["verdict"], "보류")

    def test_list_query_and_missing_paginated_object(self):
        self.data["apis"][0].update(path="/notes", query={"visibility": "PRIVATE", "creatorId": "42"})
        type(self).reply = lambda path, headers: (200, {"data": [{"id": 9, "creatorId": 42}]}, {})
        result = self.scan()
        self.assertEqual(result["findings"][0]["verdict"], "BOLA")
        self.assertNotIn("visibility=PRIVATE", json.dumps(result))
        self.assertNotIn("creatorId=42", json.dumps(result))
        self.assertEqual(self.calls[-1][0], "/notes?visibility=PRIVATE&creatorId=42")
        for data in ([], [{"id": 9, "creatorId": 42}] * 2):
            type(self).reply = lambda path, headers: (200, {"data": data}, {})
            self.assertEqual(self.scan()["findings"][0]["verdict"], "보류")

    def test_multiple_readers_share_one_owner_request(self):
        self.data["accounts"].append({"name": "third", "principal": "8", "auth": {"type": "bearer", "env": "THIRD"}})
        self.data["apis"][0]["objects"][0]["reader_accounts"].append("third")
        self.data["max_requests"] = 3
        result = self.scan(environ={**SECRETS, "THIRD": "third-secret"})
        self.assertEqual((result["requests_sent"], len(result["findings"])), (3, 2))

    def test_reports_do_not_include_raw_bodies_or_reflected_secrets(self):
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": SECRETS["TEST_READER"],
                                                               "private_text": "raw-sensitive-payload"}}, {})
        with tempfile.TemporaryDirectory() as directory:
            result = run_configured(parse_config(self.data), Path(directory), approved=True, environ=SECRETS)
            text = json.dumps(result) + (Path(directory) / "report.md").read_text(encoding="utf-8")
        for forbidden in (*SECRETS.values(), "raw-sensitive-payload", "Authorization"):
            self.assertNotIn(forbidden, text)
        self.assertIsNone(result["anomaly"])
        self.assertFalse(result["run_enabled"])

    def test_cli_requires_approval_before_network(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "target.json"
            config.write_text(json.dumps(self.data), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "ap_eye.scan", "--config", str(config)],
                                    cwd=Path(__file__).parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("approval_required", result.stdout + result.stderr)
        self.assertEqual(self.calls, [])

    def test_read_only_dashboard_never_runs_scan_on_start_or_post(self):
        report = {"run_enabled": False, "active_scan": {"findings": []}}
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(None, initial_state=report))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with urlopen(base + "/api/state") as response:
                self.assertEqual(json.load(response), report)
            for path in ("/api/run", "/api/run-stream", "/api/inventory/annotate"):
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(base + path, method="POST"))
                self.assertEqual(error.exception.code, 405)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
