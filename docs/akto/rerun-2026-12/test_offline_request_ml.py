"""Check truth and archived-scope accounting for the offline ML component run."""
import unittest

from offline_request_ml import score


class OfflineRequestMlTest(unittest.TestCase):
    def setUp(self):
        self.predictions = {"cblof": {
            "positive_alert": {"status": "ok", "anomalous": True},
            "positive_clear": {"status": "ok", "anomalous": False},
            "negative_alert": {"status": "ok", "anomalous": True},
            "negative_clear": {"status": "ok", "anomalous": False},
            "context_alert": {"status": "ok", "anomalous": True},
        }}
        self.truth = {
            "positive_alert": {"truth_status": "confirmed_exposure", "attack_intent": True},
            "positive_clear": {"truth_status": "confirmed_exposure", "attack_intent": False},
            "negative_alert": {"truth_status": "allowed_owner_read", "attack_intent": False},
            "negative_clear": {"truth_status": "blocked", "attack_intent": False},
            "context_alert": {"truth_status": "normal_setup_or_support", "attack_intent": False},
        }
        self.scopes = {"positive_alert": "pilot", "positive_clear": "outside_batches",
                       "negative_alert": "pilot", "negative_clear": "setup"}
        self.published = {"detectors": {"cblof": {
            "serve_tp": 1, "serve_fp": 2, "serve_tn": 0, "serve_fn": 0}}}

    def test_scored_get_is_separate_from_context_and_scope(self):
        result = score(self.predictions, self.truth, self.published, self.scopes)["cblof"]
        self.assertEqual({key: result[key] for key in ("tp", "fp", "tn", "fn")},
                         {"tp": 1, "fp": 1, "tn": 1, "fn": 1})
        self.assertEqual(result["decided_scored_get"], 4)
        self.assertEqual(result["context"], {"alert": 1})
        self.assertEqual(result["by_archived_akto_scope"]["pilot"]["tp"], 1)
        self.assertEqual(result["by_archived_akto_scope"]["outside_batches"]["fn"], 1)

    def test_scored_get_without_archive_scope_is_rejected(self):
        self.scopes.pop("positive_alert")
        with self.assertRaisesRegex(ValueError, "missing from the archived scope ledger"):
            score(self.predictions, self.truth, self.published, self.scopes)


if __name__ == "__main__":
    unittest.main()
