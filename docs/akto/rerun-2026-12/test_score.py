import unittest
from score import label, score, validate_bundle


def case(rid, truth):
    return {"request_id": rid, "label": truth}


def result(rid, status):
    return {"request_id": rid, "status": status, "case_match": "verified",
            "evidence_ref": "synthetic-unit-test", "reason": "synthetic-unit-test"}


class ScoringTests(unittest.TestCase):
    def test_skip_and_abstain_reduce_overall_recall_without_giving_negative_credit(self):
        cases = [case(str(i), "positive" if i < 4 else "negative") for i in range(7)]
        statuses = ["detected", "not_detected", "skip", "abstain", "detected", "not_detected", "skip"]
        out = score(cases, [result(str(i), s) for i, s in enumerate(statuses)])
        self.assertEqual(out["metrics"]["fn_including_skip_and_abstain"], 3)
        self.assertEqual(out["metrics"]["recall_all_positives"], .25)
        self.assertAlmostEqual(out["metrics"]["recall_tested_positives"], 1 / 3)
        self.assertEqual(out["observed_tn"], 1)
        self.assertEqual(out["metrics"]["precision"], .5)

    def test_missing_results_are_not_silently_counted_as_false_negatives(self):
        out = score([case("p", "positive")], [])
        self.assertEqual(out["state"], "not_run")
        self.assertIsNone(out["metrics"]["recall_all_positives"])
        self.assertEqual(out["outcomes_by_truth"]["positive"]["missing"], 1)

    def test_error_and_unmatched_prevent_complete_metrics(self):
        for status in ("error", "unmatched"):
            out = score([case("p", "positive")], [result("p", status)])
            self.assertEqual(out["state"], "incomplete")
            self.assertIsNone(out["metrics"]["recall_all_positives"])

    def test_unknown_and_context_do_not_become_normal_labels(self):
        cases = [case("p", "positive"), case("u", "unknown"), case("c", "context")]
        out = score(cases, [result(rid, "detected") for rid in ("p", "u", "c")])
        self.assertEqual(out["observed_fp"], 0)
        self.assertEqual(out["scoring_requests"], 1)
        self.assertEqual(out["metrics"]["precision"], 1)

    def test_duplicate_and_foreign_ids_fail(self):
        for rows in ([result("p", "skip"), result("p", "skip")], [result("other", "skip")]):
            with self.assertRaises(ValueError):
                score([case("p", "positive")], rows)

    def test_unverified_findings_do_not_become_request_verdicts(self):
        row = result("p", "detected")
        row["case_match"] = "endpoint_only"
        with self.assertRaises(ValueError):
            score([case("p", "positive")], [row])

    def test_skip_requires_reason_and_evidence(self):
        for key in ("reason", "evidence_ref"):
            for missing in ("", None):
                row = result("p", "skip")
                row[key] = missing
                with self.assertRaises(ValueError):
                    score([case("p", "positive")], [row])

    def test_no_alerts_or_no_positive_does_not_divide_by_zero(self):
        out = score([case("n", "negative")], [result("n", "not_detected")])
        self.assertIsNone(out["metrics"]["precision"])
        self.assertIsNone(out["metrics"]["recall_all_positives"])

    def test_truth_mapping_distinguishes_public_read_authentication_and_exposure(self):
        self.assertEqual(label("allowed_cross_user_public_profile", "GET"), "negative")
        self.assertEqual(label("confirmed_exposure", "GET"), "positive")
        self.assertEqual(label("blocked", "GET"), "negative")
        self.assertEqual(label("inconclusive", "GET"), "unknown")
        self.assertEqual(label("authentication_denied_as_expected", "GET"), "context")
        with self.assertRaises(ValueError):
            label("new_unreviewed_label", "GET")

    def test_provenance_rejects_wrong_dataset_and_endpoint_units(self):
        bundle = {"schema": "ap-eye.issue335.saved-results/1", "arm": "akto_before",
                  "dataset_manifest_sha256": "a" * 64, "evaluation_unit": "request",
                  "config_sha256": "b" * 64, "detector_version": "synthetic",
                  "run_id": "synthetic", "evidence_index": "synthetic", "records": []}
        validate_bundle(bundle, "a" * 64)
        with self.assertRaises(ValueError):
            validate_bundle(bundle, "c" * 64)
        with self.assertRaises(ValueError):
            validate_bundle({**bundle, "evaluation_unit": "endpoint"}, "a" * 64)


if __name__ == "__main__":
    unittest.main()
