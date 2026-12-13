"""#295 production log.js -> ES-shaped documents -> session/MCP -> Ollama HTTP payload.

Node executes the actual gateway functions with an njs request fixture. FakeES supplies
the stored documents. A loopback Ollama-compatible receiver captures the real HTTP body.
Live nginx, Filebeat, Elasticsearch and local-model verification is recorded separately.
"""
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode

from ap_eye.collector.gateway import to_event
from ap_eye.collector.masking import STAGE2_PREFIX_PREVIEWS_ENV, mask_prefix, sanitize_previews, summarize_masked
from ap_eye.collector.session import group_session, to_record
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import analyze_stage2, prepare_input, prepare_session_input, session_refs
from ap_eye.tests.test_collector_session import FakeES
from ap_eye.tests.test_stage2_connector import CONFIG, FIRST, response

GATEWAY = Path(__file__).resolve().parents[1] / "gateway"
TOKEN = "token-295-synthetic"
ANCHOR = "00000000000000000000000000000003"
NODE = shutil.which("node")
DRIVER = r"""
import log from './GATEWAY_MODULE';
import fs from 'node:fs';
const cases = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const records = cases.map((c, index) => {
    const request = typeof c.request === 'string' ? c.request : JSON.stringify(c.request || {});
    const response = typeof c.response === 'string' ? c.response : JSON.stringify(c.response || {});
    const hin = {'Content-Type': c.type || 'application/json', 'Content-Length': String(Buffer.byteLength(request)), ...c.headers};
    const hout = {'Content-Type': c.response_type || 'application/json', ...c.response_headers};
    const r = {method: c.method || 'POST', headersIn: hin, headersOut: hout,
        rawHeadersIn: Object.entries(hin), rawHeadersOut: Object.entries(hout), sendBuffer() {},
        variables: {time_iso8601: `2026-12-04T00:00:${String(index).padStart(2, '0')}+00:00`,
            request_id: String(index + 1).padStart(32, '0'), host: 'prefix.test', status: '200',
            request_time: '0.01', request_uri: c.uri || '/api/login', request_body: request,
            body_bytes_sent: String(Buffer.byteLength(response)), remote_addr: '127.0.0.1',
            remote_port: '5050', connection: '1', connection_requests: String(index + 1)}};
    log.capture(r, Buffer.from(response), {});
    return JSON.parse(log.line(r));
});
console.log(JSON.stringify(records));
"""


def gateway_records(cases, key="prefix-test-key", module="log.js", previews=True):
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        prefix = "import {createRequire} from 'node:module';\nconst require = createRequire(import.meta.url);\n"
        (tmp / "package.json").write_text('{"type":"module"}', encoding="utf-8")
        for filename in ("log.js", "origin.js", "evidence.js"):
            code = (GATEWAY / filename).read_text(encoding="utf-8").replace("from 'origin.js'", "from './origin.js'").replace("from 'log.js'", "from './log.js'")
            (tmp / filename).write_text(prefix + code, encoding="utf-8")
        (tmp / "driver.mjs").write_text(DRIVER.replace("GATEWAY_MODULE", module), encoding="utf-8")
        (tmp / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
        env = {**os.environ, "AP_EYE_LOG_KEY": key, "AP_EYE_PREFIX_PREVIEWS": "1" if previews else "0",
               "AP_EYE_OWNERSHIP": json.dumps({"logins": {"POST /api/login": {"token": "/token", "user": "/user/id"}}})}
        done = subprocess.run([NODE, str(tmp / "driver.mjs"), str(tmp / "cases.json")],
                              capture_output=True, text=True, encoding="utf-8", env=env, timeout=20, check=True)
        return json.loads(done.stdout)


def es_document(record):
    """Filebeat's rename and non-object body wrapping, for deterministic transport tests."""
    record = deepcopy(record)
    for side in ("request", "response"):
        body = record[side]["body"]
        if "content" in body and not isinstance(body["content"], dict):
            body["content"] = {"_value": body["content"]}
    return {"@timestamp": record["time"], "agent": {"id": "prefix-test"},
            "http": {"request": {"id": record["request_id"], "method": record["method"]},
                     "response": {"status_code": record["status"]}},
            "url": {"domain": record["host"], "path": record["path"], "query": record.get("query")},
            "ap_eye": {key: record[key] for key in ("request", "response", "client", "connection", "duration_ms", "evidence") if key in record}}


def session_cases():
    return [
        {"uri": "/api/login", "request": {"password": "abcdef12"},
         "response": {"token": TOKEN, "user": {"id": 1}}},
        {"uri": "/api/users/1", "method": "GET", "headers": {"Authorization": "Bearer " + TOKEN},
         "response": {"id": 1, "owner": 1, "password": "xyzdef12"}},
        {"uri": "/api/users/2?" + urlencode({"password": "a&+tail", "id": "2"}), "method": "GET",
         "headers": {"Authorization": "Bearer " + TOKEN, "X-Password": "hdr-tail"},
         "response_headers": {"X-Secret": "res-tail"},
         "response": {"id": 2, "owner": 2, "password": "abcother", "items": [{"secret": "nested-value"}]}},
    ]


class PrefixRulesTests(unittest.TestCase):
    def test_evidence_previews_are_allowlisted_and_remasked(self):
        self.assertEqual(sanitize_previews({"masked": {"/body/password": "abcdef12", "/body/email": "alice@example.test",
                                                        "/arbitrary/secret": "wrong-scope"}}),
                         {"masked": {"/body/password": "abc***"}})
        self.assertEqual(sanitize_previews({"masked_truncated": True}), {"masked_truncated": True})

    def test_short_empty_unicode_and_legacy_values(self):
        for value, expected in (("abcdef12", "abc***"), ("abcother", "abc***"), ("xyzdef12", "xyz***"),
                                ("a", "***"), ("ab", "***"), ("abc", "***"), ("", ""),
                                ("가나다라마", "가나다***"), ("😀😃😄tail", "😀😃😄***"), (None, "***"),
                                (1234, "***"), ({"nested": "secret"}, "***"), ("***", "***"),
                                (chr(0xD800) + "abc", "***"), ("ab" + chr(0xDFFF) + "xyz", "***"),
                                (chr(0xFFFD) + "abc", "***"), ("abc*****", "abc***")):
            with self.subTest(value=value):
                self.assertEqual(mask_prefix(value), expected)
                self.assertEqual(mask_prefix(expected), expected)

    def test_masked_strings_do_not_encode_original_length(self):
        for value in ("abcd", "abcdef12", "abcdefghijklmnop", "abc" + "x" * 1000):
            with self.subTest(value_length=len(value)):
                self.assertEqual(mask_prefix(value), "abc***")
        for value in ("a", "ab", "abc"):
            self.assertEqual(mask_prefix(value), "***")

    def test_legacy_mask_is_not_reconstructed_and_preview_does_not_confirm_identity(self):
        event = {"time": "2026-12-04T00:00:00Z", "method": "POST", "path": "/api/login", "status": 200,
                 "anchor": True, "actor": "hmac:test-actor",
                 "response": {"logged": "derived", "masked": {"/body/user_password": "***"}}}
        summary = summarize_session([event], include_masked=True)
        self.assertEqual(summary["events"][0]["resp"]["masked"], {"/body/user_password": "***"})
        self.assertNotIn("ev:session:identity", session_refs(summary))
        self.assertNotIn("ev:session:access", session_refs(summary))

    def test_masked_field_limits_and_budget_report_omissions(self):
        part = {"logged": "full", "content": {f"field{i}_password": "abcdef12" for i in range(20)}}
        out = summarize_masked(part)
        self.assertEqual(len(out["masked"]), 8)
        self.assertTrue(out["masked_truncated"])
        event = {"time": "2026-12-04T00:00:00Z", "method": "POST", "path": "/api/login", "status": 200,
                 "anchor": True, "request": {"logged": "full", "content": {
                     "x" * 200 + f"{i}_password": "abcdef12" for i in range(8)}}}
        summary = summarize_session([event], max_bytes=1024, include_masked=True)
        self.assertLessEqual(len(json.dumps(summary).encode()), 1024)
        self.assertTrue(summary["events"][0]["masked_omitted"])


@unittest.skipUnless(NODE, "Node is required to execute production log.js")
class GatewayPrefixTests(unittest.TestCase):
    def test_nested_aliases_and_json_pointer_paths(self):
        body = {"a/b~c": [{"Pass_Word": "abcdef12", "pass-wd": "xyzdef12", "PWD": "abc", "client_secret": "abcother"}]}
        expected = {"/body/a~1b~0c/0/Pass_Word": "abc***", "/body/a~1b~0c/0/pass-wd": "xyz***",
                    "/body/a~1b~0c/0/PWD": "***", "/body/a~1b~0c/0/client_secret": "abc***"}
        for module in ("log.js", "evidence.js"):
            with self.subTest(module=module):
                record = gateway_records([{"request": body}], module=module)[0]
                summary = summarize_session([to_event(to_record(es_document(record)))], include_masked=True)
                self.assertEqual(summary["events"][0]["req"]["masked"], expected)

    def test_gateway_and_python_agree_for_supported_values(self):
        values = ["abcd", "abcdef12", "abcdefghijklmnop", "abc" + "x" * 1000, "abcother", "xyzdef12",
                  "", "a", "ab", "abc", "가나다라마", "😀😃😄tail",
                  "***", "abc*****", None, 1234, False, ["secret"], {"nested": "secret"},
                  chr(0xD800) + "abc", "ab" + chr(0xDFFF) + "xyz", chr(0xFFFD) + "abc"]
        records = gateway_records([{"request": {"password": v}} for v in values])
        self.assertEqual([r["request"]["body"]["content"]["password"] for r in records],
                         [mask_prefix(v) for v in values])
        evidence = gateway_records([{"request": {"password": v}} for v in values], module="evidence.js")
        self.assertEqual([r["request"]["masked"]["/body/password"] for r in evidence],
                         [mask_prefix(v) for v in values])

    def test_encoded_query_and_form_keep_prefix_without_creating_parameters(self):
        raw = urlencode([("pass%word", "public"), ("password", "a&+tail"), ("password", "가나다비밀"), ("pwd", "")])
        record = gateway_records([{"uri": "/api/login?" + raw, "request": raw,
                                   "type": "application/x-www-form-urlencoded"}])[0]
        expected = [("pass%word", "public"), ("password", "a&+***"), ("password", "가나다***"), ("pwd", "")]
        self.assertEqual(parse_qsl(record["query"], keep_blank_values=True), expected)
        self.assertEqual(parse_qsl(record["request"]["body"]["content"], keep_blank_values=True), expected)
        event = to_event(to_record(es_document(record)))
        preview = summarize_session([event], include_masked=True)["events"][0]["req"]["masked"]
        self.assertEqual(preview["/body/1/password"], "a&+***")
        self.assertEqual(preview["/query/2/password"], "가나다***")
        evidence = gateway_records([{"uri": "/api/login?" + raw, "request": raw, "response": raw,
                                     "type": "application/x-www-form-urlencoded",
                                     "response_type": "application/x-www-form-urlencoded"}], module="evidence.js")[0]
        self.assertEqual(evidence["request"]["masked"]["/body/1/password"], "a&+***")
        self.assertEqual(evidence["request"]["masked"]["/query/2/password"], "가나다***")
        self.assertEqual(evidence["response"]["masked"]["/body/1/password"], "a&+***")
        broken = gateway_records([{"uri": "/?bad%=abcdef&password=%E0%A4%A"}])[0]
        self.assertEqual(broken["query"], "bad%=***&password=***")

    def test_session_fingerprints_and_no_key_behavior(self):
        cases = session_cases()
        records = gateway_records(cases)
        token = records[0]["response"]["body"]["content"]["token"]
        self.assertTrue(token.startswith("hmac:"))
        self.assertEqual(token, records[2]["request"]["headers"]["authorization"])
        no_key = gateway_records(cases, key="")
        self.assertEqual(no_key[0]["response"]["body"]["content"]["token"], "***")
        self.assertEqual(no_key[0]["request"]["body"]["content"]["password"], "abc***")
        cookie = gateway_records([{"headers": {"Cookie": "secret=abcdef12"}}])[0]["request"]["headers"]["cookie"]["secret"]
        self.assertTrue(cookie.startswith("hmac:"))

    def test_gateway_es_session_and_actual_ollama_http_payload(self):
        for module in ("log.js", "evidence.js"):
            with self.subTest(module=module):
                self.check_transport(module)

    def check_transport(self, module):
        records = gateway_records(session_cases(), module=module)
        docs = [es_document(record) for record in records]
        events = group_session(FakeES(docs), ANCHOR)
        self.assertEqual(len(events), 3)
        with patch.dict(os.environ):
            os.environ.pop(STAGE2_PREFIX_PREVIEWS_ENV, None)
            default = prepare_session_input(FIRST, events=events)
            os.environ[STAGE2_PREFIX_PREVIEWS_ENV] = "1"
            prepared = prepare_session_input(FIRST, events=events)
        self.assertIn("abc***", json.dumps(docs))
        self.assertNotIn("abc***", json.dumps(default))
        summary = prepared["session"]
        self.assertEqual(summary["events"][0]["req"]["masked"]["/body/password"], "abc***")
        self.assertEqual(summary["events"][1]["resp"]["masked"]["/body/password"], "xyz***")
        anchor = summary["events"][2]
        self.assertEqual(anchor["req"]["masked"]["/query/0/password"], "a&+***")
        self.assertEqual(anchor["req"]["masked"]["/headers/x-password"], "hdr***")
        self.assertEqual(anchor["resp"]["masked"]["/headers/x-secret"], "res***")
        self.assertEqual(anchor["resp"]["masked"]["/body/items/0/secret"], "nes***")
        for stage in (records, docs, events, prepared):
            serialized = json.dumps(stage, ensure_ascii=False)
            for raw in (TOKEN, "abcdef12", "xyzdef12", "abcother", "nested-value", "hdr-tail", "res-tail", "a&+tail"):
                self.assertNotIn(raw, serialized)

        captured = []
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                captured.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                user_payload = json.loads(captured[-1]["messages"][1]["content"])
                analysis = json.loads(response())
                for kind, state in user_payload["log_facts"].items():
                    ref = "ev:session:" + kind
                    analysis["basis"][kind] = {"state": state, "refs": [ref]}
                    analysis["evidence"].append({"ref": ref, "reason": "합성 응답의 로그 근거를 확인했습니다."})
                data = json.dumps({"done": True, "message": {"content": json.dumps(analysis)}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = {**CONFIG, "endpoint": f"http://127.0.0.1:{server.server_port}"}
            legacy = deepcopy(prepared)
            legacy["session"]["events"][0]["req"]["masked"]["/body/password"] = "abc***********"
            for value in (None, "true", "1"):
                with self.subTest(switch=value), patch.dict(os.environ):
                    if value is None:
                        os.environ.pop(STAGE2_PREFIX_PREVIEWS_ENV, None)
                    else:
                        os.environ[STAGE2_PREFIX_PREVIEWS_ENV] = value
                    expected = prepared if value == "1" else default
                    # Simulate retrying a previously prepared experimental job after opt-out.
                    result = analyze_stage2(legacy, config=config)
                    self.assertEqual((result["model_calls"], result["result"]["status"]), (1, "ok"))
                    messages = captured[-1]["messages"]
                    self.assertEqual(json.loads(messages[1]["content"])["input"], expected)
                    self.assertEqual("req.masked" in messages[0]["content"], value == "1")
                    self.assertEqual("abc***" in messages[1]["content"], value == "1")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(summary["events"][0]["req"]["masked"]["/body/password"], "abc***")
        self.assertEqual(legacy["session"]["events"][0]["req"]["masked"]["/body/password"], "abc***********")

    def test_mcp_additional_lookup_follows_the_same_opt_in(self):
        from ap_eye.collector.es_mcp import fetch_session
        for module in ("log.js", "evidence.js"):
            docs = [es_document(r) for r in gateway_records(session_cases(), module=module)]
            for enabled in ("0", "1"):
                with self.subTest(module=module, enabled=enabled), patch.dict(
                    os.environ, {STAGE2_PREFIX_PREVIEWS_ENV: enabled}
                ), patch("ap_eye.collector.es_mcp.es_search", return_value=FakeES(docs)):
                    result = fetch_session(ANCHOR)
                    self.assertEqual(result["status"], "ok")
                    self.assertEqual("abc***" in json.dumps(result["session"]), enabled == "1")
                    expected = prepare_session_input(FIRST, events=group_session(FakeES(docs), ANCHOR, through_anchor=True))
                    self.assertEqual(prepare_input(FIRST, session=result["session"]), expected)

    def test_password_prefix_does_not_create_a_value_relation(self):
        records = gateway_records([
            {"response": {"p_w_d": "abcdef12", "id": "verified-object"}},
            {"uri": "/api/login?user-pwd=abcother&id=verified-object", "request": {"user_pwd": "abcother"}},
        ])
        events = [to_event(to_record(es_document(record))) for record in records]
        for enabled in (False, True):
            summary = summarize_session(events, include_masked=enabled)
            self.assertEqual([item["from"]["pointer"] for item in summary["relations"]["items"]], ["/id"])

    def test_evidence_mode_still_discards_other_fields_and_can_disable_previews(self):
        case = {"request": {"password": "abcdef12", "email": "private@example.test"},
                "response": {"items": [{"secret": "nested-value"}], "memo": "private memo"}}
        record = gateway_records([case], module="evidence.js")[0]
        self.assertEqual(record["request"]["masked"], {"/body/password": "abc***"})
        self.assertEqual(record["response"]["masked"], {"/body/items/0/secret": "nes***"})
        self.assertNotIn("content", record["request"]["body"])
        self.assertNotIn("content", record["response"]["body"])
        for raw in ("abcdef12", "nested-value", "private@example.test", "private memo"):
            self.assertNotIn(raw, json.dumps(record))
        disabled = gateway_records([case], module="evidence.js", previews=False)[0]
        self.assertNotIn("masked", disabled["request"])
        self.assertNotIn("masked", disabled["response"])


if __name__ == "__main__":
    unittest.main()
