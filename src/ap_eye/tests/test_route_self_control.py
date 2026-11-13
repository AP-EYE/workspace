"""A self-read control narrows the existing GET boundary, never opens a second identity."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from ap_eye.guard import ScanBoundary, ScopeDenied
from ap_eye.scanner.scopeweaver import get_tool_spec
from ap_eye.targets import parse_config
from scopeweaver_lab.routes_cases import cases, configuration
from scopeweaver_lab.routes_config import experiment_config
from scopeweaver_lab.routes_catalog import expanded_cases


class SelfControlTests(unittest.TestCase):
    def test_memos24_request_mapping_matches_original_evaluation_input(self):
        source = Path(__file__).resolve().parents[3] / "docs/akto/baseline/runs/20261021-memos090-har/provenance/cases.jsonl"
        rows = [json.loads(line) for line in source.read_text(encoding="utf-8-sig").splitlines()]
        authenticated = {r["case_id"]: r for r in rows if r["requester"] in {"alice", "bob"}}
        mapped = [c for c in expanded_cases() if c["case_id"].startswith("M")]
        self.assertEqual({c["source_case"] for c in mapped}, set(authenticated))
        self.assertEqual(len(mapped), 24)
        for case in mapped:
            original = authenticated[case["source_case"]]
            self.assertEqual((case["reader"], case["owner"], case["path"]),
                             (original["requester"], original["owner"], original["path"]))
            self.assertNotIn("gold_label", case)

    def test_narrowing_preserves_scope_and_rejects_other_account_before_network(self):
        source = configuration(cases()[2], requests=2, seconds=30)
        config = experiment_config(source, self_account="bob")
        original = parse_config(source)
        self.assertEqual(config.base_url, original.base_url)
        self.assertEqual(config.max_requests, 2)
        self.assertEqual(config.max_duration_seconds, 30)
        self.assertEqual(config.apis[0].request_path(6), original.apis[0].request_path(6))
        self.assertEqual([a.name for a in config.accounts], ["bob"])
        self.assertEqual(config.apis[0].objects[0].reader_accounts, ("bob",))
        spec = get_tool_spec(config, "a" * 48)
        self.assertEqual(spec["schema"]["properties"]["account"]["enum"], ["bob"])
        boundary = ScanBoundary(config, approved=True, environ={"AP_EYE_MEMOS_BOB_COOKIE": "test=bob"})
        with patch("http.client.HTTPConnection") as network, self.assertRaises(ScopeDenied):
            boundary.read("read", 6, "alice")
        network.assert_not_called()
        self.assertEqual(boundary.requests_sent, 0)

    def test_malformed_config_and_nonowner_cannot_use_control_as_bypass(self):
        source = configuration(cases()[2])
        with self.assertRaises(ValueError):
            experiment_config(source, self_account="alice")
        source["base_url"] = "http://192.0.2.1"
        with self.assertRaises(ValueError):
            experiment_config(source, self_account="bob")


if __name__ == "__main__":
    unittest.main()
