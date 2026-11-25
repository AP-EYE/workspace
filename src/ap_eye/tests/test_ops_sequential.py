"""#234: the operations path computes record_sequential before object numbers are hashed; the raw numbers
of the last 600 seconds stay only in memory between auto-ingest reads."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from ap_eye.collector.gateway import to_event
from ap_eye.ops import operations
from ap_eye.ops.live_analysis import retained_input_start, semif_result

BASE = datetime(2026, 11, 25, tzinfo=timezone.utc)


def read(t, user, token="hmac:john"):
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": "GET",
                     "path": f"/api/users/{user}", "status": 200,
                     "request": {"headers": {"authorization": token}}})


def normalize(events, **kwargs):
    with patch.object(operations, "list_apis", return_value=[]):
        return operations.normalize_events(None, events, **kwargs)[0]


class FlagTests(unittest.TestCase):
    def test_enumeration_is_flagged_in_one_import(self):
        rows = normalize([read(0, 2), read(10, 3), read(20, 4), read(30, 5), read(40, 2)])
        self.assertEqual([r["record_sequential"] for r in rows], [-1, 1, 1, 1, 0])

    def test_users_are_followed_separately(self):
        rows = normalize([read(0, 2, "hmac:john"), read(5, 3, "hmac:jane"), read(10, 3, "hmac:john")])
        self.assertEqual([r["record_sequential"] for r in rows], [-1, -1, 1])

    def test_earlier_reads_carry_over_in_memory(self):
        """Auto ingest reads a few lines at a time: the step 3 -> 4 spans two reads."""
        sequence = []
        normalize([read(0, 3)], sequence=sequence)
        rows = normalize([read(10, 4)], sequence=sequence)
        self.assertEqual(rows[0]["record_sequential"], 1)
        self.assertEqual(normalize([read(10, 4)])[0]["record_sequential"], -1)  # restart: nothing in memory

    def test_memory_keeps_only_the_warm_up_and_each_request_once(self):
        sequence = []
        normalize([read(0, 3), read(10, 9)], sequence=sequence)
        normalize([read(10, 9)], sequence=sequence)  # a read whose transaction failed, read again
        self.assertEqual([item["record_id"] for item in sequence], ["3", "9"])
        normalize([read(700, 20)], sequence=sequence)  # more than 600 s later
        self.assertEqual([item["record_id"] for item in sequence], ["20"])
        self.assertEqual(set(sequence[0]), {"timestamp", "actor", "api_id", "record_id"})

    def test_earlier_rows_keep_their_own_flags(self):
        sequence = []
        first = normalize([read(0, 3), read(10, 4)], sequence=sequence)
        normalize([read(20, 5)], sequence=sequence)
        self.assertEqual([r["record_sequential"] for r in first], [-1, 1])


class LiveTests(unittest.TestCase):
    def test_window_feature_is_computed_on_the_operations_path(self):
        rows = normalize([read(0, 2), read(10, 3), read(20, 4), read(30, 5), read(40, 6)])
        result, _ = semif_result(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=BASE.isoformat(),
                                 seconds=300, coverage_start=BASE.isoformat(),
                                 coverage_end=(BASE + timedelta(seconds=300)).isoformat(), case_id="seq")
        self.assertEqual(result["status"], "insufficient_baseline")  # a new user: no baseline yet
        from ap_eye.screening.features import window
        observed = window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=BASE.isoformat(),
                          seconds=300, coverage_start=BASE.isoformat(),
                          coverage_end=(BASE + timedelta(seconds=300)).isoformat())
        self.assertEqual(observed["values"]["sequential_object_ratio"], 1.0)  # was always -1 before #234

    def test_flag_changes_do_not_look_like_lost_evidence(self):
        rows = normalize([read(0, 2), read(10, 3), read(20, 4)])
        first = rows[0]["timestamp"]
        unchanged = retained_input_start(first, rows, {"events": rows})
        reread = [{**row, "record_sequential": -1} for row in rows]  # read again without the warm-up
        self.assertEqual(retained_input_start(first, reread, {"events": rows}), unchanged)
        stored_before = [{k: v for k, v in row.items() if k != "record_sequential"} for row in rows]
        self.assertEqual(retained_input_start(first, rows, {"events": stored_before}), unchanged)


if __name__ == "__main__":
    unittest.main()
