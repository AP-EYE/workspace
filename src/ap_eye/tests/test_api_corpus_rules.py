"""Offline, request-unit candidate evaluation; not a production detector."""
import json
import tempfile
import unittest
from pathlib import Path

from ap_eye.research.api_corpus.evaluate import evaluate_request_rule


class ResearchCandidateTests(unittest.TestCase):
    def test_absent_source_truth_counts_only_alerts_not_false_positives(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "events.jsonl").write_text(json.dumps({"event_id": "a", "features": {"path_dotdot_segment": True}}) + "\n")
            (root / "labels.jsonl").write_text(json.dumps({"event_id": "a", "original_label": None, "label_unit": "unlabelled"}) + "\n")
            frozen = root / "rule.json"
            frozen.write_text(json.dumps({"name": "research_path_dotdot_candidate_v1", "feature": "path_dotdot_segment",
                                          "condition": "equals true", "label_target": "ATRDF request Attack_Tag == Directory Traversal"}))
            result = evaluate_request_rule(root, frozen)
            self.assertEqual(result["unlabelled_alerts"], 1)
            self.assertEqual(result["fp_normal"], 0)
            self.assertIsNone(result["precision"])
            self.assertIsNone(result["recall"])

    def test_unavailable_features_are_not_counted_as_true_negatives(self):
        events = [{"event_id": "a", "features": {"path_dotdot_segment": True}},
                  {"event_id": "b", "features": {"path_dotdot_segment": False}},
                  {"event_id": "c", "features": {}},
                  {"event_id": "d", "features": {"path_dotdot_segment": True}}]
        labels = [{"event_id": "a", "original_label": "anomaly", "original_attack_type": "Directory Traversal"},
                  {"event_id": "b", "original_label": "anomaly", "original_attack_type": "Directory Traversal"},
                  {"event_id": "c", "original_label": "normal", "original_attack_type": None},
                  {"event_id": "d", "original_label": "normal", "original_attack_type": None}]
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            with (root / "events.jsonl").open("w") as f:
                for e in events: f.write(json.dumps(e) + "\n")
            with (root / "labels.jsonl").open("w") as f:
                for l in labels: f.write(json.dumps(l) + "\n")
            frozen = root / "rule.json"
            frozen.write_text(json.dumps({"name": "research_path_dotdot_candidate_v1",
                                          "feature": "path_dotdot_segment", "condition": "equals true",
                                          "label_target": "ATRDF request Attack_Tag == Directory Traversal"}))
            result = evaluate_request_rule(root, frozen)
            self.assertEqual(result["tp"], 1)
            self.assertEqual(result["fn"], 1)
            self.assertEqual(result["fp_normal"], 1)
            self.assertEqual(result["unevaluable"], 1)
            self.assertEqual(result["precision"], 0.5)
            self.assertEqual(result["recall"], 0.5)


if __name__ == "__main__":
    unittest.main()
