"""#214 candidate rule: ID-sweep/probing detection via error_ratio + last_requests scope.

This is a PROPOSED addition to the rule-engine vocabulary (behavior_rules.py / rule_config.py),
using features that already exist in production (``error_ratio`` fixed metric,
``scope: {type: last_requests}``) -- no new condition type or code change needed.

Why: the existing BOLA rule concept (owner_is_other, tracked in docs/214-request-ml-benchmark.md)
only fires on a successful (status=200) cross-owner read. An attacker sweeping object ids mostly
gets 403/404 (no ownership info in the response at all) before ever landing on a real id -- that
scanning behaviour was previously invisible to any rule. This rule catches the sweep itself,
regardless of whether it ever succeeds.

NOT activated in any live rules.json / admin-managed ruleset -- this is a validated proposal only.
See docs/214-request-ml-benchmark.md for the real-traffic validation this config was built from.
"""

import unittest

from ap_eye.analyzers.behavior_rules import evaluate_events
from ap_eye.analyzers.rule_config import validate_rules

API = "GET /api/users/{id}"
START = "2026-12-01T00:00:00+00:00"

PROBING_SCAN_RULE_CONFIG = {
    "version": 1, "window_seconds": 300,
    "event_variables": {}, "derived_metrics": {},
    "rules": {
        "probing_scan_error_burst": {
            "description": ("Last 5 requests on this API/actor: 3+ got 403/404 -- looks like "
                            "id-sweeping/probing, not normal use. Traffic anomaly, not a BOLA verdict."),
            "enabled": True, "alert": True,
            "scope": {"type": "last_requests", "count": 5},
            "all": [{"metric": "error_ratio", "op": "gte", "value": 0.6}],
        }
    },
}


def event(second, *, actor="alice", status=200, record_id="1"):
    return {"timestamp": f"2026-12-01T00:{second // 60:02}:{second % 60:02}+00:00",
            "api_id": API, "actor": actor, "record_id": record_id if status == 200 else None,
            "status": status}


class ProbingScanRuleTests(unittest.TestCase):
    def test_config_validates_against_the_production_rule_schema(self):
        validate_rules(PROBING_SCAN_RULE_CONFIG)  # must not raise

    def test_normal_self_only_actor_never_alerts(self):
        # A user repeatedly reading only their own, always-existing record: always 200, never 403/404.
        events = [event(i * 10, actor="alice", status=200) for i in range(20)]
        _, result, _ = evaluate_events(events, api_id=API, actor="alice", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertFalse(result["alert"])

    def test_actor_with_three_of_five_recent_non200_alerts(self):
        # A sweep across mostly-invalid ids: 404, 404, 200 (lucky hit), 404, 404 -> error_ratio 0.8.
        events = [event(0, status=404), event(1, status=404), event(2, status=200, record_id="7"),
                  event(3, status=404), event(4, status=404)]
        _, result, _ = evaluate_events(events, api_id=API, actor="alice", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertTrue(result["alert"])
        self.assertAlmostEqual(result["signals"]["probing_scan_error_burst"]["observed"]["error_ratio"], 0.8)

    def test_two_of_five_non200_does_not_alert(self):
        # Below the 0.6 threshold: 2 of 5 is a normal rate of occasional not-found errors.
        events = [event(0, status=404), event(1, status=200, record_id="1"),
                  event(2, status=200, record_id="1"), event(3, status=404),
                  event(4, status=200, record_id="1")]
        _, result, _ = evaluate_events(events, api_id=API, actor="alice", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertFalse(result["alert"])

    def test_short_burst_under_scope_count_is_insufficient_not_cleared(self):
        # Only 3 total requests ever (scope needs 5) -- held as insufficient_data, never a false
        # "clear". A real attacker making only 3 probes before giving up is invisible to this
        # rule as configured; documented limitation, not a bug.
        events = [event(0, status=404), event(1, status=404), event(2, status=404)]
        _, result, _ = evaluate_events(events, api_id=API, actor="alice", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertIsNone(result["alert"])
        self.assertEqual(result["status"], "insufficient_data")

    def test_one_stray_old_error_mixed_with_recent_traffic_does_not_false_alert(self):
        # An old, unrelated 404 from months earlier plus a couple of fresh 404s today: the old
        # error ages out of the "last 5" window well before enough fresh errors accumulate, so
        # the ratio never reaches 0.6 here. Confirms last_requests scoping does not silently
        # combine stale noise with today's traffic into a false alert in this shape.
        events = [
            {"timestamp": "2026-10-01T00:00:00+00:00", "api_id": API, "actor": "alice",
             "record_id": None, "status": 404},
            event(0, status=200), event(1, status=200), event(2, status=200), event(3, status=200),
            event(4, status=404), event(5, status=404),
        ]
        _, result, _ = evaluate_events(events, api_id=API, actor="alice", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertFalse(result["alert"])

    def test_one_actors_scan_does_not_flag_a_different_actor(self):
        scanning = [event(i, actor="mallory", status=404) for i in range(5)]
        clean = [event(i, actor="alice", status=200) for i in range(20)]
        events = scanning + clean
        _, result, _ = evaluate_events(events, api_id=API, actor="alice", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertFalse(result["alert"])
        _, result, _ = evaluate_events(events, api_id=API, actor="mallory", start=START,
                                        seconds=300, config=PROBING_SCAN_RULE_CONFIG)
        self.assertTrue(result["alert"])


if __name__ == "__main__":
    unittest.main()
