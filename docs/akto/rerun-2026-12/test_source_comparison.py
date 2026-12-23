import json
import unittest

from source_comparison import HERE, feature_counts, report, summarize


class SourceComparisonTest(unittest.TestCase):
    def test_missing_feature_is_not_evidence_of_ownership(self):
        result = feature_counts([{"owner_is_other": -1, "source_label": "positive"}])
        self.assertEqual((result["unknown_positive"], result["fn"]), (1, 1))
        self.assertIsNone(result["precision"])
        self.assertIsNone(result["fpr"])

    def test_unexpected_values_fail_closed(self):
        for value in (True, None, 2, "1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                feature_counts([{"owner_is_other": value, "source_label": "positive"}])

    def test_setup_and_alert_do_not_become_original_verdicts(self):
        row = dict(source_label="negative", truth_status="allowed_public_read",
                   owner_is_other=0, baseline_source_state="alert")
        result = summarize([dict(row, scope=s) for s in ("setup", "pilot", "outside_batches")])
        self.assertEqual(result["pilot_source_states_by_feature"], {"alert": {"0": 1}})
        self.assertEqual(result["feature_baseline"]["tn"], 3)
        self.assertEqual(result["feature_baseline"]["fp"], 0)

    def test_published_snapshot(self):
        result = report()
        self.assertEqual(result, json.loads((HERE / "artifacts/source-comparison.json").read_bytes()))
        self.assertEqual(set(result["by_app"]), {"vulnshop", "vuln-bank", "dvapi", "crapi"})
        overall = result["all_apps"]
        self.assertEqual(overall["akto_scope"], {"setup": 10, "pilot": 70, "outside_batches": 7849})
        self.assertEqual(overall["flagged_by_truth"],
                         {"confirmed_exposure": 893, "allowed_cross_user_public_profile": 20})
        for key in ("tp", "fp", "tn", "fn", "n", "unknown_negative", "unknown_positive"):
            self.assertEqual(overall["feature_baseline"][key],
                             sum(app["feature_baseline"][key] for app in result["by_app"].values()))
        self.assertEqual(result["development"] - result["excluded"], 7929)
