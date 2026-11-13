"""Contract and false-proof regressions. Actual Docker/LLM proof uses worker_lab check."""

import copy
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ap_eye.scanner.scopeweaver import ADAPTER_URL, TOOL_KEY, get_tool_spec, unwrap_result
from ap_eye.evidence import serialize_evidence
from ap_eye.guard import ScanBoundary
from ap_eye.targets import parse_config
from ap_eye.tests.test_configured_scan import configuration
from scopeweaver_lab.worker_audit import audit_controlled, audit_worker


class RuntimeBundleTests(unittest.TestCase):
    def test_fallback_comparison_validates_new_schema_and_retains_legacy_core_checks(self):
        from ap_eye.tests.test_evidence_v3 import extended_scan
        from scopeweaver_lab.worker_verify import common_evidence_rows
        current = extended_scan()
        legacy = {'execution': {'evidence_version': 1}, 'findings': [{'evidence': [
            {'account': alias, 'status': 200, 'record_id': 9, 'owner': '42', 'error': None}
            for alias in ('writer', 'reader')]}]}
        self.assertEqual(common_evidence_rows(current), common_evidence_rows(legacy))
        changed = copy.deepcopy(current)
        changed['findings'][0]['evidence'][1]['owner'] = 7
        self.assertNotEqual(common_evidence_rows(changed), common_evidence_rows(legacy))
        for change in (lambda s: s['execution'].update(evidence_version=99),
                       lambda s: s['findings'][0]['evidence'][0].update(body='private'),
                       lambda s: s['findings'][0]['evidence'][0]['facts'][0].update(type='boolean'),
                       lambda s: s['findings'][0]['evidence'][0].update(owner=None, extraction={
                           'record_id':'value', 'owner':'redacted', 'visibility':'value'})):
            malformed = copy.deepcopy(current)
            change(malformed)
            with self.assertRaises(ValueError):
                common_evidence_rows(malformed)
        # The immutable #103 artifact is still read as v1, without rewriting it.
        baseline = json.loads((Path(__file__).resolve().parents[3] /
            'docs/target-connection/2026-11-02-memos-issue103/report.json').read_text(encoding='utf-8'))['active_scan']
        self.assertEqual(len(common_evidence_rows(baseline)), 10)

    def test_generated_worker_and_boundary_bundles_run_configured_fallback(self):
        from scopeweaver_lab.lab import Lab
        # Exercise the real allowlisted archive, rather than copying all product
        # modules from the checkout and accidentally filling dependency gaps.
        for role in ('boundary', 'worker'):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                docker = Mock()
                lab = Lab(docker, Path(directory))
                lab.state = {'volumes': {}}
                with patch.object(lab, 'run_container', return_value='offline-bundle'):
                    lab.python_role(role, release=False)
                archive = docker.execute.call_args.kwargs['data']
                bundle_path = Path(directory) / 'bundle'
                bundle_path.mkdir()
                with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
                    bundle.extractall(bundle_path, filter='data')
                code = '''
import json, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
from ap_eye.scan import scan_target
from ap_eye.guard import ScanBoundary
from ap_eye.targets import parse_config
from ap_eye.query_evidence import QueryKeys
root = Path(sys.argv[1])
config = parse_config(json.loads((root/'memos-local.json').read_text()))
def read(_boundary, api, obj, account):
    return {'account':account, 'status':200, 'error':None, 'body':{'data':{'id':obj, 'creatorId':2}}}
with patch.object(ScanBoundary, 'read', read), patch('socket.socket', side_effect=AssertionError('offline')):
    result = scan_target(config, approved=True, query_keys=QueryKeys(),
                         environ={a.auth_env:'session='+a.name+'-synthetic' for a in config.accounts})
assert len(result['findings']) == 5
assert result['execution']['evidence_version'] == 3
assert result['findings'][0]['evidence'][0]['owner'] == 2
assert result['context']['apis'][0]['query_proof']['state'] == 'empty'
print('Actual runtime bundle: configured fallback completed with 10 synthetic observations')
'''
                result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(bundle_path)],
                                        capture_output=True, text=True, cwd=bundle_path)
                self.assertEqual(result.returncode, 0, result.stderr)


class ToolContractTests(unittest.TestCase):
    def test_only_approved_selectors_are_model_parameters(self):
        spec = get_tool_spec(parse_config(configuration(5231)), "a" * 43)
        self.assertEqual((spec["agents"], spec["enabled"], spec["deferred"]), (["worker"], True, False))
        self.assertEqual(spec["exec"]["url"], ADAPTER_URL)
        self.assertEqual(spec["exec"]["method"], "POST")
        self.assertFalse(spec["exec"]["use_recording_proxy"])
        self.assertEqual(set(spec["schema"]["properties"]), {"api_key", "object_id", "account"})
        self.assertFalse(spec["schema"]["additionalProperties"])
        self.assertNotIn("a" * 43, json.dumps(spec["schema"]))
        self.assertEqual(spec["schema"]["properties"]["account"]["enum"], ["writer", "reader"])
        for token in (None, "short", "a" * 42 + "\n"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                get_tool_spec(parse_config(configuration(5231)), token)

    def test_target_403_is_successful_adapter_evidence(self):
        body = {"evidence": {"account": "alice", "status": 403, "record_id": None, "owner": None, "error": None}}
        result = unwrap_result({"output": json.dumps({"status": 200, "body": json.dumps(body)})}, expected_account="alice")
        self.assertEqual(result["adapter_status"], 200)
        self.assertEqual(result["envelope"]["evidence"]["status"], 403)

    def test_transport_error_and_invalid_payload_do_not_create_target_evidence(self):
        for value, error in (({"is_error": True, "output": "secret upstream failure"}, "adapter_transport_error"),
                             ({"output": "success: got 403"}, "adapter_invalid_response"),
                             ({"output": json.dumps({"status": 200, "body": "null"})}, "adapter_invalid_response")):
            with self.subTest(value=value):
                result = unwrap_result(value, expected_account="alice")
                self.assertIsNone(result["envelope"])
                self.assertEqual(result["transport_error"], error)

    def test_boundary_error_cannot_be_misread_as_target_403(self):
        evidence = {"account": "alice", "status": None, "record_id": None, "owner": None, "error": "guard_target_out_of_scope"}
        def decode(row):
            return unwrap_result({"output": json.dumps({"status": 403, "body": json.dumps({"evidence": row})})}, expected_account="alice")
        self.assertIsNone(decode(evidence)["envelope"]["evidence"]["status"])
        for row in ({**evidence, "status": 403}, {**evidence, "account": "bob"}, {**evidence, "status": True}):
            self.assertEqual(decode(row)["transport_error"], "adapter_invalid_response")

    def test_malformed_common_evidence_is_rejected(self):
        evidence = {"account": "bob", "status": 200, "record_id": 6, "owner": "2", "error": None}
        invalid = [
            {**evidence, "record_id": value} for value in (None, True, 6.0, [], {})
        ] + [
            {**evidence, "owner": value} for value in (None, 2, True, [])
        ] + [
            {**evidence, "status": None, "record_id": None, "owner": None},
            {**evidence, "error": ""}, {**evidence, "error": False},
            {**evidence, "status": 403}, {**evidence, "error": "object_missing"},
        ]
        for row in invalid:
            with self.subTest(row=row):
                result = unwrap_result({"output": json.dumps({"status": 200, "body": json.dumps({"evidence": row})})},
                                       expected_account="bob")
                self.assertEqual(result["transport_error"], "adapter_invalid_response")
                self.assertIsNone(result["envelope"])
        for value in (None, [], "success"):
            with self.subTest(value=value):
                self.assertEqual(unwrap_result(value, expected_account="bob")["transport_error"], "adapter_invalid_response")

    def test_adapter_failure_cannot_carry_successful_target_evidence(self):
        body = {"evidence": {"account": "alice", "status": 403, "record_id": None, "owner": None, "error": None}}
        result = unwrap_result({"output": json.dumps({"status": 503, "body": json.dumps(body)})}, expected_account="alice")
        self.assertEqual(result["transport_error"], "adapter_invalid_response")

    def test_redaction_expansion_preserves_valid_public_identifiers(self):
        config = parse_config(configuration(5231))
        boundary = ScanBoundary(config, approved=True, environ={"TEST_OWNER": "abcd", "TEST_READER": "efgh"})
        value = "x" * 124 + "abcd"
        row = serialize_evidence({"account": "writer", "status": 200, "body": {"id": value, "owner": value}, "error": None},
                                 account=config.account("writer"), redact=boundary.redact)
        self.assertGreater(len(row["record_id"]), 128)
        self.assertGreater(len(row["owner"]), 128)
        result = unwrap_result({"output": json.dumps({"status": 200, "body": json.dumps({"evidence": row})})},
                               expected_account="writer")
        self.assertIsNone(result["transport_error"])
        self.assertEqual(result["envelope"]["evidence"], row)
        self.assertEqual(boundary.requests_sent, 0)


def proof_fixture():
    activity, events, receipts = [], [], []
    for index, account, status in ((1, "bob", 200), (2, "alice", 403)):
        selection = {"api_key": "detail", "object_id": "6", "account": account}
        envelope = {"execution": {"run_id": "test-run", "request_id": f"test-run:{index}", "llm_used": True},
                    "evidence": {"account": account, "status": status, "record_id": 6 if account == "bob" else None,
                                 "owner": "2" if account == "bob" else None, "error": None}}
        common = {"worker": "work#1", "intent_id": "2", "tool": TOOL_KEY, "tool_use_id": f"call-{index}", "is_error": False}
        activity += [{**common, "seq": index * 2, "kind": "tool_use", "detail": json.dumps(selection)},
                     {**common, "seq": index * 2 + 1, "kind": "tool_result",
                      "detail": json.dumps({"status": 200, "body": json.dumps(envelope)})}]
        events.append({"request_id": f"test-run:{index}", "selection": selection, "envelope": envelope,
                       "adapter_status": 200, "target_indexes": [index]})
        receipts.append({"method": "GET", "path": "/api/memo/6"})
    activity.append({"seq": 6, "worker": "work#1", "intent_id": "2", "kind": "result", "is_error": False,
                     "input_tokens": 123, "output_tokens": 45})
    return activity, events, receipts


class EvidenceJoinTests(unittest.TestCase):
    def test_two_account_calls_require_all_four_records(self):
        result = audit_worker(*proof_fixture(), "test-run")
        self.assertEqual(len(result["matched"]), 2)
        self.assertFalse(result["final_text_used_as_evidence"])

    def test_final_text_registration_and_manual_test_are_not_worker_proof(self):
        rows, events, receipts = proof_fixture()
        for activity in ([{"kind": "text", "detail": "Two GETs succeeded"}], [], rows[:-1]):
            with self.subTest(activity=activity), self.assertRaises(ValueError):
                audit_worker(activity, events, receipts, "test-run")
        rows[0]["worker"] = "manual-controller"
        with self.assertRaises(ValueError):
            audit_worker(rows, events, receipts, "test-run")

    def test_missing_forged_replayed_or_cross_intent_result_fails(self):
        for field, value in (("tool_use_id", "different"), ("worker", "work#2"), ("intent_id", "other"),
                             ("is_error", True), ("seq", 0), ("detail", '{"status":200,"body":"null"}')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                rows, events, receipts = proof_fixture()
                rows[1][field] = value
                audit_worker(rows, events, receipts, "test-run")
        rows, events, receipts = proof_fixture()
        rows[3]["tool_use_id"] = rows[1]["tool_use_id"]
        with self.assertRaises(ValueError):
            audit_worker(rows, events, receipts, "test-run")

    def test_two_pairs_from_different_worker_intents_are_not_one_completed_task(self):
        for field, value in (("worker", "work#2"), ("intent_id", "other-intent")):
            rows, events, receipts = proof_fixture()
            rows[2][field] = rows[3][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit_worker(rows, events, receipts, "test-run")

    def test_wrong_run_trace_receipt_or_unaccounted_request_fails(self):
        for mutate in (lambda e, r: e[0].update(request_id="forged"),
                       lambda e, r: e[0].update(target_indexes=[]),
                       lambda e, r: e[1].update(target_indexes=[1]),
                       lambda e, r: e[0].update(target_indexes=[1, 2]),
                       lambda e, r: e.append(copy.deepcopy(e[0])),
                       lambda e, r: r[0].update(method="POST")):
            rows, events, receipts = proof_fixture()
            mutate(events, receipts)
            with self.assertRaises(ValueError):
                audit_worker(rows, events, receipts, "test-run")
        with self.assertRaises(ValueError):
            audit_worker(*proof_fixture(), "another-run")

    def test_closed_adapter_must_add_zero_requests(self):
        rows = [{"transport_error": "adapter_transport_error"}]
        audit_controlled("unavailable", rows, [], {"requests_sent": 0, "target_indexes": []})
        with self.assertRaises(ValueError):
            audit_controlled("unavailable", rows, [], {"requests_sent": 1, "target_indexes": [1]})


class FailedRunEvidenceTests(unittest.TestCase):
    def test_observation_timeout_retains_independent_boundary_records(self):
        from scopeweaver_lab.worker_verify import verify
        _, events, receipts = proof_fixture()
        final = {"status": "failed", "stop_reason": "time_budget_exceeded", "requests_sent": 2}
        with tempfile.TemporaryDirectory() as directory:
            lab = SimpleNamespace(directory=Path(directory), state={"status": "ready_unapproved"},
                                  name=lambda role: role, scenario=Mock(return_value={"run_id": "test-run"}),
                                  stop_scenario=Mock(return_value=final), docker=Mock())
            lab.docker.read.side_effect = lambda role, path: (
                events if path.endswith("worker-events.json") else receipts if path.endswith("target-receipts.json") else [])
            with patch("scopeweaver_lab.worker_verify.check_runtime"), \
                    patch("scopeweaver_lab.worker_verify.isolation", return_value={}), \
                    patch("scopeweaver_lab.worker_verify.audit_controlled"), \
                    patch("scopeweaver_lab.worker_verify.probe", return_value={"id": "test-task"}) as probe, \
                    patch("scopeweaver_lab.worker_verify.time.monotonic", side_effect=[0, 0, 901]):
                with self.assertRaisesRegex(ValueError, "bounded observation window"):
                    verify(lab)
            saved = Path(directory) / "worker-observations.json"
            self.assertTrue(saved.exists(), "Timeout discarded the independent trace before teardown")
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8")),
                             {"adapter_events": events, "target_receipts": receipts, "final": final})
            probe.assert_any_call(lab, "pause")
            lab.stop_scenario.assert_called_with("worker")


if __name__ == "__main__":
    unittest.main()
