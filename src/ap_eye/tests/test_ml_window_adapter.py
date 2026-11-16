import copy
import itertools
import unittest

from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES, window_to_vector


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


if __name__ == "__main__":
    unittest.main()
