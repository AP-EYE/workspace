"""Check that ablation prompts preserve facts and never contain authored targets."""
import copy
import json
import unittest
from pathlib import Path

from ap_eye.research.semif_inputs import MODES, QUESTIONS, comparison_row, load_cases, prepare, summarize

CASES = Path(__file__).parent / "data" / "semif_input_cases.json"


class SemifInputTests(unittest.TestCase):
    def setUp(self):
        self.cases = load_cases(CASES)

    def test_every_case_has_all_six_variants_without_mutation_or_target_leakage(self):
        for case in self.cases:
            original = copy.deepcopy(case)
            variant = {**case, "expected": "DO_NOT_INCLUDE_TARGET"}
            for mode in MODES:
                for question in QUESTIONS:
                    row = comparison_row(variant, mode, question)
                    self.assertNotIn("DO_NOT_INCLUDE_TARGET", json.dumps(row))
                    self.assertEqual(row["options"][0]["id"], "normal")
            self.assertEqual(case, original)

    def test_ratios_and_prose_are_computed_from_observed_and_max(self):
        case = self.cases[1]
        raw = comparison_row(case, "raw", "screening")["state"]
        ratios = comparison_row(case, "ratios", "screening")["state"]
        self.assertEqual(ratios["observed"], raw["observed"])
        self.assertEqual(ratios["usual"], raw["usual"])
        self.assertEqual(ratios["observed_divided_by_historical_max"]["objects_per_response"], 60)
        text = comparison_row(case, "narrative", "screening")["state"]
        self.assertIn("Feature objects_per_response: observed 60;", text)
        self.assertIn("historical maximum: 60.0", text)

    def test_zero_baseline_is_unknown_ratio_not_infinity_or_zero(self):
        case = {**self.cases[0], "features": ["errors"], "baseline_windows": [[0]], "observed_window": [4]}
        _, ratios = prepare(case)
        self.assertIsNone(ratios["errors"])
        self.assertIn("undefined", comparison_row(case, "narrative", "screening")["state"])

    def test_question_ablation_keeps_the_identical_state(self):
        for case in self.cases:
            for mode in MODES:
                legacy = comparison_row(case, mode, "legacy-bola")
                screening = comparison_row(case, mode, "screening")
                self.assertEqual(legacy["state"], screening["state"])
                self.assertNotEqual(legacy["question"], screening["question"])

    def test_missing_nonfinite_bool_and_duplicate_features_fail_before_model(self):
        for value in (None, True, float("nan"), float("inf")):
            case = {**self.cases[0], "observed_window": [value, 550, 1]}
            with self.assertRaises(ValueError):
                prepare(case)
        with self.assertRaises(ValueError):
            prepare({**self.cases[0], "baseline_windows": []})
        with self.assertRaises(ValueError):
            prepare({**self.cases[0], "features": ["x", "x", "x"]})

    def test_context_is_identical_in_structured_forms_and_preserved_in_prose(self):
        for mode in MODES:
            row = comparison_row(self.cases[6], mode, "screening")
            for value in self.cases[6]["context"].values():
                self.assertIn(value, json.dumps(row["state"]))

    def test_summary_keeps_execution_errors_separate_from_disagreements(self):
        base = {"case_id": "a", "mode": "raw", "question": "screening", "expected": "suspect"}
        records = [{**base, "status": "error"}, {**base, "status": "ok", "decision": "normal",
                   "forwarded_at_placeholder_threshold": False, "result": {"total_seconds": 1.0}}]
        group = summarize(records)["groups"]["raw:screening"]
        self.assertEqual(group["errors"], 1)
        self.assertEqual(group["authored_target_disagreements"], ["a"])
        self.assertEqual(group["not_forwarded_despite_review_target"], ["a"])


if __name__ == "__main__":
    unittest.main()
