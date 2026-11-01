"""Shared evidence contract, including adapter/guard failures without ARTEX."""

import copy
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from ap_eye.evidence import failure_response, interpret_response, serialize_evidence
from ap_eye.guard import ScanBoundary
from ap_eye.targets import parse_config
from ap_eye.verdict import judge_read


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.config = parse_config({
            "version": 1, "name": "evidence-test", "base_url": "http://127.0.0.1:1", "max_requests": 2,
            "accounts": [
                {"name": "bob", "principal": "2", "auth": {"type": "cookie", "env": "BOB_COOKIE"}},
                {"name": "alice", "principal": "1", "auth": {"type": "cookie", "env": "ALICE_COOKIE"}},
            ],
            "apis": [{"key": "notes", "method": "GET", "path": "/notes/{id}",
                      "response": {"items": "/data", "id": "/id", "owner": "/creatorId"},
                      "objects": [{"id": "6", "owner_account": "bob", "reader_accounts": ["alice"],
                                   "policy": {"owner": "2", "visibility": "private", "allowed_readers": ["2"]}}]}],
        })
        self.api = self.config.apis[0]
        self.boundary = ScanBoundary(self.config, approved=True,
                                     environ={"BOB_COOKIE": "session=owner-secret",
                                              "ALICE_COOKIE": "session=reader-secret"})

    def response(self, *, account="bob", status=200, body=None, error=None):
        return {"account": account, "status": status, "body": body, "error": error}

    def interpret(self, body, **kwargs):
        return interpret_response(self.response(body=body, **kwargs), self.api, "6")

    def publish(self, response, account="bob"):
        return serialize_evidence(response, account=self.config.account(account), redact=self.boundary.redact)

    def verdict(self, other, *, owner=None, policy=None):
        return judge_read("6", owner or self.interpret({"data": {"id": 6, "creatorId": 2}}), other,
                          policy or self.api.objects[0].policy.as_dict(), owner_account="bob", other_account="alice",
                          owner_principal="2", other_principal="1")[0]

    def test_two_accounts_preserve_returned_id_types_and_fixed_fields(self):
        rows = []
        with patch("ap_eye.guard.boundary.http.client.HTTPConnection") as connection:
            for account, returned_id in (("bob", 6), ("alice", "6")):
                response = self.interpret({"data": {"id": returned_id, "creatorId": 2}}, account=account)
                rows.append(response)
                evidence = self.publish(response, account)
                self.assertEqual(evidence, {"account": account, "status": 200, "record_id": returned_id,
                                            "owner": "2", "error": None})
                self.assertIs(type(evidence["record_id"]), type(returned_id))
            connection.assert_not_called()
        self.assertEqual(self.verdict(rows[1], owner=rows[0]), "BOLA")
        self.assertEqual(self.boundary.requests_sent, 0)

    def test_escaped_pointers_and_array_selectors(self):
        api = replace(self.api, items_pointer="/data/a~1b/0", id_pointer="/~0id", owner_pointer="/owner/id")
        response = self.response(body={"data": {"a/b": [{"~id": 6, "owner": {"id": 2}}]}})
        self.assertEqual(interpret_response(response, api, "6")["body"], {"id": 6, "owner": "2"})
        api = replace(api, items_pointer="/data/a~1b/01")
        self.assertEqual(interpret_response(response, api, "6")["error"], "response_mapping_failed")

    def test_missing_ambiguous_and_unmappable_objects_never_invent_ids(self):
        cases = [
            ({"data": {"id": 7, "creatorId": 2}}, "object_missing"),
            ({"data": []}, "object_missing"),
            ({"data": [{"id": 6, "creatorId": 2}, {"id": "6", "creatorId": 2}]}, "ambiguous_object"),
            ({"data": {"id": 6}}, "response_mapping_failed"),
            ({"other": []}, "response_mapping_failed"),
            ({"data": "not an object"}, "response_mapping_failed"),
        ]
        for body, error in cases:
            with self.subTest(body=body):
                response = self.interpret(body, account="alice")
                self.assertEqual(self.publish(response, "alice"),
                                 {"account": "alice", "status": 200, "record_id": None, "owner": None, "error": error})
                self.assertEqual(self.verdict(response), "보류")

    def test_null_bool_float_and_empty_identifiers_are_not_confirmed(self):
        for field in ("id", "creatorId"):
            for value in (None, True, False, 6.0, "", [], {}):
                with self.subTest(field=field, value=value):
                    response = self.interpret({"data": {**{"id": 6, "creatorId": 2}, field: value}})
                    self.assertEqual(response["error"], "response_mapping_failed")
                    self.assertIsNone(self.publish(response)["record_id"])

    def test_policy_and_response_owner_are_not_inferred_from_each_other(self):
        wrong_owner = self.interpret({"data": {"id": 6, "creatorId": 1}}, account="alice")
        self.assertEqual(self.publish(wrong_owner, "alice")["owner"], "1")
        self.assertEqual(self.verdict(wrong_owner), "보류")

    def test_adapter_and_guard_failures_are_hold_without_a_target_status(self):
        for source, reason in (("adapter", "transport_error"), ("adapter", "timeout"),
                               ("adapter", "unavailable"), ("adapter", "invalid_response"),
                               ("guard", "approval_required"), ("guard", "method_not_allowed"),
                               ("guard", "target_out_of_scope"), ("guard", "account_not_approved"),
                               ("guard", "request_budget_exceeded"), ("guard", "time_budget_exceeded")):
            with self.subTest(source=source, reason=reason):
                response = failure_response(self.config.account("alice"), source=source, reason=reason)
                response = interpret_response(response, self.api, "6")
                self.assertEqual(self.publish(response, "alice"),
                                 {"account": "alice", "status": None, "record_id": None,
                                  "owner": None, "error": f"{source}_{reason}"})
                self.assertEqual(self.verdict(response), "보류")

    def test_actual_target_denial_requires_confirmed_owner_and_policy(self):
        for status in (403, 404):
            response = self.interpret({"secret": "raw-denial-body"}, account="alice", status=status)
            self.assertEqual(self.publish(response, "alice"),
                             {"account": "alice", "status": status, "record_id": None, "owner": None, "error": None})
            self.assertEqual(self.verdict(response), "정상")
            self.assertEqual(self.verdict(response, owner=self.interpret({"data": []})), "보류")
            self.assertEqual(judge_read("6", self.interpret({"data": {"id": 6, "creatorId": 2}}),
                                       response, None, owner_principal="2", other_principal="1")[0], "보류")
        for status in (401, 500):
            self.assertEqual(self.verdict(self.interpret(None, account="alice", status=status)), "보류")

    def test_existing_transport_and_decode_errors_preserve_observed_status(self):
        for status, error in ((None, "transport_error"), (200, "transport_error"),
                              (200, "time_budget_exceeded"), (200, "invalid_json"),
                              (200, "response_too_large"), (302, "redirect_blocked")):
            with self.subTest(status=status, error=error):
                response = self.interpret({"data": {"id": 6, "creatorId": 2}}, account="alice",
                                          status=status, error=error)
                evidence = self.publish(response, "alice")
                self.assertEqual((evidence["status"], evidence["error"]), (status, error))
                self.assertIsNone(evidence["record_id"])
                self.assertEqual(self.verdict(response), "보류")

    def test_public_evidence_strips_extra_fields_and_redacts_reflected_cookie_values(self):
        raw = self.response(body={"data": {"id": "owner-secret", "creatorId": "reader-secret",
                                           "text": "raw-sensitive-body"}})
        raw.update(headers={"Cookie": "session=owner-secret"}, debug="raw-sensitive-debug")
        original = copy.deepcopy(raw)
        interpreted = interpret_response(raw, self.api, "owner-secret")
        self.assertEqual(set(interpreted), {"account", "status", "body", "error"})
        evidence = self.publish(interpreted)
        self.assertEqual(evidence, {"account": "bob", "status": 200, "record_id": "[REDACTED]",
                                    "owner": "[REDACTED]", "error": None})
        for value in ("owner-secret", "reader-secret", "raw-sensitive", "Cookie", "BOB_COOKIE", "body"):
            self.assertNotIn(value, json.dumps(evidence))
        self.assertEqual(raw, original)

    def test_account_mismatch_is_rejected_without_relabeling_the_response(self):
        response = self.interpret({"data": {"id": 6, "creatorId": 2}}, account="alice")
        with self.assertRaisesRegex(ValueError, "approved account"):
            self.publish(response, "bob")

    def test_invalid_transport_envelopes_fail_closed_without_echoing_input(self):
        base = self.response(body={"data": {"id": 6, "creatorId": 2}})
        cases = [None, {}, {**base, "status": None}, {**base, "status": True}, {**base, "status": 200.0},
                 {**base, "status": "403"}, {**base, "status": 600},
                 {**base, "error": "exception-with-owner-secret"}, {**base, "error": {"secret": "reader-secret"}},
                 {**base, "status": 403, "error": "adapter_transport_error"},
                 {**base, "status": 403, "error": "guard_target_out_of_scope"}]
        for response in cases:
            with self.subTest(response=response), self.assertRaises(ValueError) as raised:
                interpret_response(response, self.api, "6")
            self.assertNotIn("owner-secret", str(raised.exception))
            self.assertNotIn("reader-secret", str(raised.exception))
        with self.assertRaisesRegex(ValueError, "Unknown failure"):
            failure_response(self.config.account("bob"), source="adapter", reason="exception-with-owner-secret")
        with self.assertRaisesRegex(ValueError, "interpreted response"):
            self.publish(base)


if __name__ == "__main__":
    unittest.main()
