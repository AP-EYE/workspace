"""Contract and false-proof regressions. Actual Docker/LLM proof uses worker_lab check."""

import copy
import json
import unittest

from ap_eye.scanner.scopeweaver import ADAPTER_URL, TOOL_KEY, get_tool_spec, unwrap_result
from ap_eye.targets import parse_config
from ap_eye.tests.test_configured_scan import configuration
from scopeweaver_lab.worker_audit import audit_controlled, audit_worker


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


if __name__ == "__main__":
    unittest.main()
