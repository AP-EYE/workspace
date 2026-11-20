"""#176 structured output boundary: no model, database, network or optional packages."""

from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import unittest

from ap_eye.model import analyze_anomaly, separate_fields
from ap_eye.model.contract import (
    ERROR_CODES, STAGE2_CONFIDENCE_UNKNOWN, STAGE2_DECISIONS, STAGE2_ERROR_CODES, STAGE2_MAX_RESPONSE_BYTES,
    STAGE2_RESULT_VERSION, STAGE2_SCHEMA_VERSION, Stage2ContractError,
    make_stage2_result, parse_stage2_analysis, stage2_analysis_schema, stage2_result_schema,
    validate_stage2_analysis,
)
from ap_eye.tests.test_model_connector import ANOMALY, CONFIG, FakeBackend


EVIDENCE_CATALOG = {
    "ev:many_objects": "observation", "ev:burst": "observation",
    **{f"ev:{kind}:{index}": kind
       for kind in ("identity", "object", "authorization", "access") for index in (1, 2)},
}
CONTEXT_REFS = {"ctx:policy:1", "ctx:swagger:1", "ctx:artex:1"}


def analysis(decision="보류"):
    value = {
        "schema_version": STAGE2_SCHEMA_VERSION,
        "decision": decision,
        "confidence": STAGE2_CONFIDENCE_UNKNOWN,
        "reason": "이상 징후는 있지만 권한 위반을 판단할 근거가 부족해 보류한다.",
        "basis": {kind: {"state": "unknown", "refs": []}
                  for kind in ("identity", "object", "authorization", "access")},
        "evidence": [{"ref": "ev:many_objects", "reason": "서로 다른 객체 20개를 조회해 기준 6개를 넘음"}],
        "context": {
            "refs": [], "limitations": ["접근 허용 여부를 확인할 맥락이 없음"],
            "suggested_checks": ["공유·업무상 허용 여부 확인"],
        },
    }
    if decision != "보류":
        value["basis"] = {
            "identity": {"state": "confirmed", "refs": ["ev:identity:1"]},
            "object": {"state": "confirmed", "refs": ["ev:object:1"]},
            "authorization": {"state": "allowed" if decision == "정상" else "denied",
                              "refs": ["ev:authorization:1"]},
            "access": {"state": "returned", "refs": ["ev:access:1"]},
        }
        value["reason"] = "허용된 조회다." if decision == "정상" else "금지된 주체에게 보호 객체 내용이 반환됐다."
        value["evidence"] = [
            {"ref": "ev:identity:1", "reason": "세션과 실제 요청 주체가 확인됐다."},
            {"ref": "ev:object:1", "reason": "요청 대상과 반환 객체가 일치한다."},
            {"ref": "ev:authorization:1", "reason": "독립 업무 명세에서 조회를 " + ("허용한다." if decision == "정상" else "금지한다.")},
            {"ref": "ev:access:1", "reason": "해당 객체 내용이 실제 응답에 포함됐다."},
        ]
        value["context"] = {"refs": [], "limitations": [], "suggested_checks": []}
    return value


def validate(value, **kwargs):
    return validate_stage2_analysis(value, evidence_catalog=EVIDENCE_CATALOG, **kwargs)


class AnalysisContractTests(unittest.TestCase):
    def assertInvalid(self, value, path=None, code="invalid_stage2_analysis", **kwargs):
        with self.assertRaises(Stage2ContractError) as caught:
            validate(value, **kwargs)
        self.assertEqual(caught.exception.code, code)
        if path is not None:
            self.assertEqual(caught.exception.path, path)

    def test_policy_free_analysis_is_valid_and_copied(self):
        original = analysis()
        result = validate(original)
        self.assertEqual(result, original)
        result["evidence"][0]["reason"] = "changed"
        result["context"]["limitations"].append("changed")
        self.assertEqual(original, analysis())

    def test_each_llm_verdict_has_the_same_fields(self):
        for decision in STAGE2_DECISIONS:
            with self.subTest(decision=decision):
                result = validate(analysis(decision))
                self.assertEqual(result["decision"], decision)
                self.assertEqual(set(result), {"schema_version", "decision", "confidence", "reason", "basis", "evidence", "context"})

    def test_hold_can_have_no_evidence_but_must_explain_the_gap(self):
        value = analysis("보류")
        value["evidence"] = []
        self.assertEqual(validate_stage2_analysis(value, evidence_catalog={})["decision"], "보류")
        value["context"]["limitations"] = []
        self.assertInvalid(value, "$.context.limitations")

    def test_empty_evidence_cannot_establish_normal_or_bola(self):
        for decision in ("정상", "BOLA"):
            with self.subTest(decision=decision):
                value = analysis(decision)
                value["evidence"] = []
                self.assertInvalid(value, "$.evidence")

    def test_safe_block_is_normal_and_allowed_but_failed_access_is_held(self):
        value = analysis("정상")
        value["basis"]["authorization"]["state"] = "denied"
        value["basis"]["access"]["state"] = "blocked"
        value["reason"] = "금지된 조회를 차단했고 보호 내용이 반환되지 않았다."
        value["evidence"][2]["reason"] = "독립 업무 명세에서 읽기를 금지한다."
        value["evidence"][3]["reason"] = "유효한 인증 상태에서 존재하는 보호 객체가 차단됐다."
        self.assertEqual(validate(value)["decision"], "정상")
        value["basis"]["authorization"]["state"] = "allowed"
        self.assertInvalid(value, "$.decision")
        value["decision"] = "보류"
        value["context"]["limitations"] = ["허용된 읽기가 실패한 원인을 확인하지 못했다."]
        self.assertEqual(validate(value)["decision"], "보류")

    def test_complete_basis_allows_bola_without_a_policy_file(self):
        # Authorization may come from independent business intent, not a policy file.
        value = analysis("BOLA")
        self.assertEqual(validate(value, context_refs=())["decision"], "BOLA")

    def test_all_basis_state_combinations_obey_the_decision_table(self):
        fields = ("identity", "object", "authorization", "access")
        cases = product(("confirmed", "unknown", "conflicting"),
                        ("confirmed", "unknown", "conflicting"),
                        ("allowed", "denied", "unknown", "conflicting"),
                        ("returned", "blocked", "unknown", "conflicting"))
        for identity, obj, authorization, access in cases:
            states = (identity, obj, authorization, access)
            grounded = identity == obj == "confirmed"
            normal = grounded and (authorization, access) in (("allowed", "returned"), ("denied", "blocked"))
            bola = grounded and (authorization, access) == ("denied", "returned")
            for decision, accepted in (("정상", normal), ("BOLA", bola), ("보류", True)):
                value = analysis()
                value["decision"] = decision
                for field, state in zip(fields, states):
                    refs = [] if state == "unknown" else [f"ev:{field}:1"]
                    if state == "conflicting":
                        refs.append(f"ev:{field}:2")
                    value["basis"][field] = {"state": state, "refs": refs}
                    value["evidence"].extend({"ref": ref, "reason": "상태 조합 검증용 근거"} for ref in refs)
                with self.subTest(states=states, decision=decision):
                    if accepted:
                        self.assertEqual(validate(value)["decision"], decision)
                    else:
                        self.assertInvalid(value, "$.decision")

    def test_high_confidence_cannot_replace_missing_authorization_evidence(self):
        value = analysis("BOLA")
        value["confidence"] = 1.0
        value["basis"]["authorization"] = {"state": "unknown", "refs": []}
        self.assertInvalid(value, "$.decision")

    def test_each_confirmed_finding_needs_its_own_cited_source_category(self):
        for field in ("identity", "object", "authorization", "access"):
            value = analysis("BOLA")
            value["basis"][field]["refs"] = []
            self.assertInvalid(value, f"$.basis.{field}.refs")
            value["basis"][field]["refs"] = ["ev:many_objects"]
            value["evidence"].append({"ref": "ev:many_objects", "reason": "요청량이 많다."})
            self.assertInvalid(value, f"$.basis.{field}.refs")

    def test_basis_references_must_exist_in_input_and_in_explained_evidence(self):
        value = analysis("BOLA")
        value["basis"]["authorization"]["refs"] = ["ev:authorization:missing"]
        self.assertInvalid(value, "$.basis.authorization.refs", "unknown_stage2_reference")
        value["basis"]["authorization"]["refs"] = ["ev:authorization:2"]
        self.assertInvalid(value, "$.basis.authorization.refs")

    def test_conflicting_finding_needs_two_distinct_sources_and_a_hold(self):
        value = analysis("BOLA")
        value["decision"] = "보류"
        value["context"]["limitations"] = ["허용 의도 근거가 서로 충돌한다."]
        value["basis"]["authorization"]["state"] = "conflicting"
        self.assertInvalid(value, "$.basis.authorization.refs")
        value["basis"]["authorization"]["refs"].append("ev:authorization:2")
        value["evidence"].append({"ref": "ev:authorization:2", "reason": "다른 명세에서는 읽기를 허용한다."})
        self.assertEqual(validate(value)["decision"], "보류")

    def test_basis_rejects_missing_extra_fields_invalid_states_and_bad_reference_lists(self):
        for field in ("identity", "object", "authorization", "access"):
            value = analysis()
            del value["basis"][field]
            self.assertInvalid(value, "$.basis")
            for key in ("state", "refs"):
                value = analysis()
                del value["basis"][field][key]
                self.assertInvalid(value, f"$.basis.{field}")
            for bad in (None, True, {}, [], "verified", "정상"):
                value = analysis()
                value["basis"][field]["state"] = bad
                self.assertInvalid(value, f"$.basis.{field}.state")
            for bad in (None, "ev:identity:1", {}, [None], [f"ev:{field}:1"] * 2, [f"ev:{field}:1"] * 17):
                value = analysis()
                value["basis"][field]["refs"] = bad
                self.assertInvalid(value, f"$.basis.{field}.refs")
        value = analysis()
        value["basis"]["extra"] = {"state": "confirmed", "refs": []}
        self.assertInvalid(value, "$.basis")

    def test_confidence_accepts_unknown_and_unit_interval_without_coercion(self):
        for confidence in (0, 1, 0.72, -1, -1.0):
            value = analysis()
            value["confidence"] = confidence
            result = validate(value)
            self.assertEqual(result["confidence"], confidence)
            self.assertIs(type(result["confidence"]), type(confidence))

    def test_confidence_rejects_boolean_nonfinite_out_of_range_and_wrong_types(self):
        for bad in (None, True, False, -0.1, -1.1, -0.999, 1.1, 2, 1.9999, 2.0001, 3,
                    float("nan"), float("inf"), -float("inf"),
                    "0.7", "70%", "2", "null", "unknown", [], {}, 10**1000):
            with self.subTest(value_type=type(bad).__name__):
                value = analysis()
                value["confidence"] = bad
                self.assertInvalid(value, "$.confidence")

    def test_unknown_confidence_preserves_decision_and_does_not_replace_evidence(self):
        for decision in STAGE2_DECISIONS:
            result = validate(analysis(decision))
            self.assertEqual((result["decision"], result["confidence"]), (decision, -1))
        value = analysis("BOLA")
        value["basis"]["authorization"] = {"state": "unknown", "refs": []}
        self.assertInvalid(value, "$.decision")

    def test_all_fields_are_required_even_when_empty_or_null(self):
        for key in analysis():
            value = analysis()
            del value[key]
            self.assertInvalid(value, "$")
        for field in ("ref", "reason"):
            value = analysis()
            del value["evidence"][0][field]
            self.assertInvalid(value, "$.evidence[0]")
        for field in ("refs", "limitations", "suggested_checks"):
            value = analysis()
            del value["context"][field]
            self.assertInvalid(value, "$.context")

    def test_unknown_fields_and_model_supplied_host_metadata_are_rejected(self):
        for key in ("verdict", "judgment", "analysis_id", "status", "model", "created_at", "raw_body"):
            value = analysis()
            value[key] = "untrusted"
            self.assertInvalid(value, "$")
        value = analysis()
        value["evidence"][0]["raw_response"] = "untrusted"
        self.assertInvalid(value, "$.evidence[0]")
        value = analysis()
        value["context"]["policy_verified"] = True
        self.assertInvalid(value, "$.context")

    def test_old_versions_and_traffic_decisions_are_rejected(self):
        for version in ("ap-eye.stage2-analysis/1", "ap-eye.stage2-analysis/2", "ap-eye.stage2-analysis/3"):
            value = analysis()
            value["schema_version"] = version
            self.assertInvalid(value, "$.schema_version")
        for verdict in ("normal", "suspect", "insufficient", "bola", None, True, [], {}):
            value = analysis()
            value["decision"] = verdict
            self.assertInvalid(value, "$.decision")

    def test_objects_and_arrays_are_not_interchangeable(self):
        for bad in (None, True, [], "text", 42):
            self.assertInvalid(bad, "$")
        for field in ("evidence", "context", "basis"):
            for bad in (None, "text", True, 42):
                value = analysis()
                value[field] = bad
                self.assertInvalid(value, "$." + field)
        value = analysis()
        value["evidence"] = ["free-form evidence"]
        self.assertInvalid(value, "$.evidence[0]")
        for field in ("refs", "limitations", "suggested_checks"):
            value = analysis()
            value["context"][field] = "text"
            self.assertInvalid(value, "$.context." + field)

    def test_unknown_reference_cannot_be_fabricated_or_taken_from_another_case(self):
        value = analysis()
        value["evidence"][0]["ref"] = "ev:other-case"
        self.assertInvalid(value, "$.evidence[0].ref", "unknown_stage2_reference")
        value = analysis()
        value["context"]["refs"] = ["ctx:policy:1"]
        self.assertInvalid(value, "$.context.refs[0]", "unknown_stage2_reference")

    def test_supplied_optional_context_refs_are_accepted(self):
        value = analysis()
        value["context"]["refs"] = sorted(CONTEXT_REFS)
        result = validate(value, context_refs=CONTEXT_REFS)
        self.assertEqual(result["context"]["refs"], sorted(CONTEXT_REFS))

    def test_evidence_and_context_catalogs_are_distinct(self):
        value = analysis()
        value["evidence"][0]["ref"] = "ctx:policy:1"
        self.assertInvalid(value, "$.evidence[0].ref", "unknown_stage2_reference", context_refs=CONTEXT_REFS)
        value = analysis()
        value["context"]["refs"] = ["ev:many_objects"]
        self.assertInvalid(value, "$.context.refs[0]", "unknown_stage2_reference")

    def test_duplicate_context_refs_are_rejected(self):
        value = analysis()
        value["context"]["refs"] = ["ctx:policy:1", "ctx:policy:1"]
        self.assertInvalid(value, "$.context.refs", context_refs=CONTEXT_REFS)

    def test_reference_ids_are_bounded_opaque_identifiers(self):
        for bad in ("", " ", "a\n", "http://example.com", "ev/secret", "한글", "a" * 129, None, []):
            value = analysis()
            value["evidence"][0]["ref"] = bad
            self.assertInvalid(value, "$.evidence[0].ref")

    def test_input_catalog_requires_reference_to_source_category_mapping(self):
        for bad in ("ev:many_objects", {"ev:many_objects": "body"}, None, 1, [None],
                    {"ev:many_objects": True}, {"ev:many_objects": {}}, {"bad ref": "identity"}):
            with self.assertRaises(Stage2ContractError):
                validate_stage2_analysis(analysis(), evidence_catalog=bad)

    def test_text_is_nonempty_bounded_utf8(self):
        for bad in (None, False, 7, [], {}, "", " \n\t", "x" * 2001, "\ud800"):
            value = analysis()
            value["reason"] = bad
            self.assertInvalid(value, "$.reason")
            value = analysis()
            value["evidence"][0]["reason"] = bad
            self.assertInvalid(value, "$.evidence[0].reason")
            for field in ("limitations", "suggested_checks"):
                value = analysis()
                value["context"][field] = [bad]
                self.assertInvalid(value, "$.context." + field + "[0]")
        value = analysis()
        value["evidence"][0]["reason"] = "가" * 2000
        self.assertEqual(validate(value), value)

    def test_collection_limits_are_enforced(self):
        value = analysis()
        value["evidence"] *= 17
        self.assertInvalid(value, "$.evidence")
        for field in ("refs", "limitations", "suggested_checks"):
            value = analysis()
            value["context"][field] = ["x"] * 17
            self.assertInvalid(value, "$.context." + field)

    def test_duplicate_evidence_cannot_inflate_the_number_of_sources(self):
        value = analysis()
        value["evidence"] *= 2
        self.assertInvalid(value, "$.evidence[1].ref")

    def test_errors_do_not_echo_untrusted_text(self):
        value = analysis()
        value["sensitive-header-value"] = "Bearer-PRIVATE-FIXTURE"
        with self.assertRaises(Stage2ContractError) as caught:
            validate(value)
        self.assertEqual(str(caught.exception), "invalid_stage2_analysis at $")


class JsonParsingTests(unittest.TestCase):
    def parse(self, text):
        return parse_stage2_analysis(text, evidence_catalog=EVIDENCE_CATALOG)

    def test_unicode_json_roundtrip(self):
        value = analysis()
        self.assertEqual(self.parse(json.dumps(value, ensure_ascii=False)), value)

    def test_exactly_one_json_object_no_markdown_or_trailing_text(self):
        valid = json.dumps(analysis())
        for bad in (None, b"{}", "", "not json", "```json\n" + valid + "\n```", valid + valid,
                    valid + " trailing", valid[:-1]):
            with self.subTest(kind=type(bad).__name__), self.assertRaises(Stage2ContractError) as caught:
                self.parse(bad)
            self.assertEqual(caught.exception.code, "invalid_stage2_json")
        for bad in ("null", "true", "[]", '"text"', "42"):
            with self.assertRaises(Stage2ContractError) as caught:
                self.parse(bad)
            self.assertEqual(caught.exception.code, "invalid_stage2_analysis")

    def test_duplicate_keys_at_any_depth_are_rejected(self):
        valid = json.dumps(analysis())
        for bad in (valid.replace('"decision":', '"decision": "normal", "decision":'),
                    valid.replace('"reason":', '"reason": "different", "reason":'),
                    valid.replace('"refs": []', '"refs": [], "refs": []')):
            with self.assertRaises(Stage2ContractError) as caught:
                self.parse(bad)
            self.assertEqual(caught.exception.code, "invalid_stage2_json")

    def test_non_json_numbers_and_numeric_overflow_are_rejected(self):
        for token in ("NaN", "Infinity", "-Infinity", "1e309", "9" * 5000):
            text = json.dumps(analysis()).replace('"confidence": -1', '"confidence": ' + token)
            with self.assertRaises(Stage2ContractError):
                self.parse(text)

    def test_byte_limit_counts_multibyte_text(self):
        for text in (" " * (STAGE2_MAX_RESPONSE_BYTES + 1), "가" * (STAGE2_MAX_RESPONSE_BYTES // 3 + 1)):
            with self.assertRaises(Stage2ContractError) as caught:
                self.parse(text)
            self.assertEqual(caught.exception.code, "stage2_response_too_large")
        valid = json.dumps(analysis(), ensure_ascii=False)
        padded = valid + " " * (STAGE2_MAX_RESPONSE_BYTES - len(valid.encode("utf-8")))
        self.assertEqual(self.parse(padded), analysis())

    def test_deep_nesting_and_invalid_unicode_are_fixed_errors(self):
        # JSON depth limits differ by Python build. Either parser rejection or
        # rejecting the resulting non-object must stay inside our error contract.
        with self.assertRaises(Stage2ContractError) as caught:
            self.parse("[" * 2000 + "0" + "]" * 2000)
        self.assertIn(caught.exception.code, ("invalid_stage2_json", "invalid_stage2_analysis"))
        with self.assertRaises(Stage2ContractError) as caught:
            self.parse("\ud800")
        self.assertEqual(caught.exception.code, "invalid_stage2_json")
        escaped = json.dumps(analysis()).replace('"confidence": -1', '"confidence": "\\ud800"')
        with self.assertRaises(Stage2ContractError):
            self.parse(escaped)

    def test_json_null_and_string_confidences_are_not_coerced_to_numeric_sentinel(self):
        valid = json.dumps(analysis())
        self.assertEqual(self.parse(valid)["confidence"], -1)
        for token in ("null", '"null"', '"unknown"', '"2"', "true"):
            raw = valid.replace('"confidence": -1', '"confidence": ' + token)
            with self.subTest(token=token), self.assertRaises(Stage2ContractError) as caught:
                self.parse(raw)
            self.assertEqual((caught.exception.code, caught.exception.path),
                             ("invalid_stage2_analysis", "$.confidence"))


class ResultAndCompatibilityTests(unittest.TestCase):
    def test_host_envelope_carries_structured_analysis_and_model_provenance(self):
        value = analysis()
        result = make_stage2_result("ok", analysis_id="eval-42", analysis=value,
                                    model="fake:model", model_version="test-revision", transfer_policy="summary",
                                    evidence_catalog=EVIDENCE_CATALOG)
        self.assertEqual(set(result), {"schema_version", "analysis_id", "status", "analysis", "error_code",
                                       "model", "model_version", "transfer_policy", "created_at", "meaning"})
        self.assertEqual(result["schema_version"], STAGE2_RESULT_VERSION)
        self.assertEqual(result["analysis"], value)
        self.assertEqual((result["analysis_id"], result["model"], result["model_version"]),
                         ("eval-42", "fake:model", "test-revision"))
        self.assertIsNone(result["error_code"])
        self.assertRegex(result["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertIsNot(result["analysis"], value)

    def test_each_failure_and_skip_has_null_analysis(self):
        for status, codes in STAGE2_ERROR_CODES.items():
            for code in codes:
                with self.subTest(status=status, code=code):
                    result = make_stage2_result(status, analysis_id=7, error_code=code)
                    self.assertEqual((result["status"], result["analysis_id"], result["error_code"]), (status, 7, code))
                    self.assertIsNone(result["analysis"])
                    self.assertEqual(result["model"], "unknown")

    def test_envelope_rejects_inconsistent_status_data_and_codes(self):
        cases = [
            ("ok", {}), ("ok", {"analysis": analysis(), "error_code": "backend_error"}),
            ("error", {}), ("error", {"error_code": "model_timeout"}),
            ("unavailable", {"error_code": "invalid_stage2_json"}),
            ("skipped", {"error_code": "skipped_no_alert", "analysis": analysis()}),
            ("error", {"error_code": "backend_error", "analysis": analysis()}),
            ("bogus", {}), (None, {}), ([], {}),
        ]
        for status, kwargs in cases:
            with self.subTest(status=status), self.assertRaises(ValueError):
                make_stage2_result(status, evidence_catalog=EVIDENCE_CATALOG, **kwargs)

    def test_envelope_metadata_is_json_safe(self):
        for kwargs in ({"analysis_id": True}, {"analysis_id": {}}, {"analysis_id": 2**53},
                       {"analysis_id": " "}, {"model": ""}, {"model_version": []},
                       {"transfer_policy": "raw"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                make_stage2_result("error", error_code="backend_error", **kwargs)

    def test_legacy_explanation_shape_and_codes_are_unchanged(self):
        original_codes = deepcopy(ERROR_CODES)
        backend = FakeBackend()
        result = analyze_anomaly(ANOMALY, analysis_id="old-42", backend=backend, config=CONFIG)
        self.assertEqual(set(result), {"analysis_id", "status", "explanation", "suggested_checks", "error_code",
                                       "model", "model_version", "transfer_policy", "created_at", "meaning"})
        self.assertEqual(result["explanation"], "distinct_ids가 기준을 크게 넘어 의심됩니다.")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(backend.calls), 1)
        make_stage2_result("error", error_code="invalid_stage2_json")
        self.assertEqual(ERROR_CODES, original_codes)
        self.assertNotIn("invalid_stage2_json", ERROR_CODES["error"])

    def test_llm_bola_reaches_result_without_overwriting_a_separate_existing_verdict(self):
        value = analysis("BOLA")
        stage2 = make_stage2_result("ok", analysis=value, evidence_catalog=EVIDENCE_CATALOG)
        verdict = {"verdict": "보류", "reason": "허용 의도 근거 부족"}
        record = separate_fields(ANOMALY, stage2, verdict)
        self.assertEqual(record["verdict"], verdict)
        self.assertEqual(record["ai_explanation"]["analysis"]["decision"], "BOLA")
        self.assertEqual(record["ai_explanation"]["analysis"]["reason"], value["reason"])
        self.assertNotIn("verdict", stage2)
        self.assertNotIn("verdict", stage2["analysis"])

    def test_schema_is_json_serializable_and_each_call_is_independent(self):
        schema = stage2_analysis_schema()
        self.assertEqual(json.loads(json.dumps(schema)), schema)
        schema["properties"]["decision"]["enum"].append("unexpected")
        self.assertEqual(stage2_analysis_schema()["properties"]["decision"]["enum"], list(STAGE2_DECISIONS))

    def test_documented_success_example_roundtrips_through_contract(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "analysis.example.json"
        value = parse_stage2_analysis(path.read_text(encoding="utf-8"), evidence_catalog=EVIDENCE_CATALOG)
        self.assertEqual(value["decision"], "보류")
        result = make_stage2_result("ok", analysis_id="eval-176-example", analysis=value,
                                    evidence_catalog=EVIDENCE_CATALOG, transfer_policy="summary")
        self.assertEqual(result["analysis"]["confidence"], -1)

    def test_portable_schema_matches_the_versioned_code_contract(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "analysis.schema.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), stage2_analysis_schema())

    def test_portable_result_schema_matches_code_and_has_independent_copies(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "result.schema.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), stage2_result_schema())
        changed = stage2_result_schema()
        changed["$defs"]["analysis"]["properties"]["decision"]["enum"].append("unexpected")
        self.assertEqual(stage2_result_schema()["$defs"]["analysis"], stage2_analysis_schema())

    def test_published_result_examples_roundtrip_with_their_input_catalogs(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "results.example.json"
        examples = json.loads(path.read_text(encoding="utf-8"))
        covered = set()
        for example in examples:
            expected = example["result"]
            with self.subTest(name=example["name"]):
                result = make_stage2_result(
                    expected["status"], analysis_id=expected["analysis_id"], analysis=expected["analysis"],
                    error_code=expected["error_code"], model=expected["model"],
                    model_version=expected["model_version"], transfer_policy=expected["transfer_policy"],
                    evidence_catalog=example["evidence_catalog"], context_refs=example["context_refs"],
                )
                result["created_at"] = expected["created_at"]  # example time, not an observed run
                self.assertEqual(result, expected)
                decision = result["analysis"]["decision"] if result["analysis"] else None
                covered.add((result["status"], decision))
        self.assertEqual(covered, {("ok", "정상"), ("ok", "보류"), ("ok", "BOLA"),
                                   ("unavailable", None), ("error", None), ("skipped", None)})


if __name__ == "__main__":
    unittest.main()
