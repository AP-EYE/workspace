import copy
import itertools
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from ap_eye.analyzers.behavior_rules import aggregate_window
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES, window_to_vector
from ap_eye.ops import live_analysis


def window(**over):
    base = {"api_id": "GET /api/users/{id}", "actor": "alice", "requests": 50, "distinct_ids": 40,
            "distinct_ratio": 0.8, "median_gap_seconds": 5.0, "error_ratio": 0.02}
    return {**base, **over}


class WindowAdapterTest(unittest.TestCase):
    def test_fixed_feature_order_and_shape(self):
        vector = window_to_vector(window())
        self.assertEqual(WINDOW_FEATURES, ("requests", "distinct_ratio", "median_gap_seconds", "error_ratio"))
        self.assertEqual(vector, {"api_id": "GET /api/users/{id}", "features": list(WINDOW_FEATURES),
                                  "baseline_windows": [], "observed_window": [50, 0.8, 5.0, 0.02]})
        self.assertEqual(vector["baseline_windows"], [])
        self.assertNotIn("distinct_ids", vector)
        self.assertNotIn("actor", vector)

    def test_independent_of_key_order(self):
        w = window()
        reordered = dict(reversed(list(w.items())))
        self.assertEqual(window_to_vector(w), window_to_vector(reordered))

    def test_none_gating_each_field_and_combinations(self):
        names = ("distinct_ratio", "median_gap_seconds", "error_ratio")
        for size in (1, 2, 3):
            for combo in itertools.combinations(names, size):
                with self.subTest(combo=combo):
                    self.assertIsNone(window_to_vector(window(**{n: None for n in combo})))

    def test_zero_is_a_real_value(self):
        vector = window_to_vector(window(requests=0, distinct_ratio=0.0, median_gap_seconds=0.0, error_ratio=0.0))
        self.assertEqual(vector["observed_window"], [0, 0.0, 0.0, 0.0])

    def test_input_not_mutated(self):
        for w in (window(), window(error_ratio=None)):
            before = copy.deepcopy(w)
            window_to_vector(w)
            self.assertEqual(w, before)


class RealAggregatorBoundaryTest(unittest.TestCase):
    """Real ``aggregate_window`` output through the real adapter/``build_ml_result`` chain.

    The aggregator reports uncomputable values as None, never -1. The adapter stops at None; it does
    not (and these tests do not claim it does) reject a caller-supplied -1.
    """

    API, ACTOR, START = "GET /api/users/{id}", "alice", "2026-01-01T00:00:00+00:00"

    def event(self, second, record_id="1", status=200):
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=second)
        return {"timestamp": stamp.isoformat(), "api_id": self.API, "actor": self.ACTOR,
                "record_id": record_id, "status": status}

    def aggregate(self, events):
        return aggregate_window(events, self.API, self.ACTOR, self.START, 300)

    def assert_no_sentinel(self, window):
        for name in WINDOW_FEATURES:
            self.assertNotEqual(window[name], -1, name)

    def assert_insufficient_without_io(self, window):
        class Forbidden:
            def __getattr__(self, name):
                raise AssertionError(f"DB touched: {name}")

        def forbidden(*args, **kwargs):
            raise AssertionError("model/DB access before insufficient_data")

        with mock.patch.object(live_analysis, "_named_model", forbidden), \
                mock.patch.object(live_analysis, "ensure_default_bundle", forbidden):
            result = live_analysis.build_ml_result(window, Path("does-not-exist.skops"), conn=Forbidden())
            result_default = live_analysis.build_ml_result(window, conn=Forbidden())
        self.assertEqual(result, {"status": "insufficient_data"})
        self.assertEqual(result_default, {"status": "insufficient_data"})

    def test_empty_window(self):
        window = self.aggregate([])
        self.assertEqual(window["requests"], 0)
        for name in ("distinct_ratio", "median_gap_seconds", "error_ratio"):
            self.assertIsNone(window[name])
        self.assert_no_sentinel(window)
        self.assertIsNone(window_to_vector(window))
        self.assert_insufficient_without_io(window)

    def test_single_event(self):
        window = self.aggregate([self.event(0)])
        self.assertIsNone(window["median_gap_seconds"])
        self.assert_no_sentinel(window)
        self.assertIsNone(window_to_vector(window))
        self.assert_insufficient_without_io(window)

    def test_multiple_events(self):
        window = self.aggregate([self.event(0, "1"), self.event(10, "2"), self.event(30, "3", 404)])
        vector = window_to_vector(window)
        self.assertEqual(vector["observed_window"], [3, 1.0, 15.0, 1 / 3])
        self.assertNotIn(-1, vector["observed_window"])

    def test_out_of_order_timestamps(self):
        shuffled = [self.event(30, "3"), self.event(0, "1"), self.event(10, "2")]
        window = self.aggregate(shuffled)
        self.assertEqual(window_to_vector(window), window_to_vector(self.aggregate(sorted(
            shuffled, key=lambda e: e["timestamp"]))))
        self.assertGreaterEqual(window["median_gap_seconds"], 0)
        self.assertNotIn(-1, window_to_vector(window)["observed_window"])

    def test_simultaneous_timestamps_are_a_real_zero_gap(self):
        window = self.aggregate([self.event(5, "1"), self.event(5, "2")])
        self.assertEqual(window["median_gap_seconds"], 0.0)
        vector = window_to_vector(window)
        self.assertEqual(vector["observed_window"][2], 0.0)
        self.assertNotIn(-1, vector["observed_window"])

    def test_adapter_does_not_reject_a_raw_minus_one(self):
        """Documents current behavior (not a feature): only None is gated, so a hand-made -1 passes through."""
        vector = window_to_vector(window(median_gap_seconds=-1))
        self.assertEqual(vector["observed_window"][2], -1)


if __name__ == "__main__":
    unittest.main()
