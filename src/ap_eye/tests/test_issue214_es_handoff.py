"""The portable attack traffic export must not copy private HTTP content."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.research import issue214_es_handoff as handoff


class Issue214EsHandoffTests(unittest.TestCase):
    def setUp(self):
        self.row = {"run_id": "run-1", "app": "vulnshop", "request_id": "request-1",
                    "model": "example-model", "target_revision": "revision-1",
                    "method": "GET", "http_status": 200, "path": "/api/users/1",
                    "query": "", "planner_intent_id": "3",
                    "request_role": "unreviewed", "outcome_label": "unreviewed"}
        self.source = {
            "@timestamp": "2026-11-25T16:08:44Z",
            "url": {"path": "/api/users/1", "query": ""},
            "http": {"request": {"id": "gateway-1", "method": "GET", "body": {"bytes": 0}},
                     "response": {"status_code": 200, "body": {"bytes": 42}}},
            "ap_eye": {"duration_ms": 12, "upstream_status": "200",
                       "request": {"headers": {"x-request-id": "request-1",
                                               "authorization": "hmac:0123456789abcdef",
                                               "cookie": "private-cookie"},
                                   "body": {"content": {"private": "request-secret"}}},
                       "response": {"body": {"content": {"private": "response-secret"}}}}}

    def test_bulk_keeps_only_safe_metadata_and_deterministic_id(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(handoff, "es_source", return_value=self.source):
                result = handoff.export_es_bulk(Path(directory), [self.row], "http://localhost:9200", "private")
            lines = (Path(directory) / "es-bulk.ndjson").read_text(encoding="utf-8").splitlines()
        self.assertEqual(result["documents"], 1)
        self.assertEqual(json.loads(lines[0])["index"]["_id"], "run-1:request-1")
        document = json.loads(lines[1])
        self.assertEqual(document["http"]["response"]["body"]["bytes"], 42)
        self.assertEqual(document["issue214"]["outcome_label"], "unreviewed")
        self.assertNotIn("request-secret", lines[1])
        self.assertNotIn("response-secret", lines[1])
        self.assertNotIn("private-cookie", lines[1])
        self.assertNotIn("private", lines[1])

    def test_unmasked_authorization_is_rejected(self):
        self.source["ap_eye"]["request"]["headers"]["authorization"] = "Bearer private-token"
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(handoff, "es_source", return_value=self.source):
                with self.assertRaisesRegex(ValueError, "masked actor fingerprint"):
                    handoff.export_es_bulk(Path(directory), [self.row], "http://localhost:9200", "private")

    def test_source_es_password_cannot_be_sent_to_remote_host(self):
        self.assertEqual(handoff.local_es_url("http://127.0.0.1:19200/"), "http://127.0.0.1:19200")
        for url in ("https://127.0.0.1:19200", "http://example.com:9200",
                    "http://127.0.0.1:19200/other"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "local loopback"):
                handoff.local_es_url(url)


if __name__ == "__main__":
    unittest.main()
