"""Product v2 extraction, serialization and conservative historical reuse."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.evidence import (interpret_response_v2, serialize_evidence_v2, read_evidence,
                             interpret_response, serialize_evidence)
from ap_eye.evidence_reuse import assess_reuse, evidence_digest
from ap_eye.guard import ScanBoundary
from ap_eye.scan import scan_target, run_configured
from ap_eye.targets import parse_config
from ap_eye.tests.test_configured_scan import configuration, SECRETS
from ap_eye.tests import test_configured_scan as legacy_tests

AT = "2026-11-13T05:00:00+00:00"


def v2_config():
    data = configuration()
    data["target_revision"] = "synthetic-v1"
    data["apis"][0]["response"]["visibility"] = "/visibility"
    for a in data["accounts"]:
        a["role"] = "member"
    return data


def requirements(scan):
    # A consumer must build this from the policy's required historical scope;
    # copying here is deliberate only for the exact-context positive control.
    return {"expected_context": deepcopy(scan["context"]), "api_key": "notes", "object_id": 9,
            "owner_account": "writer", "reader_account": "reader",
            "required_types": {"record_id": ["integer"], "owner": ["integer"], "visibility": ["string"]},
            "require_verified_identity": False}


def synthetic_scan(*, visibility="PRIVATE", owner=42, reader_status=200, data=None):
    def read(_boundary, api, obj, account):
        status = 200 if account == "writer" else reader_status
        return {"account": account, "status": status, "error": None,
                "body": {"data": {"id": 9, "creatorId": owner, "visibility": visibility,
                                  "text": "raw-body-must-not-survive"}}}
    class Clock:
        @staticmethod
        def now(_tz):
            return datetime.fromisoformat(AT)
    with patch.object(ScanBoundary, "read", read), patch("ap_eye.scan.datetime", Clock), patch("socket.socket", side_effect=AssertionError("no sockets")):
        return scan_target(parse_config(data or v2_config()), approved=True, environ=SECRETS,
                           run_id="fixture-run", approval_ref="fixture-approval")


class EvidenceV2Tests(unittest.TestCase):
    def setUp(self):
        self.config = parse_config(v2_config())
        self.api = self.config.apis[0]
        self.boundary = ScanBoundary(self.config, approved=True, environ=SECRETS)

    def publish(self, body, *, api=None, status=200, error=None):
        internal = interpret_response_v2({"account": "writer", "status": status, "body": {"data": body}, "error": error},
                                         api or self.api, 9, observed_at=AT)
        return serialize_evidence_v2(internal, account=self.config.account("writer"), redact=self.boundary.redact)

    def test_json_scalar_types_survive_roundtrip_without_coercion(self):
        for value, kind, state in (("PRIVATE", "string", "value"), (False, "boolean", "value"),
                                   (True, "boolean", "value"), (1, "integer", "value"),
                                   (1.0, "number", "value"), (None, "null", "null")):
            with self.subTest(value=value):
                row = self.publish({"id": 9, "creatorId": 42, "visibility": value})
                restored = read_evidence(json.loads(json.dumps(row)), evidence_version=2)
                self.assertEqual(restored["visibility"], {"type": kind, "value": value})
                self.assertIs(type(restored["visibility"]["value"]), type(value))
                self.assertEqual(restored["extraction"]["visibility"], state)
                self.assertEqual((restored["record_id"], restored["owner"], restored["observed_at"]), (9, 42, AT))

    def test_missing_null_invalid_unconfigured_and_denial_are_distinct(self):
        base = {"id": 9, "creatorId": 42}
        rows = [self.publish(base), self.publish({**base, "visibility": None}),
                self.publish({**base, "visibility": []}),
                self.publish(base, api=replace(self.api, visibility_pointer=None)), self.publish(base, status=403)]
        self.assertEqual([r["extraction"]["visibility"] for r in rows],
                         ["missing", "null", "invalid_type", "not_configured", "not_observed"])
        for value in ({"x": "secret"}, float("nan"), float("inf"), "x" * 257):
            self.assertEqual(self.publish({**base, "visibility": value})["extraction"]["visibility"], "invalid_type")

    def test_nested_escaped_array_mapping_and_malformed_container(self):
        api = replace(self.api, visibility_pointer="/access/a~1b/0/~0visibility")
        row = self.publish({"id": 9, "creatorId": 42, "access": {"a/b": [{"~visibility": False}]}}, api=api)
        self.assertEqual(row["visibility"], {"type": "boolean", "value": False})
        row = self.publish({"id": 9, "creatorId": 42, "access": False}, api=api)
        self.assertEqual(row["extraction"]["visibility"], "invalid_type")

    def test_unique_object_and_owner_states_fail_closed(self):
        for body, error in (([{"id": 9, "creatorId": 42}] * 2, "ambiguous_object"),
                            ([], "object_missing"), ({"id": True, "creatorId": 42}, "response_mapping_failed")):
            row = self.publish(body)
            self.assertEqual(row["error"], error)
            self.assertIsNone(row["record_id"])
        for body, state in (({"id": 9}, "missing"), ({"id": 9, "creatorId": None}, "null"),
                             ({"id": 9, "creatorId": False}, "invalid_type")):
            row = self.publish(body)
            self.assertEqual((row["error"], row["extraction"]["owner"]), ("response_mapping_failed", state))

    def test_tokens_and_full_bodies_do_not_survive_new_fields(self):
        secret = SECRETS["TEST_READER"]
        row = self.publish({"id": 9, "creatorId": secret, "visibility": secret, "text": "private-body"})
        self.assertEqual((row["owner"], row["visibility"]), (None, None))
        self.assertEqual((row["extraction"]["owner"], row["extraction"]["visibility"]), ("redacted", "redacted"))
        for forbidden in (*SECRETS.values(), "private-body", "TEST_READER", "auth"):
            self.assertNotIn(forbidden, json.dumps(row))

    def test_v1_remains_exact_and_legacy_read_does_not_invent_facts(self):
        raw = {"account": "writer", "status": 200, "error": None, "body": {"data": {"id": 9, "creatorId": 42, "visibility": True}}}
        row = serialize_evidence(interpret_response(raw, self.api, 9), account=self.config.account("writer"), redact=self.boundary.redact)
        self.assertEqual(row, {"account": "writer", "status": 200, "error": None, "record_id": 9, "owner": "42"})
        legacy = read_evidence(row, evidence_version=1)
        self.assertIsNone(legacy["observed_at"])
        self.assertIsNone(legacy["visibility"])
        self.assertEqual(legacy["extraction"]["visibility"], "legacy_uncollected")

    def test_parser_optional_extensions_and_rejected_claims(self):
        old = parse_config(configuration())
        self.assertIsNone(old.accounts[0].role)
        self.assertIsNone(old.apis[0].visibility_pointer)
        self.assertIsNone(old.target_revision)
        changes = [lambda d: d["accounts"][0].update(role=True),
                   lambda d: d["accounts"][0].update(verified=True),
                   lambda d: d["accounts"][0].update(principal_source="authenticated"),
                   lambda d: d["apis"][0]["response"].update(visibility=None),
                   lambda d: d["apis"][0]["response"].update(visibility="/bad~2"),
                   lambda d: d.update(target_revision=True), lambda d: d.update(version=2)]
        for change in changes:
            data = v2_config()
            change(data)
            with self.assertRaises(ValueError):
                parse_config(data)

    def test_malformed_persisted_rows_cannot_smuggle_raw_fields_or_types(self):
        row = self.publish({"id": 9, "creatorId": 42, "visibility": True})
        variants = [{**row, "body": "secret"}, {**row, "observed_at": "2026-11-13"},
                    {**row, "visibility": {"type": "integer", "value": True}},
                    {**row, "record_id": True}, {**row, "status": 403},
                    {**row, "extraction": {**row["extraction"], "visibility": "missing"}}]
        for invalid in variants:
            with self.assertRaises(ValueError):
                read_evidence(invalid, evidence_version=2)

    def test_serializer_requires_original_time_and_account_and_redacts_numeric_echo(self):
        response = {"account": "writer", "status": 200, "error": None,
                    "body": {"data": {"id": 9, "creatorId": 42, "visibility": "PRIVATE"}}}
        internal = interpret_response_v2(response, self.api, 9, observed_at=AT)
        with self.assertRaises(ValueError):
            serialize_evidence_v2(internal, account=self.config.account("reader"), redact=self.boundary.redact)
        del internal["observed_at"]
        with self.assertRaises(ValueError):
            serialize_evidence_v2(internal, account=self.config.account("writer"), redact=self.boundary.redact)
        numeric_boundary = ScanBoundary(self.config, approved=True, environ={"TEST_OWNER": "42", "TEST_READER": "other"})
        internal = interpret_response_v2(response, self.api, 9, observed_at=AT)
        row = serialize_evidence_v2(internal, account=self.config.account("writer"), redact=numeric_boundary.redact)
        self.assertIsNone(row["owner"])
        self.assertEqual(row["extraction"]["owner"], "redacted")


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.scan = json.loads(json.dumps(synthetic_scan()))
        self.request = requirements(self.scan)

    def assess(self, scan=None, **changes):
        return assess_reuse(self.scan if scan is None else scan, **{**self.request, **changes})

    def test_exact_historical_context_is_reusable_but_not_a_verdict(self):
        before = deepcopy(self.scan)
        result = self.assess()
        self.assertTrue(result["compatible"])
        self.assertIsNone(result["verdict"])
        self.assertEqual(result["action"], "reinterpret_historical")
        self.assertEqual(result["observed_at"], [AT, AT])
        self.assertEqual(self.scan, before)

    def test_policy_change_does_not_modify_or_invalidate_source_evidence(self):
        before = deepcopy(self.scan)
        revised = deepcopy(self.scan)
        revised["findings"][0]["access_policy"]["allowed_readers"].append("7")
        revised["findings"][0]["verdict"] = "정상"
        self.assertEqual(evidence_digest(revised), evidence_digest(self.scan))
        self.assertTrue(self.assess(revised)["compatible"])
        self.assertEqual(self.scan, before)

    def test_context_changes_do_not_relabel_historical_facts(self):
        changes = [lambda c: c["accounts"][1]["principal"].update(value="99"),
                   lambda c: c["accounts"][1]["role"].update(value="admin"),
                   lambda c: c["target"].update(revision="v2"), lambda c: c["target"].update(origin="http://127.0.0.1:2"),
                   lambda c: c["apis"][0].update(api_id="GET /notes"),
                   lambda c: c["apis"][0].update(query=[["view", "summary"]])]
        changes += [lambda c, k=k: c["apis"][0]["mapping"].update({k: "/new"}) for k in ("items", "id", "owner", "visibility")]
        for change in changes:
            expected = deepcopy(self.scan["context"])
            change(expected)
            self.assertEqual(self.assess(expected_context=expected)["reasons"], ["context_mismatch"])
        self.assertTrue(self.assess()["compatible"])

    def test_missing_context_versions_values_and_unsupported_fields_hold(self):
        for key in ("context", "execution", "evidence_digest"):
            broken = deepcopy(self.scan)
            del broken[key]
            self.assertFalse(self.assess(broken)["compatible"])
        for key in ("evidence_version", "extractor_version", "runtime_version", "approval", "started_at", "run_id"):
            broken = deepcopy(self.scan)
            del broken["execution"][key]
            self.assertFalse(self.assess(broken)["compatible"])
        for key in ("version", "config_version", "mapping_version"):
            expected = deepcopy(self.scan["context"])
            expected[key] = True
            self.assertFalse(self.assess(expected_context=expected)["compatible"])
        result = self.assess(required_types={**self.request["required_types"], "shared_with": ["array"]})
        self.assertEqual(result["reasons"], ["unsupported_required_field"])

    def test_unverified_identity_unknown_role_or_revision_is_never_inferred(self):
        self.assertEqual(self.assess(require_verified_identity=True)["reasons"], ["identity_not_verified"])
        data = v2_config()
        del data["accounts"][1]["role"]
        scan = synthetic_scan(data=data)
        self.assertEqual(assess_reuse(scan, **requirements(scan))["reasons"], ["role_not_recorded"])
        del data["target_revision"]
        scan = synthetic_scan(data=data)
        self.assertEqual(assess_reuse(scan, **requirements(scan))["reasons"], ["target_revision_not_recorded"])
        forged = deepcopy(self.scan)
        forged["context"]["accounts"][0]["principal"]["verification"] = "verified"
        forged["evidence_digest"] = evidence_digest(forged)
        self.assertFalse(assess_reuse(forged, **requirements(forged))["compatible"])

    def test_denial_is_usable_observation_but_error_or_missing_owner_is_not(self):
        for status in (403, 404, 401, 500):
            scan = synthetic_scan(reader_status=status)
            self.assertEqual(assess_reuse(scan, **requirements(scan))["compatible"], status in (403, 404))
        for owner in (None, False, [], 7):
            scan = synthetic_scan(owner=owner)
            self.assertFalse(assess_reuse(scan, **requirements(scan))["compatible"])

    def test_type_and_missing_visibility_require_new_evidence(self):
        for value in (True, False, 1, 1.0, None, []):
            scan = synthetic_scan(visibility=value)
            self.assertFalse(assess_reuse(scan, **requirements(scan))["compatible"])
        scan = synthetic_scan(visibility=False)
        request = requirements(scan)
        request["required_types"]["visibility"] = ["boolean"]
        self.assertTrue(assess_reuse(scan, **request)["compatible"])
        request["required_types"]["visibility"] = ["integer"]
        self.assertFalse(assess_reuse(scan, **request)["compatible"])

    def test_legacy_or_unknown_producers_are_not_claimed_as_v2(self):
        for version in (1, 99, True, 2.0):
            scan = deepcopy(self.scan)
            scan["execution"]["evidence_version"] = version
            self.assertEqual(self.assess(scan)["reasons"], ["legacy_or_unsupported_evidence_version"])
        for key, value in (("extractor_version", "future"), ("runtime_version", "future"), ("scanner", "worker")):
            scan = deepcopy(self.scan)
            scan["execution"][key] = value
            self.assertFalse(self.assess(scan)["compatible"])

    def test_digest_tampering_time_and_scope_are_checked(self):
        for change in (lambda s: s["findings"][0]["evidence"][0].update(owner=7),
                       lambda s: s["execution"].update(run_id="other")):
            scan = deepcopy(self.scan)
            change(scan)
            self.assertEqual(self.assess(scan)["reasons"], ["evidence_digest_mismatch"])
        scan = deepcopy(self.scan)
        scan["findings"][0]["evidence"][0]["observed_at"] = "2026-11-12T00:00:00Z"
        scan["evidence_digest"] = evidence_digest(scan)
        self.assertEqual(self.assess(scan)["reasons"], ["observation_outside_execution"])
        self.assertFalse(self.assess(object_id="9")["compatible"])
        self.assertFalse(self.assess(owner_account="reader", reader_account="writer")["compatible"])
        scan = deepcopy(self.scan)
        scan["findings"] *= 2
        scan["evidence_digest"] = evidence_digest(scan)
        self.assertEqual(self.assess(scan)["reasons"], ["finding_scope_mismatch"])

    def test_current_state_requires_separate_approval_and_no_network(self):
        with patch("socket.socket", side_effect=AssertionError("no network")):
            result = self.assess(temporal_scope="current")
        self.assertEqual((result["verdict"], result["action"]), ("보류", "new_scan_requires_approval"))

    def test_secret_reflection_in_context_or_scalar_prevents_reuse(self):
        data = v2_config()
        data["accounts"][0]["principal"] = SECRETS["TEST_READER"]
        data["accounts"][1]["role"] = SECRETS["TEST_OWNER"]
        scan = synthetic_scan(data=data, visibility=SECRETS["TEST_OWNER"])
        for forbidden in (*SECRETS.values(), "raw-body-must-not-survive", "TEST_OWNER"):
            self.assertNotIn(forbidden, json.dumps(scan))
        self.assertEqual(assess_reuse(scan, **requirements(scan))["reasons"], ["redacted_context"])


class ProductHTTPV2Tests(unittest.TestCase):
    # Reuse only the local target harness, not its test methods.
    setUpClass = classmethod(legacy_tests.ScanHTTPTests.setUpClass.__func__)
    tearDownClass = classmethod(legacy_tests.ScanHTTPTests.tearDownClass.__func__)

    def setUp(self):
        self.calls.clear()
        self.data = v2_config()
        self.data["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        type(self).reply = lambda path, headers: (200, {"data": {"id": 9, "creatorId": 42, "visibility": False}}, {})

    def test_real_http_report_roundtrip_snapshot_and_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_configured(parse_config(self.data), Path(directory), approved=True, environ=SECRETS)
            saved = json.loads((Path(directory) / "report.json").read_text(encoding="utf-8"))["active_scan"]
        self.assertEqual(saved, result["active_scan"])
        self.assertEqual(len(self.calls), 2)
        request = requirements(saved)
        request["required_types"]["visibility"] = ["boolean"]
        self.assertTrue(assess_reuse(saved, **request)["compatible"])
        before = deepcopy(saved)
        self.data["accounts"][1]["principal"] = "99"
        self.data["apis"][0]["response"]["visibility"] = "/new"
        self.assertEqual(saved, before)
        self.assertEqual(saved["context"]["accounts"][1]["principal"]["value"], "7")

    def test_run_and_consumed_approval_references_are_retained(self):
        result = scan_target(parse_config(self.data), approved=True, environ=SECRETS,
                             run_id="ops-record-id", approval_ref="consumed-plan-id", approval_source="ops", approved_by="operator",
                             approved_at="2000-01-01T00:00:00+00:00")
        self.assertEqual(result["execution"]["run_id"], "ops-record-id")
        self.assertEqual(result["execution"]["approval"]["reference"], "consumed-plan-id")
        self.assertEqual(result["execution"]["approval"]["approved_by"], "operator")
        self.assertEqual(result["execution"]["approval"]["approved_at"], "2000-01-01T00:00:00+00:00")
        self.assertNotEqual(result["execution"]["approval"]["approved_at"], result["execution"]["started_at"])
        self.assertEqual(result["context"]["accounts"][1]["role"]["value"], "member")
        self.assertEqual(result["context"]["accounts"][1]["role"]["verification"], "unverified")


if __name__ == "__main__":
    unittest.main()
