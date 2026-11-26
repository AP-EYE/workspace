"""Shipped default BOLA/IDOR exploration rule: many distinct objects denied (HTTP 403).

Thresholds are uncalibrated fixed values. A 403 is traffic evidence, not an
authorization label; no false-positive rate is claimed.
"""
import json
import unittest

from ap_eye.analyzers import DEFAULT_ANALYZER, build_event_input, run_analyzer
from ap_eye.analyzers.behavior_rules import aggregate_window, run_replay
from ap_eye.analyzers.rule_config import load_rules, validate_rules
from ap_eye.tests.test_behavior_rules import API, START, event

RULE = "denied_multi_object_403"


def denied(n, *, start=0, **kw):
    return [event(start + i, f"obj-secret-{start + i}", status=403, **kw) for i in range(n)]


def replay(events):
    return run_replay(events, api_id=API, actor="alice", observed_start=START)  # shipped config


def conditional_config(status=403):
    return {"version": 1, "window_seconds": 300,
            "event_variables": {"denied_ids": {"aggregate": "distinct", "field": "record_id",
                                               "status": status}},
            "derived_metrics": {}, "rules": {}}


class ConditionalDistinctValidationTests(unittest.TestCase):
    def test_accepts_http_status_and_stays_backwards_compatible(self):
        validate_rules(conditional_config(403))
        validate_rules({**conditional_config(), "event_variables": {
            "all_ids": {"aggregate": "distinct", "field": "record_id"}}})

    def test_rejects_bad_status_values_and_fields(self):
        for bad in (True, False, "403", 403.0, None, 99, 600, 0, -1, [403]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                validate_rules(conditional_config(bad))
        cfg = conditional_config()
        cfg["event_variables"]["x"] = {"aggregate": "distinct", "field": "actor", "status": 403}
        with self.assertRaises(ValueError):  # only object-ID distinct may be status-conditional
            validate_rules(cfg)
        cfg["event_variables"]["x"] = {"aggregate": "count", "status": 403}
        with self.assertRaises(ValueError):
            validate_rules(cfg)

    def test_window_value_counts_only_matching_status(self):
        cfg = validate_rules(conditional_config())
        events = denied(3) + [event(10 + i, f"ok-{i}") for i in range(4)] + [event(20, "obj-secret-0", status=403)]
        window = aggregate_window(events, API, "alice", START, config=cfg)
        self.assertEqual((window["denied_ids"], window["distinct_ids"]), (3, 7))

    def test_missing_id_on_denied_event_is_uncertain_but_other_status_is_not(self):
        cfg = validate_rules(conditional_config())
        self.assertIsNone(aggregate_window(denied(2) + [event(9, None, status=403)],
                                           API, "alice", START, config=cfg)["denied_ids"])
        self.assertEqual(aggregate_window(denied(2) + [event(9, None, status=200)],
                                          API, "alice", START, config=cfg)["denied_ids"], 2)


class ShippedConfigTests(unittest.TestCase):
    def no_alert(self, events):
        result = replay(events)  # must be a real clean evaluation, not disabled/uncertain
        self.assertEqual((result["status"], result["alert"]), ("ok", False))

    def test_shipped_config_has_exactly_one_supported_rule(self):
        config = load_rules()
        self.assertEqual(list(config["rules"]), [RULE])
        rule = config["rules"][RULE]
        self.assertTrue(rule["enabled"] and rule["alert"])
        self.assertIn("uncalibrated", rule["description"].lower())

    def test_five_distinct_denied_objects_alert(self):
        result = replay(denied(5))
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertTrue(result["signals"][RULE]["matched"])
        self.assertIn("not an authorization verdict", result["meaning"])

    def test_boundary_four_distinct_denied_objects_do_not_alert(self):
        result = replay(denied(4))
        self.assertEqual((result["status"], result["alert"]), ("ok", False))
        self.assertIs(result["signals"][RULE]["matched"], False)

    def test_repeated_denial_of_one_object_does_not_alert(self):
        self.no_alert([event(i, "same", status=403) for i in range(20)])

    def test_success_only_and_404_sweeps_are_not_default_rules(self):
        self.no_alert([event(i, f"p{i}") for i in range(50)])  # pagination
        self.no_alert([event(i, f"d{i}", status=404) for i in range(50)])  # reconciliation

    def test_unrelated_global_distinct_and_403_counts_do_not_combine(self):
        events = denied(3) + [event(10 + i, f"ok-{i}") for i in range(20)] + \
                 [event(40, "x", status=404), event(41, "y", status=404)]
        self.no_alert(events)

    def test_other_actor_api_and_window_denials_are_not_pooled(self):
        events = denied(3) + denied(2, start=10, actor="bob") + denied(2, start=20, api_id="GET /else")
        events += [event(300 + i, f"late-{i}", status=403) for i in range(5)]  # exclusive end
        self.no_alert(events)

    def test_missing_id_on_denied_event_is_uncertain_not_clean_or_alert(self):
        result = replay(denied(5) + [event(9, None, status=403)])
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))
        self.assertIsNone(result["signals"][RULE]["matched"])

    def test_missing_id_on_success_does_not_hide_a_positive(self):
        result = replay(denied(5) + [event(9, None, status=200)])
        self.assertEqual((result["status"], result["alert"]), ("ok", True))

    def test_result_does_not_leak_raw_ids(self):
        self.assertNotIn("obj-secret", json.dumps(replay(denied(6))))

    def test_default_analyzer_actual_path(self):
        def batch(events):
            return build_event_input(events, api_id=API, actor="alice", observed_start=START)
        positive = run_analyzer(DEFAULT_ANALYZER, batch(denied(5)))
        self.assertEqual((positive["status"], positive["anomalous"]), ("ok", True))
        normal = run_analyzer(DEFAULT_ANALYZER, batch([event(i, f"p{i}") for i in range(20)]))
        self.assertEqual((normal["status"], normal["anomalous"]), ("ok", False))
        self.assertNotIn("obj-secret", json.dumps(positive))


if __name__ == "__main__":
    unittest.main()
