"""Research-corpus extraction must not turn source artifacts into detector evidence."""
import unittest

from ap_eye.research.api_corpus.adapters.fur_api import parse_fur
from ap_eye.research.api_corpus.adapters.atrdf import parse_atrdf
from ap_eye.research.api_corpus.adapters.restcov import parse_restcov
from ap_eye.research.api_corpus.pipeline import build_fur_corpus, build_atrdf_corpus, build_restcov_corpus
import hashlib
import json
import tempfile
from pathlib import Path


class RESTCovAdapterTests(unittest.TestCase):
    def test_spec_mapping_keeps_unmatched_404_unlabelled(self):
        spec = {"basePath": "/v2", "paths": {"/pet/{petId}": {"get": {}}}}
        pairs = [("GET /v2/pet/3 HTTP/1.1\r\nAuthorization: Bearer ***",
                  "HTTP/1.1 200 OK\r\nDate: Mon, 01 Jan 2024 00:00:00 GMT\r\n\r\n"),
                 ("GET /v2/not-in-spec HTTP/1.1\r\n\r\n", "HTTP/1.1 404 Not Found\r\n\r\n")]
        events, labels, excluded = parse_restcov(pairs, spec, b"test-local-key", source_digest="zip-hash")
        self.assertEqual((len(events), len(labels), excluded), (2, 2, {}))
        self.assertEqual(events[0]["route_mapping_status"], "matched")
        self.assertEqual(events[1]["route_mapping_status"], "unmatched")
        self.assertEqual(events[0]["time_basis"], "response_date_header")
        self.assertIsNone(events[1]["timestamp"])
        self.assertEqual(events[0]["principal_kind"], "authorization_fingerprint_not_account")
        self.assertTrue(all(x["original_label"] is None for x in labels))
        self.assertNotIn("canary", repr(events))
        self.assertNotIn("not-in-spec", repr(events))

    def test_build_restcov_has_unknown_truth_not_normal(self):
        spec = {"basePath": "/v2", "paths": {"/pet": {"get": {}}}}
        pairs = [("GET /v2/pet HTTP/1.1\r\n\r\n", "HTTP/1.1 200 OK\r\n\r\n")]
        with tempfile.TemporaryDirectory() as root:
            result = build_restcov_corpus(pairs, spec, Path(root), b"test-local-key", source_digest="zip-hash")
            self.assertEqual(result["audit"]["label_counts"], {None: 1})
            self.assertEqual(result["audit"]["route_mapping_status"], {"matched": 1})

    def test_url_signature_candidate_is_computed_without_storing_query(self):
        spec = {"basePath": "/v2", "paths": {"/pet": {"get": {}}}}
        pairs = [("GET /v2/pet?file=../../etc/passwd HTTP/1.1\r\n\r\n", "HTTP/1.1 200 OK\r\n\r\n")]
        events, _, _ = parse_restcov(pairs, spec, b"test-local-key", source_digest="zip-hash")
        self.assertTrue(events[0]["features"]["url_signature_candidate"])
        self.assertNotIn("passwd", repr(events))


class ATRDFAdapterTests(unittest.TestCase):
    def test_path_evidence_and_attack_label_are_isolated(self):
        rows = [{"request": {"method": "GET", "url": "https://invalid.test/api/../secret?token=canary",
                             "headers": {"Date": "Mon, 01 Jan 2024 00:00:00 GMT", "Cookie": "session=canary"},
                             "Attack_Tag": "Directory Traversal"},
                 "response": {"status_code": 200}}]
        events, labels, excluded = parse_atrdf(rows, "atrdf-1", b"test-local-key", source_digest="archive-hash")
        self.assertEqual((len(events), len(labels), excluded), (1, 1, {}))
        self.assertTrue(events[0]["features"]["path_dotdot_segment"])
        self.assertTrue(events[0]["features"]["url_signature_candidate"])
        self.assertEqual(events[0]["principal_kind"], "cookie_fingerprint_not_account")
        self.assertEqual(labels[0]["original_attack_type"], "Directory Traversal")
        self.assertEqual(events[0]["route_mapping_status"], "no_spec")
        self.assertNotIn("canary", repr(events))
        self.assertNotIn("Directory Traversal", repr(events))

    def test_build_atrdf_writes_request_labels_only_to_labels_file(self):
        rows = [{"request": {"method": "GET", "url": "/api/../secret?token=canary",
                             "headers": {"Date": "Mon, 01 Jan 2024 00:00:00 GMT"},
                             "Attack_Tag": "Directory Traversal"}, "response": {"status_code": 200}}]
        with tempfile.TemporaryDirectory() as root:
            result = build_atrdf_corpus(rows, Path(root), b"test-local-key", source_digest="archive-hash")
            self.assertEqual(result["audit"]["events"], 1)
            self.assertEqual(result["splits"], {"atrdf-1-train": "discovery_previously_inspected"})
            self.assertNotIn("Traversal", (Path(root) / "events.jsonl").read_text())
            self.assertIn("Traversal", (Path(root) / "labels.jsonl").read_text())
            self.assertNotIn("canary", (Path(root) / "events.jsonl").read_text())

    def test_same_generator_validation_is_not_called_external(self):
        rows = [{"request": {"method": "GET", "url": "/a", "headers": {"Date": "Mon, 01 Jan 2024 00:00:00 GMT"},
                             "Attack_Tag": "SQL Injection"},
                 "response": {"status_code": 200}}]
        with tempfile.TemporaryDirectory() as root:
            result = build_atrdf_corpus(rows, Path(root), b"test-local-key", source_digest="val-digest", dataset_id="atrdf-1-val")
            self.assertEqual(result["splits"], {"atrdf-1-val": "check_same_generator_previously_unexamined"})

    def test_untagged_rows_are_normal_when_other_rows_in_the_file_are_tagged(self):
        # This source has no explicit "normal" marker: a benign request simply
        # has no Attack_Tag key at all (verified against the real train file,
        # which reproduces exactly the known 2264 tagged / 2018 untagged split).
        rows = [{"request": {"method": "GET", "url": "/a", "headers": {"Date": "Mon, 01 Jan 2024 00:00:00 GMT"},
                             "Attack_Tag": "RCE"}, "response": {"status_code": 200}},
                {"request": {"method": "GET", "url": "/b", "headers": {"Date": "Mon, 01 Jan 2024 00:00:01 GMT"}},
                 "response": {"status_code": 200}}]
        events, labels, excluded = parse_atrdf(rows, "atrdf-1", b"test-local-key", source_digest="archive-hash")
        self.assertEqual(excluded, {})
        self.assertEqual([l["original_label"] for l in labels], ["anomaly", "normal"])
        self.assertEqual([l["label_unit"] for l in labels], ["request", "request"])
        self.assertIsNone(labels[1]["original_attack_type"])

    def test_unlabelled_validation_rows_are_not_called_normal(self):
        rows = [{"request": {"method": "GET", "url": "/a", "headers": {"Date": "Mon, 01 Jan 2024 00:00:00 GMT"}},
                 "response": {"status_code": 200}}]
        events, labels, excluded = parse_atrdf(rows, "atrdf-1-val", b"test-local-key", source_digest="archive-hash")
        self.assertEqual(len(events), 1)
        self.assertIsNone(labels[0]["original_label"])
        self.assertEqual(labels[0]["label_unit"], "unlabelled")

    def test_missing_request_date_is_excluded_not_replaced_with_response_time(self):
        rows = [{"request": {"method": "GET", "url": "/a", "headers": {}, "Attack_Tag": "RCE"},
                 "response": {"status_code": 200}}]
        events, labels, excluded = parse_atrdf(rows, "atrdf-1", b"test-local-key", source_digest="archive-hash")
        self.assertEqual((events, labels, excluded), ([], [], {"missing_or_invalid_request_date": 1}))


class FURAdapterTests(unittest.TestCase):
    def test_normalized_event_separates_label_and_pseudonymizes_source(self):
        csv = ("timestamp,method,request_url,status,source_ip,type\n"
               "2024/01/02 03:04, GET ,https://example.invalid/api/items/7?secret=canary,200,198.51.100.2,normal\n").encode()
        events, labels, excluded = parse_fur(csv, "fur-train", b"test-local-key", source_digest="source-hash")
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["timestamp"], "2024-01-02T03:04:00+00:00")
        self.assertEqual(event["time_basis"], "request_minute_assumed_utc")
        self.assertEqual(event["principal_kind"], "source_ip_proxy")
        self.assertEqual(event["status"], 200)
        self.assertEqual(event["method"], "GET")
        self.assertEqual(labels[0]["original_label"], "normal")
        self.assertEqual(labels[0]["label_unit"], "request")
        self.assertEqual(excluded, {})
        self.assertEqual(event["event_id"], labels[0]["event_id"])
        self.assertNotIn("198.51.100.2", repr(events))
        self.assertNotIn("secret=canary", repr(events))
        self.assertNotIn("normal", repr(events))

    def test_invalid_row_is_excluded_without_making_a_normal_label(self):
        csv = ("timestamp,method,request_url,status,source_ip,type\n"
               "not-a-time,GET,/api/items,200,,normal\n").encode()
        events, labels, excluded = parse_fur(csv, "fur-train", b"test-local-key", source_digest="source-hash")
        self.assertEqual(events, [])
        self.assertEqual(labels, [])
        self.assertEqual(excluded, {"invalid_timestamp": 1})

    def test_bad_status_is_classified_as_invalid_http(self):
        csv = ("timestamp,method,request_url,status,source_ip,type\n"
               "2024/01/02 03:04,GET,/api/items,garbage,,normal\n").encode()
        events, labels, excluded = parse_fur(csv, "fur-train", b"test-local-key", source_digest="source-hash")
        self.assertEqual((events, labels, excluded), ([], [], {"invalid_http": 1}))

    def test_build_writes_separate_observations_and_labels_without_raw_values(self):
        fixture = ("timestamp,method,request_url,status,source_ip,type\n"
                   "2024/01/02 03:04,GET,https://example.invalid/api/items/7?secret=canary,200,198.51.100.2,normal\n"
                   "not-a-time,GET,/api/items,200,,normal\n").encode()
        with tempfile.TemporaryDirectory() as root:
            result = build_fur_corpus({"fur-train": fixture}, Path(root), b"test-local-key")
            self.assertEqual(result["sources"]["fur-train"]["source_rows"], 2)
            self.assertEqual(result["sources"]["fur-train"]["retained"], 1)
            self.assertEqual(result["sources"]["fur-train"]["sha256"], hashlib.sha256(fixture).hexdigest())
            events = [json.loads(line) for line in (Path(root) / "events.jsonl").read_text().splitlines()]
            labels = [json.loads(line) for line in (Path(root) / "labels.jsonl").read_text().splitlines()]
            self.assertEqual(len(events), len(labels))
            self.assertEqual(result["audit"]["label_counts"], {"normal": 1})
            self.assertEqual(result["splits"], {"fur-train": "discovery_previously_inspected"})
            for output in Path(root).iterdir():
                self.assertNotIn("198.51.100.2", output.read_text())
                self.assertNotIn("secret=canary", output.read_text())

    def test_url_signature_candidate_sees_query_but_does_not_store_it(self):
        csv = ("timestamp,method,request_url,status,source_ip,type\n"
               "2024/01/02 03:04,POST,/afterSaleServices/x/../../../sys_log/,200,198.51.100.2,anomaly\n"
               "2024/01/02 03:05,GET,/collections?page=3&limit=5%20OR%20'a'='a',200,198.51.100.2,anomaly\n"
               "2024/01/02 03:06,GET,/products/3321,200,198.51.100.2,normal\n").encode()
        events, labels, excluded = parse_fur(csv, "fur-train", b"test-local-key", source_digest="source-hash")
        self.assertEqual(excluded, {})
        flags = [e["features"]["url_signature_candidate"] for e in events]
        self.assertEqual(flags, [True, True, False])
        self.assertNotIn("sys_log", repr(events))
        self.assertNotIn("'a'='a'", repr(events))


if __name__ == "__main__":
    unittest.main()
