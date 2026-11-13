"""Selected authorization facts, response presence and per-subject reuse contracts."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.evidence import evidence_digest, read_evidence
from ap_eye.evidence_reuse import assess_reuse
from ap_eye.guard import ScanBoundary
from ap_eye.scan import scan_target, run_configured
from ap_eye.targets import parse_config
from ap_eye.tests.test_evidence_v2 import AT, v2_config
from ap_eye.tests.test_configured_scan import SECRETS
from ap_eye.tests import test_configured_scan as legacy_tests


def v3_config():
    data = v2_config()
    api = data["apis"][0]
    api.update(object_type="note", representation="detail")
    api["response"].update(facts={
        "tenant_id": {"pointer": "/tenantId", "kind": "identifier"},
        "shared_with": {"pointer": "/sharedWith", "kind": "identifier_list"},
        "allowed_roles": {"pointer": "/allowedRoles", "kind": "identifier_list"},
        "state": {"pointer": "/state", "kind": "scalar"},
    }, fields={"title": "/title", "content": "/content"})
    for account in data["accounts"]:
        account.update(tenant_id="tenant-a", groups=["team-a"], assertion_ref="operator-notes:17")
    return data


def responses():
    owner = {"id": 9, "creatorId": 42, "visibility": "PRIVATE", "tenantId": "tenant-a",
             "sharedWith": [7, "8"], "allowedRoles": ["member"], "state": "active",
             "title": "private-title-do-not-store", "content": {"text": "private-content-do-not-store"}}
    reader = {k: v for k, v in owner.items() if k not in {"visibility", "sharedWith", "allowedRoles"}}
    return {"writer": owner, "reader": reader}


def extended_scan(*, data=None, bodies=None, reader_status=200, environ=None, query_keys=None):
    bodies = deepcopy(responses() if bodies is None else bodies)
    def read(_boundary, api, obj, account):
        return {"account": account, "status": reader_status if account == "reader" else 200,
                "error": None, "body": {"data": deepcopy(bodies[account])}}
    class Clock:
        @staticmethod
        def now(_tz):
            return datetime.fromisoformat(AT)
    with patch.object(ScanBoundary, "read", read), patch("ap_eye.scan.datetime", Clock), patch("socket.socket", side_effect=AssertionError("offline")):
        return scan_target(parse_config(data or v3_config()), approved=True, environ=environ or SECRETS,
                           run_id="extended-fixture-run", approval_ref="extended-fixture-approval", query_keys=query_keys)


def requirements_v3(scan):
    core = {"record_id": ["integer"], "owner": ["integer"]}
    return {"expected_context": deepcopy(scan["context"]), "api_key": "notes", "object_id": 9,
            "owner_account": "writer", "reader_account": "reader", "require_verified_identity": False,
            "required_by_subject": {
                "owner": {**core, "visibility": ["string"], "facts.shared_with": ["array"], "facts.tenant_id": ["string"]},
                "reader": {**core, "facts.tenant_id": ["string"], "fields.content": ["object"]}},
            "required_account_attributes": {"owner": {"tenant_id": ["string"]},
                                            "reader": {"tenant_id": ["string"], "groups": ["array"]}}}


def entries(scan, account="writer", collection="facts"):
    return {f["name"]: f for f in next(row for row in scan["findings"][0]["evidence"] if row["account"] == account)[collection]}


class ExtendedEvidenceTests(unittest.TestCase):
    def test_selected_values_types_and_provenance_survive_json(self):
        scan = json.loads(json.dumps(extended_scan()))
        self.assertEqual(scan["execution"]["evidence_version"], 3)
        self.assertEqual(scan["context"]["version"], 4)
        facts = entries(scan)
        self.assertEqual(facts["shared_with"], {"name": "shared_with", "state": "value", "type": "array", "value": [7, "8"]})
        self.assertIs(type(facts["shared_with"]["value"][0]), int)
        self.assertIs(type(facts["shared_with"]["value"][1]), str)
        self.assertEqual(scan["context"]["accounts"][1]["groups"],
                         {"value": ["team-a"], "source": "operator_config", "verification": "unverified"})
        self.assertEqual(scan["context"]["accounts"][1]["assertion_ref"], "operator-notes:17")
        self.assertEqual(scan["context"]["apis"][0]["scope"],
                         {"object_type": "note", "representation": "detail", "source": "operator_config"})
        self.assertTrue(assess_reuse(scan, **requirements_v3(scan))["compatible"])
        changed = responses()
        changed["writer"]["sharedWith"] = ["other-reader"]
        other = extended_scan(bodies=changed)
        self.assertNotEqual(entries(scan)["shared_with"], entries(other)["shared_with"])
        self.assertNotEqual(scan["evidence_digest"], other["evidence_digest"])

    def test_owner_visibility_is_not_required_from_reader_unless_requested(self):
        scan = extended_scan()
        request = requirements_v3(scan)
        self.assertTrue(assess_reuse(scan, **request)["compatible"])
        request["required_by_subject"]["reader"]["visibility"] = ["string"]
        self.assertEqual(assess_reuse(scan, **request)["reasons"], ["required_value_unavailable"])
        bodies = responses()
        del bodies["writer"]["visibility"]
        scan = extended_scan(bodies=bodies)
        self.assertFalse(assess_reuse(scan, **requirements_v3(scan))["compatible"])

    def test_empty_missing_null_wrong_type_and_limits_are_distinct(self):
        for value, state in (([], "value"), (None, "null"), ({"id": 7}, "invalid_type"),
                             ([True], "invalid_type"), ([[7]], "invalid_type"), ([7] * 129, "limit_exceeded")):
            bodies = responses()
            bodies["writer"]["sharedWith"] = value
            scan = extended_scan(bodies=bodies)
            self.assertEqual(entries(scan)["shared_with"]["state"], state)
            self.assertEqual(assess_reuse(scan, **requirements_v3(scan))["compatible"], value == [])
        bodies = responses()
        del bodies["writer"]["sharedWith"]
        self.assertEqual(entries(extended_scan(bodies=bodies))["shared_with"]["state"], "missing")

    def test_scalar_types_and_list_item_types_are_not_coerced(self):
        for value, expected_type in ((False, "boolean"), (1, "integer"), (1.0, "number"), ("1", "string"), (None, "null")):
            bodies = responses()
            bodies["writer"]["state"] = value
            scan = extended_scan(bodies=bodies)
            self.assertEqual(entries(scan)["state"]["type"], expected_type)
            request = requirements_v3(scan)
            request["required_by_subject"]["owner"]["facts.state"] = [expected_type]
            self.assertTrue(assess_reuse(scan, **request)["compatible"])
        for value in ({"secret": "not-a-scalar"}, [1], float("nan"), float("inf"), "x" * 257):
            bodies = responses()
            bodies["writer"]["state"] = value
            fact = entries(extended_scan(bodies=bodies))["state"]
            self.assertIn(fact["state"], ("invalid_type", "limit_exceeded"))
            self.assertIsNone(fact["value"])

    def test_presence_retains_no_content_and_distinguishes_missing_null(self):
        scan = extended_scan()
        fields = entries(scan, collection="fields")
        self.assertEqual(fields["content"], {"name": "content", "state": "value", "type": "object"})
        self.assertNotIn("value", fields["content"])
        for secret in ("private-title-do-not-store", "private-content-do-not-store"):
            self.assertNotIn(secret, json.dumps(scan))
        bodies = responses()
        bodies["reader"]["content"] = None
        self.assertEqual(entries(extended_scan(bodies=bodies), "reader", "fields")["content"]["state"], "null")
        del bodies["reader"]["content"]
        self.assertEqual(entries(extended_scan(bodies=bodies), "reader", "fields")["content"]["state"], "missing")

    def test_field_selectors_handle_escaping_and_incomplete_paths(self):
        data = v3_config()
        data["apis"][0]["response"]["facts"]["tenant_id"]["pointer"] = "/access/a~1b/0/~0tenant"
        bodies = responses()
        for body in bodies.values():
            body["access"] = {"a/b": [{"~tenant": "tenant-a"}]}
        scan = extended_scan(data=data, bodies=bodies)
        self.assertTrue(assess_reuse(scan, **requirements_v3(scan))["compatible"])
        bodies["writer"]["access"] = False
        self.assertEqual(entries(extended_scan(data=data, bodies=bodies))["tenant_id"]["state"], "invalid_type")

    def test_mappings_are_explicit_and_bounded(self):
        changes = [lambda d: d["apis"][0]["response"]["facts"]["state"].update(pointer=""),
                   lambda d: d["apis"][0]["response"]["facts"]["state"].update(kind="object"),
                   lambda d: d["apis"][0]["response"].update(facts={str(i): {"pointer": "/x", "kind": "scalar"} for i in range(17)}),
                   lambda d: d["apis"][0]["response"].update(fields={str(i): "/x" for i in range(33)}),
                   lambda d: d["accounts"][0].update(groups=[True]),
                   lambda d: d["accounts"][0].update(groups=["x"] * 129),
                   lambda d: d["accounts"][0].update(assertion_ref={"verified": True}),
                   lambda d: d["accounts"][0].update(tenant_id=True)]
        for change in changes:
            data = v3_config()
            change(data)
            with self.assertRaises(ValueError):
                parse_config(data)

    def test_secrets_in_lists_and_numeric_attributes_are_withheld(self):
        bodies = responses()
        bodies["writer"]["sharedWith"] = [7, SECRETS["TEST_READER"]]
        scan = extended_scan(bodies=bodies)
        self.assertEqual(entries(scan)["shared_with"]["state"], "redacted")
        self.assertIsNone(entries(scan)["shared_with"]["value"])
        self.assertFalse(assess_reuse(scan, **requirements_v3(scan))["compatible"])
        data = v3_config()
        data["accounts"][1].update(tenant_id=7, groups=[7])
        scan = extended_scan(data=data, environ={"TEST_OWNER": "7", "TEST_READER": "other-credential"})
        self.assertTrue(scan["context"]["redacted"])
        self.assertEqual(scan["context"]["accounts"][1]["tenant_id"]["value"], "[REDACTED]")
        self.assertFalse(assess_reuse(scan, **requirements_v3(scan))["compatible"])
        for secret in SECRETS.values():
            self.assertNotIn(secret, json.dumps(scan))

    def test_deserialization_rejects_fabricated_or_extra_payload(self):
        row = extended_scan()["findings"][0]["evidence"][0]
        changes = [lambda r: r["facts"][0].update(body="private"),
                   lambda r: r["facts"][0].update(type="boolean"),
                   lambda r: r["facts"][1].update(value=[True]),
                   lambda r: r["facts"][1].update(state="missing"),
                   lambda r: r["fields"][0].update(value="private"),
                   lambda r: r["fields"][0].update(state="null"),
                   lambda r: r["facts"].append(deepcopy(r["facts"][0])), lambda r: r.update(status=403)]
        for change in changes:
            broken = deepcopy(row)
            change(broken)
            with self.assertRaises(ValueError):
                read_evidence(broken, evidence_version=3)
        restored = read_evidence(row, evidence_version=3)
        restored["facts"][1]["value"].append("new")
        self.assertNotIn("new", row["facts"][1]["value"])


class SubjectReuseTests(unittest.TestCase):
    def test_query_values_are_not_persisted_and_reuse_does_not_guess(self):
        data = v3_config()
        data["apis"][0]["query"] = {"api_key": "query-secret-5928"}
        bodies = responses()
        bodies["writer"]["state"] = "query-secret-5928"
        scan = extended_scan(data=data, bodies=bodies)
        self.assertNotIn("query-secret-5928", json.dumps(scan))
        self.assertEqual(scan["context"]["apis"][0]["query"], [["api_key", None]])
        self.assertEqual(entries(scan)["state"]["state"], "redacted")
        self.assertEqual(assess_reuse(scan, **requirements_v3(scan))["reasons"], ["query_comparison_key_unavailable"])

    def test_approval_acceptance_time_is_distinct_and_checked(self):
        with patch.object(ScanBoundary, "read") as read:
            with self.assertRaises(ValueError):
                scan_target(parse_config(v3_config()), approved=True, environ=SECRETS,
                            approval_source="ops", approved_by="operator")
            with self.assertRaises(ValueError):
                scan_target(parse_config(v3_config()), approved=True, environ=SECRETS, approved_at="2999-01-01T00:00:00+00:00")
            read.assert_not_called()
        scan = extended_scan()
        self.assertEqual(scan["execution"]["approval"]["approved_at"], AT)

    def test_only_policy_relevant_account_role_is_required(self):
        data = v3_config()
        del data["accounts"][0]["role"]
        scan = extended_scan(data=data)
        request = requirements_v3(scan)
        request["require_roles"] = False
        request["required_account_attributes"]["reader"]["role"] = ["string"]
        self.assertTrue(assess_reuse(scan, **request)["compatible"])
        del data["accounts"][1]["role"]
        scan = extended_scan(data=data)
        request["expected_context"] = deepcopy(scan["context"])
        self.assertEqual(assess_reuse(scan, **request)["reasons"], ["account_attribute_not_recorded"])

    def test_current_configuration_cannot_relabel_historical_extensions(self):
        scan = extended_scan()
        changes = [lambda c: c["apis"][0]["facts"][0].update(pointer="/organization"),
                   lambda c: c["apis"][0]["facts"][0].update(kind="scalar"),
                   lambda c: c["apis"][0]["fields"][0].update(pointer="/summary"),
                   lambda c: c["apis"][0]["scope"].update(representation="summary"),
                   lambda c: c["apis"][0]["scope"].update(object_type="other"),
                   lambda c: c["accounts"][1]["tenant_id"].update(value="tenant-b"),
                   lambda c: c["accounts"][1]["groups"].update(value=["admin"]),
                   lambda c: c["accounts"][1].update(assertion_ref="changed")]
        for change in changes:
            request = requirements_v3(scan)
            change(request["expected_context"])
            self.assertEqual(assess_reuse(scan, **request)["reasons"], ["context_mismatch"])

    def test_denial_needs_no_invented_reader_object_attributes(self):
        for status in (403, 404, 401, 500):
            scan = extended_scan(reader_status=status)
            self.assertTrue(all(f["state"] == "not_observed" for f in entries(scan, "reader").values()))
            self.assertEqual(assess_reuse(scan, **requirements_v3(scan))["compatible"], status in (403, 404))

    def test_absent_account_facts_or_ref_do_not_become_verified(self):
        data = v3_config()
        del data["accounts"][1]["groups"]
        scan = extended_scan(data=data)
        self.assertEqual(assess_reuse(scan, **requirements_v3(scan))["reasons"], ["account_attribute_not_recorded"])
        scan = extended_scan()
        request = requirements_v3(scan)
        request["require_verified_identity"] = True
        self.assertEqual(assess_reuse(scan, **request)["reasons"], ["identity_not_verified"])
        request["require_verified_identity"] = False
        request["required_account_attributes"]["reader"]["tenant_id"] = ["integer"]
        self.assertEqual(assess_reuse(scan, **request)["reasons"], ["account_attribute_type_mismatch"])

    def test_missing_mapping_and_extra_or_removed_row_fields_fail_closed(self):
        data = v3_config()
        del data["apis"][0]["response"]["facts"]["shared_with"]
        scan = extended_scan(data=data)
        self.assertEqual(assess_reuse(scan, **requirements_v3(scan))["reasons"], ["extended_field_not_configured"])
        scan = extended_scan()
        request = requirements_v3(scan)
        scan["findings"][0]["evidence"][0]["facts"].pop()
        scan["evidence_digest"] = evidence_digest(scan)
        self.assertEqual(assess_reuse(scan, **request)["reasons"], ["extended_mapping_mismatch"])

    def test_old_v2_fixture_still_works_without_inventing_new_fields(self):
        path = Path(__file__).resolve().parents[3] / "docs/research/2026-11-13-policy-contract/runs/product-v2/fixture-v2.json"
        fixture = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(assess_reuse(fixture["scan"], **fixture["requirements"]), fixture["expected"])
        request = deepcopy(fixture["requirements"])
        core = request.pop("required_types")
        request["required_by_subject"] = {"owner": {**core, "facts.shared_with": ["array"]}, "reader": core}
        self.assertEqual(assess_reuse(fixture["scan"], **request)["reasons"], ["extended_field_not_collected"])

    def test_invalid_subject_contracts_are_not_silently_weakened(self):
        scan = extended_scan()
        changes = [lambda r: r["required_by_subject"].pop("reader"),
                   lambda r: r["required_by_subject"]["owner"].pop("record_id"),
                   lambda r: r.update(required_types={"owner": ["integer"]}),
                   lambda r: r["required_by_subject"]["owner"].update({"facts.shared_with": []}),
                   lambda r: r["required_account_attributes"]["reader"].update(password=["string"])]
        for change in changes:
            request = requirements_v3(scan)
            change(request)
            self.assertFalse(assess_reuse(scan, **request)["compatible"])


class ExtendedHTTPTests(unittest.TestCase):
    setUpClass = classmethod(legacy_tests.ScanHTTPTests.setUpClass.__func__)
    tearDownClass = classmethod(legacy_tests.ScanHTTPTests.tearDownClass.__func__)

    def test_real_http_collection_and_persisted_subject_specific_reuse(self):
        self.calls.clear()
        data = v3_config()
        data["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        bodies = responses()
        type(self).reply = lambda path, headers: (200, {"data": bodies["reader" if headers["Authorization"].endswith("456") else "writer"]}, {})
        with tempfile.TemporaryDirectory() as directory:
            result = run_configured(parse_config(data), Path(directory), approved=True, environ=SECRETS)
            saved = json.loads((Path(directory) / "report.json").read_text(encoding="utf-8"))["active_scan"]
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(saved, result["active_scan"])
        self.assertTrue(assess_reuse(saved, **requirements_v3(saved))["compatible"])
        self.assertNotIn("private-content-do-not-store", json.dumps(saved))


if __name__ == "__main__":
    unittest.main()
