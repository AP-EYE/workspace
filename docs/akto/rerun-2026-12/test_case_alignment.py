import json
import tempfile
import unittest
from pathlib import Path

from case_alignment import (ARMS, MANIFEST, ambiguity, paired, response_class,
                            reviewed, saved_results)


def case(rid, positive):
    return {"request_id": rid, "app": "example", "status": 200,
            "label": "positive" if positive else "negative",
            "truth_status": "confirmed_exposure" if positive else "allowed_owner_read",
            "actor_key": rid, "path_key": "same", "api_id": "same", "response_sha256": "f" * 64}


def outcome(rid, status):
    return {"request_id": rid, "status": status, "case_match": "verified",
            "evidence_ref": "synthetic-ref", "reason": "synthetic-reason",
            "case_review": {"basis": "original", "app": "example", "requester": True,
                            "object": True, "permission": True, "outcome": True, "attribution": True}}


class AlignmentTest(unittest.TestCase):
    def setUp(self):
        self.cases = {"p": case("p", True), "n": case("n", False)}
        self.row = {"app": "example", "truth_status": "confirmed_exposure", "state": "replayed",
                    "recorded_status": 200, "current_status": 200, "status_equal": True,
                    "raw_sha256_equal": True, "nonsecret_json_equal": True,
                    "changed_nonsecret_json_paths": []}

    def test_masked_body_without_source_hash_does_not_become_full_match(self):
        source = dict(self.cases["p"], response_sha256=None)
        row = dict(self.row, raw_sha256_equal=None)
        self.assertEqual(response_class(source, row), "partial_only")
        changed = dict(row, nonsecret_json_equal=False, changed_nonsecret_json_paths=["value"])
        self.assertEqual(response_class(source, changed), "content_changed")
        with self.assertRaises(ValueError):
            response_class(source, self.row)

    def test_equal_status_does_not_override_changed_content_or_conflicting_flags(self):
        row = dict(self.row, nonsecret_json_equal=False, changed_nonsecret_json_paths=["value"])
        self.assertEqual(response_class(self.cases["p"], dict(row, raw_sha256_equal=False)),
                         "content_changed")
        for invalid in (row, dict(self.row, current_status=404), dict(self.row, app="other")):
            with self.assertRaises(ValueError):
                response_class(self.cases["p"], invalid)

    def test_same_content_can_have_both_labels(self):
        hashes, actors = ambiguity(self.cases, {"p": "byte_equal", "n": "byte_equal"})[-2:]
        self.assertEqual((hashes["mixed_groups"], hashes["mixed_rows"]), (1, 2))
        self.assertEqual(hashes["minimum_disagreements_if_one_label_per_group"], 1)
        self.assertEqual(actors["mixed_groups"], 0)

    def test_api_warning_or_preflight_status_alone_is_not_a_verdict(self):
        row = outcome("p", "detected")
        for bad in ({"basis": "preflight"}, {"basis": "replay"}, {"attribution": False},
                    {"permission": "true"}, {"requester": None}, {"app": "another"}):
            record = dict(row, case_review={**row["case_review"], **bad})
            self.assertEqual(reviewed(record, self.cases["p"]), "unmatched")
        row["case_review"].update(basis="replay", response_equivalent=True, response_ref="proof")
        self.assertEqual(reviewed(row, self.cases["p"]), "detected")
        row["case_review"]["response_equivalent"] = False
        self.assertEqual(reviewed(row, self.cases["p"]), "unmatched")

    def test_only_shared_ids_enter_subset_and_other_arm_does_not_shrink_pair(self):
        final, before, after = ARMS
        arms = {final: {"p": outcome("p", "abstain"), "n": outcome("n", "detected")},
                before: {"n": outcome("n", "not_detected"), "p": outcome("p", "skip")},
                after: {"p": outcome("p", "detected"), "n": outcome("n", "unmatched")}}
        full = paired(self.cases, arms, (final, before))
        self.assertEqual(full["full_cohort"][final]["fp"], 1)
        self.assertEqual(full["full_cohort"][before]["fn_including_skip_and_abstain"], 1)
        partial = paired(self.cases, arms, ARMS)
        self.assertEqual((partial["paired"], partial["unpaired"]), (1, 1))
        self.assertIsNone(partial["full_cohort"])
        self.assertEqual(partial["matched_subset_only"][after]["tp"], 1)
        self.assertEqual(partial["matched_subset_only"][final]["fp"], 0)
        arms[after]["p"] = outcome("p", "error")
        empty = paired(self.cases, arms, ARMS)
        self.assertEqual(empty["paired"], 0)
        self.assertIsNone(empty["matched_subset_only"])

    def test_file_join_rejects_duplicate_or_foreign_records_and_holds_unreviewed(self):
        record = outcome("p", "detected")
        del record["case_review"]
        bundle = {"schema": "ap-eye.issue335.saved-results/1", "arm": ARMS[0],
                  "dataset_manifest_sha256": MANIFEST, "evaluation_unit": "request",
                  "config_sha256": "d" * 64, "run_id": "unit", "detector_version": "unit",
                  "evidence_index": "synthetic-index", "records": [record]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.json"
            path.write_text(json.dumps(bundle), encoding="utf-8")
            arms, _ = saved_results([path], self.cases, set(self.cases))
            self.assertEqual(arms[ARMS[0]]["p"]["status"], "unmatched")
            for rows in ([record, record], [dict(record, request_id="other")]):
                path.write_text(json.dumps(dict(bundle, records=rows)), encoding="utf-8")
                with self.assertRaises(ValueError):
                    saved_results([path], self.cases, set(self.cases))


if __name__ == "__main__":
    unittest.main()
