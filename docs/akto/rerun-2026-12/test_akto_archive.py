"""The archive may measure coverage, but must never impersonate original verdicts."""
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from akto_archive import (ADD, AFTER, AUTH, BEFORE, HERE, NUMERIC, SKIPS, TEMPLATES,
                          alert_audit, describe, join_events, read_events, replay_classes,
                          source_state)


def event(template=ADD, result="no_alert", **kwargs):
    row = dict.fromkeys(NUMERIC, 0)
    row.update(ordinal=1, batch=0, template=template, result=result)
    row.update(kwargs)
    return row


class ArchiveValidation(unittest.TestCase):
    def setUp(self):
        self.cases = [{"app": "demo", "api_id": "GET /example", "status": 200,
                       "response_sha256": "a" * 64, "truth_status": "allowed_owner_read"}]
        self.rows = [event(t, SKIPS[0]) for t in TEMPLATES]

    def join(self, rows):
        return join_events(self.cases, rows, range(1))[1]

    def test_skipped_missing_and_unrepresented_are_distinct(self):
        self.assertEqual(source_state({}), "outside_pilot")
        self.assertEqual(source_state(self.join(self.rows)), "all_skip")
        missing = [event("none", "not_imported")]
        with self.assertRaisesRegex(ValueError, "unexpected import"):
            self.join(missing)
        self.cases[0]["status"] = 404
        self.assertEqual(source_state(self.join(missing)), "not_imported")

    def test_one_variant_cannot_create_a_baseline_alert(self):
        self.rows[-1] = event(AFTER, "alert", other_200=1)
        self.assertEqual(source_state(self.join(self.rows)), "all_skip")

    def test_invalid_attempts_never_become_negatives(self):
        for row in [event(), event(result=SKIPS[1], other_500=1), event(other_500=-1),
                    event(result="alert", other_500=1), event(result="unknown", other_200=1),
                    event(other_200=1, response_equal=2), event(result="alert", other_200=2)]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                describe(row)

    def test_http_errors_stay_distinct_from_200(self):
        self.assertEqual(describe(event(other_500=3)), "only_500")
        self.assertEqual(describe(event(other_200=1, other_500=1)), "mixed_200_500")
        self.assertEqual(describe(event(other_200=1)), "only_200")

    def test_incomplete_or_foreign_assignments_are_rejected(self):
        for rows in [[], self.rows[:-1], self.rows + [self.rows[0]],
                     [dict(self.rows[0], batch=1), *self.rows[1:]],
                     [dict(self.rows[0], ordinal=2), *self.rows[1:]],
                     [dict(self.rows[0], template="foreign"), *self.rows[1:]],
                     [event(ADD, common_200=1), *self.rows[1:]]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.join(rows)

    def test_common_pairs_must_agree_on_status(self):
        self.rows[-2:] = [event(BEFORE, common_200=1), event(AFTER, common_500=1)]
        with self.assertRaisesRegex(ValueError, "paired counts"):
            self.join(self.rows)
        self.rows[-2:] = [event(k, common_200=1, common_500=1) for k in (BEFORE, AFTER)]
        with self.assertRaisesRegex(ValueError, "individual pair"):
            self.join(self.rows)

    def test_duplicate_or_missing_replay_evidence_is_rejected(self):
        for metadata in [
            {"response": {"partial_only": [1], "content_changed": [1]}, "counts": {}},
            {"response": {"partial_only": [1]}, "counts": {"partial_only": 1}},
            {"response": {"content_changed": [0]}, "counts": {"content_changed": 1}},
        ]:
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                replay_classes(self.cases, metadata)

    def test_archive_alone_cannot_verify_protected_probe_identity(self):
        self.rows[1] = event(AUTH, "alert", other_200=1, auth_changed=1, response_equal=1)
        policy = {"demo": {"owners": {"GET /example": {"owner_only": True}}}}
        result, reviews = alert_audit(self.cases, {1: self.join(self.rows)}, ["byte_equal"], policy)
        self.assertEqual(reviews, {1: "owner_only_needs_private_identity_evidence"})
        self.assertEqual(result["owner_only_identity_not_in_archive"], 1)
        self.assertIsNone(result["precision_from_archive"])
        self.rows[1]["auth_changed"] = 0
        with self.assertRaisesRegex(ValueError, "missing alert evidence"):
            alert_audit(self.cases, {1: self.join(self.rows)}, ["byte_equal"], policy)

    def test_crlf_is_portable_but_edited_events_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "archive-events.csv"
            data = (HERE / "artifacts" / path.name).read_bytes().replace(b"\r\n", b"\n")
            digest = hashlib.sha256(data).hexdigest()
            path.write_bytes(data.replace(b"\n", b"\r\n"))
            self.assertEqual(len(list(read_events(path.parent, digest))), 308)
            path.write_bytes(data + b"\n")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                list(read_events(path.parent, digest))


class SavedArchive(unittest.TestCase):
    def test_full_offline_regeneration(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            ledger = out / "private" / "ledger.csv"
            subprocess.run([sys.executable, "-B", str(HERE / "akto_archive.py"), "--output", temp,
                            "--ledger", str(ledger)], check=True, stdout=subprocess.PIPE)
            for name in ("akto-probe-alert-audit.json", "artifacts/archive-report.json",
                         "artifacts/archive-coverage.csv", "artifacts/archive-matrix.csv"):
                self.assertEqual((out / name).read_bytes(),
                                 (HERE / name).read_bytes().replace(b"\r\n", b"\n"), name)
            with ledger.open(encoding="utf8", newline="") as f:
                rows = list(csv.DictReader(f))
            report = json.loads((out / "artifacts/archive-report.json").read_bytes())
            alerts = json.loads((out / "akto-probe-alert-audit.json").read_bytes())
        self.assertEqual(len(rows), 7929)
        self.assertEqual(len({r["request_id"] for r in rows}), len(rows))
        self.assertEqual(Counter(r["source_label"] for r in rows), {"positive": 893, "negative": 7036})
        self.assertEqual(Counter(r["batch"] for r in rows),
                         {"": 7849, **dict.fromkeys(map(str, range(8)), 10)})
        pilot = [r for r in rows if r["batch"] not in ("0", "")]
        self.assertTrue(all(None not in r and None not in r.values() for r in rows))
        self.assertEqual(Counter(r["scope"] for r in rows),
                         {"pilot": 70, "setup": 10, "outside_batches": 7849})
        self.assertTrue(all(r["original_request_verdict"] == "unavailable" for r in rows))
        self.assertEqual(Counter(r["alert_policy_review"] for r in pilot),
                         {"owner_only_needs_private_identity_evidence": 21,
                          "false_alert_public_profile": 7, "": 42})
        self.assertEqual(sum(int(r["fuzz_common_attempts"] or 0) for r in pilot), 63)
        for template, status, count in [(BEFORE, "500", 42), (AFTER, "500", 90),
                                        (BEFORE, "200", 21), (AFTER, "200", 75)]:
            column = f"{template}_http_{status}"
            self.assertEqual(sum(int(r[column] or 0) for r in pilot), count)
            self.assertTrue(all(r[column] == "" for r in rows
                                if r[template] in {"outside_pilot", "not_imported"}))
            self.assertTrue(all(r[column] == "0" for r in rows if r[template] in SKIPS))
        self.assertEqual(Counter(r["baseline_source_state"] for r in pilot),
                         {"alert": 28, "executed_no_alert": 21, "all_skip": 17, "not_imported": 4})
        self.assertEqual(report["pilot_linkage"], {"direct_template_rows": 119,
                         "single_sample_skip_rows": 145, "attempts": 305, "not_imported_sources": 4})
        self.assertEqual(report["early_pilot_overlap"], {"setup": 1, "pilot": 1})
        self.assertEqual(report["static_name_match_only"]["positive"]["name_gate_after"], 246)
        self.assertEqual(report["static_name_match_only"]["negative"]["name_gate_after"], 1607)
        before, after = [report["by_template"][t] for t in (BEFORE, AFTER)]
        self.assertEqual((before["attempts"], before["http_500"], before["only_500"]), (63, 42, 14))
        self.assertEqual((after["attempts"], after["http_500"], after["mixed_200_500"]), (165, 90, 14))
        self.assertEqual((after["other_200"], after["other_500"]), (54, 48))
        self.assertEqual((before["alert"], after["alert"]), (0, 0))
        self.assertEqual(alerts["alerts_reviewed"], 28)
        self.assertEqual(alerts["false_alert_public_profile"], 7)
        self.assertEqual(alerts["owner_only_identity_not_in_archive"], 21)
        self.assertIsNone(alerts["precision_from_archive"])
        self.assertIsNone(report["original_request_metrics"])


if __name__ == "__main__":
    unittest.main()
