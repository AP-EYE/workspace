"""#176 structured output boundary: no model, database, network or optional packages."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from ap_eye.model import analyze_anomaly, separate_fields
from ap_eye.model.contract import (
    ERROR_CODES, STAGE2_DECISIONS, STAGE2_ERROR_CODES, STAGE2_MAX_RESPONSE_BYTES,
    STAGE2_RESULT_VERSION, STAGE2_SCHEMA_VERSION, Stage2ContractError,
    make_stage2_result, parse_stage2_analysis, stage2_analysis_schema, stage2_result_schema,
    validate_stage2_analysis,
)
from ap_eye.tests.test_model_connector import ANOMALY, CONFIG, FakeBackend


EVIDENCE_REFS = {"ev:many_objects", "ev:burst"}
CONTEXT_REFS = {"ctx:policy:1", "ctx:swagger:1", "ctx:artex:1"}


def analysis(decision="suspect"):
    return {
        "schema_version": STAGE2_SCHEMA_VERSION,
        "decision": decision,
        "confidence": None,
        "evidence": [{"ref": "ev:many_objects", "reason": "서로 다른 객체 20개를 조회해 기준 6개를 넘음"}],
        "context": {
            "refs": [], "limitations": ["접근 허용 여부를 확인할 맥락이 없음"],
            "suggested_checks": ["공유·업무상 허용 여부 확인"],
        },
    }


def validate(value, **kwargs):
    return validate_stage2_analysis(value, evidence_refs=EVIDENCE_REFS, **kwargs)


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

    def test_each_traffic_decision_has_the_same_fields(self):
        for decision in STAGE2_DECISIONS:
            with self.subTest(decision=decision):
                result = validate(analysis(decision))
                self.assertEqual(result["decision"], decision)
                self.assertEqual(set(result), {"schema_version", "decision", "confidence", "evidence", "context"})

    def test_insufficient_can_have_no_evidence_but_must_explain_the_gap(self):
        value = analysis("insufficient")
        value["evidence"] = []
        self.assertEqual(validate_stage2_analysis(value, evidence_refs=())["decision"], "insufficient")
        value["context"]["limitations"] = []
        self.assertInvalid(value, "$.context.limitations")

    def test_empty_evidence_cannot_establish_normal_or_suspect(self):
        for decision in ("normal", "suspect"):
            with self.subTest(decision=decision):
                value = analysis(decision)
                value["evidence"] = []
                self.assertInvalid(value, "$.evidence")

    def test_confidence_accepts_unknown_and_unit_interval_without_coercion(self):
        for confidence in (None, 0, 1, 0.72):
            value = analysis()
            value["confidence"] = confidence
            result = validate(value)
            self.assertEqual(result["confidence"], confidence)
            self.assertIs(type(result["confidence"]), type(confidence))

    def test_confidence_rejects_boolean_nonfinite_out_of_range_and_wrong_types(self):
        for bad in (True, False, -0.1, 1.1, float("nan"), float("inf"), -float("inf"),
                    "0.7", "70%", [], {}, 10**1000):
            with self.subTest(value_type=type(bad).__name__):
                value = analysis()
                value["confidence"] = bad
                self.assertInvalid(value, "$.confidence")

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

    def test_wrong_version_and_authorization_verdicts_are_rejected(self):
        value = analysis()
        value["schema_version"] = "ap-eye.stage2-analysis/2"
        self.assertInvalid(value, "$.schema_version")
        for verdict in ("BOLA", "정상", "보류", None, True, [], {}):
            value = analysis()
            value["decision"] = verdict
            self.assertInvalid(value, "$.decision")

    def test_objects_and_arrays_are_not_interchangeable(self):
        for bad in (None, True, [], "text", 42):
            self.assertInvalid(bad, "$")
        for field in ("evidence", "context"):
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

    def test_catalog_must_be_explicit_not_a_string_or_model_object(self):
        for bad in ("ev:many_objects", {"ev:many_objects": "body"}, None, 1, [None]):
            with self.assertRaises(Stage2ContractError):
                validate_stage2_analysis(analysis(), evidence_refs=bad)

    def test_text_is_nonempty_bounded_utf8(self):
        for bad in (None, False, 7, [], {}, "", " \n\t", "x" * 2001, "\ud800"):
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

    def test_errors_do_not_echo_untrusted_text(self):
        value = analysis()
        value["sensitive-header-value"] = "Bearer-PRIVATE-FIXTURE"
        with self.assertRaises(Stage2ContractError) as caught:
            validate(value)
        self.assertEqual(str(caught.exception), "invalid_stage2_analysis at $")


class JsonParsingTests(unittest.TestCase):
    def parse(self, text):
        return parse_stage2_analysis(text, evidence_refs=EVIDENCE_REFS)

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
            text = json.dumps(analysis()).replace('"confidence": null', '"confidence": ' + token)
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
        escaped = json.dumps(analysis()).replace('"confidence": null', '"confidence": "\\ud800"')
        with self.assertRaises(Stage2ContractError):
            self.parse(escaped)


class ResultAndCompatibilityTests(unittest.TestCase):
    def test_host_envelope_carries_structured_analysis_and_model_provenance(self):
        value = analysis()
        result = make_stage2_result("ok", analysis_id="eval-42", analysis=value,
                                    model="fake:model", model_version="test-revision", transfer_policy="summary",
                                    evidence_refs=EVIDENCE_REFS)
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
                make_stage2_result(status, evidence_refs=EVIDENCE_REFS, **kwargs)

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

    def test_structured_opinion_cannot_overwrite_independent_verdict(self):
        value = analysis()
        value["evidence"][0]["reason"] = "모델이 BOLA라고 주장해도 판정으로 승격하지 않음"
        stage2 = make_stage2_result("ok", analysis=value, evidence_refs=EVIDENCE_REFS)
        verdict = {"verdict": "보류", "reason": "허용 의도 근거 부족"}
        record = separate_fields(ANOMALY, stage2, verdict)
        self.assertEqual(record["verdict"], verdict)
        self.assertNotIn("verdict", stage2)
        self.assertNotIn("verdict", stage2["analysis"])

    def test_schema_is_json_serializable_and_each_call_is_independent(self):
        schema = stage2_analysis_schema()
        self.assertEqual(json.loads(json.dumps(schema)), schema)
        schema["properties"]["decision"]["enum"].append("BOLA")
        self.assertEqual(stage2_analysis_schema()["properties"]["decision"]["enum"], list(STAGE2_DECISIONS))

    def test_documented_success_example_roundtrips_through_contract(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "analysis.example.json"
        value = parse_stage2_analysis(path.read_text(encoding="utf-8"), evidence_refs=EVIDENCE_REFS)
        self.assertEqual(value["decision"], "suspect")
        result = make_stage2_result("ok", analysis_id="eval-176-example", analysis=value,
                                    evidence_refs=EVIDENCE_REFS, transfer_policy="summary")
        self.assertIsNone(result["analysis"]["confidence"])

    def test_portable_schema_matches_the_versioned_code_contract(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "analysis.schema.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), stage2_analysis_schema())

    def test_portable_result_schema_matches_code_and_has_independent_copies(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "docs" / "integration" / "176-stage2-json" / "result.schema.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), stage2_result_schema())
        changed = stage2_result_schema()
        changed["$defs"]["analysis"]["properties"]["decision"]["enum"].append("BOLA")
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
                    evidence_refs=example["evidence_refs"], context_refs=example["context_refs"],
                )
                result["created_at"] = expected["created_at"]  # example time, not an observed run
                self.assertEqual(result, expected)
                decision = result["analysis"]["decision"] if result["analysis"] else None
                covered.add((result["status"], decision))
        self.assertEqual(covered, {("ok", "normal"), ("ok", "suspect"), ("ok", "insufficient"),
                                   ("unavailable", None), ("error", None), ("skipped", None)})


if __name__ == "__main__":
    unittest.main()
