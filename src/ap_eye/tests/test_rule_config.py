"""The platform's default traffic rules are declarative, not executable JSON (#141: fixed values)."""
import json
from copy import deepcopy
import tempfile
import unittest
from pathlib import Path

from ap_eye.analyzers.rule_config import load_rules, rule_info, validate_rules
from ap_eye.analyzers.behavior_rules import aggregate_window, evaluate, run_replay
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_behavior_rules import API, START, event, make_config


def doc(rules, *, event_variables=None, derived=None, **extra):
    """Raw (unvalidated) rules document, so rejection cases can be exercised."""
    return {"version": 1, "window_seconds": 300,
            "event_variables": event_variables if event_variables is not None else {
                "recent_requests": {"aggregate": "count"},
                "recent_errors": {"aggregate": "count_if", "field": "status", "compare": "gte", "value": 400}},
            "derived_metrics": derived or {}, "rules": rules, **extra}


def busy_window(config, count=20, *, same_object=False):
    events = [event(i, 1 if same_object else i) for i in range(count)]
    return aggregate_window(events, API, "alice", START, config=config)


class RuleConfigTests(unittest.TestCase):
    def test_scope_validation_and_snapshot(self):
        base = {'enabled': True, 'alert': True, 'all': [{'metric': 'requests', 'op': 'gte', 'value': 1}]}
        for scope in ({'type': 'last_requests', 'count': 1}, {'type': 'last_requests', 'count': 5000},
                      {'type': 'time_window', 'seconds': 1}, {'type': 'time_window', 'seconds': 86400}):
            config = validate_rules(doc({'r': {**base, 'scope': scope}}))
            self.assertEqual(rule_info(config)['r']['scope'], scope)
        for scope in ({'type': 'last_requests', 'count': True}, {'type': 'last_requests', 'count': 0},
                      {'type': 'last_requests', 'count': 5001}, {'type': 'time_window', 'seconds': False},
                      {'type': 'time_window', 'seconds': 86401}, {'type': 'session', 'count': 2},
                      {'type': 'last_requests', 'count': 2, 'seconds': 300}, None):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                validate_rules(doc({'r': {**base, 'scope': scope}}))

    def test_rule_info_keeps_comparisons_without_limit_definitions(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 10}]}})
        snapshot = rule_info(config)
        self.assertEqual(snapshot['spike']['all'], config['rules']['spike']['all'])
        self.assertNotIn('limit_definitions', snapshot['spike'])
        self.assertNotIn('config', snapshot['spike'])
        # The snapshot is a deep copy, independent of later edits.
        config['rules']['spike']['all'][0]['op'] = 'lt'
        self.assertEqual(snapshot['spike']['all'][0]['op'], 'gte')

    def test_simple_rule_supports_five_operators_over_a_fixed_value(self):
        for op, value, expected in (("lt", 20, False), ("lte", 20, True),
                                    ("eq", 20, True), ("gte", 20, True), ("gt", 20, False)):
            with self.subTest(op=op):
                config = make_config({"fixed": {"enabled": True, "alert": True,
                    "all": [{"metric": "requests", "op": op, "value": value}]}})
                window = busy_window(config)
                result = evaluate(window, config)
                self.assertEqual((result["status"], result["signals"]["fixed"]["matched"]), ("ok", expected))
                self.assertNotIn("limits", result["signals"]["fixed"])

    def test_fixed_comparison_rejects_non_finite_extra_fields_or_legacy_limit(self):
        for condition in ({"metric": "requests", "op": "eq", "value": True},
                          {"metric": "requests", "op": "eq", "value": float('nan')},
                          {"metric": "requests", "op": "eq", "value": 1e13},
                          {"metric": "requests", "op": "eq", "value": 1, "limit": "requests_high"},
                          {"metric": "requests", "op": "gt", "limit": "requests_high"},
                          {"metric": "requests", "op": "ne", "value": 1}):
            with self.subTest(condition=condition), self.assertRaises(ValueError):
                validate_rules(doc({"bad": {"enabled": True, "alert": True, "all": [condition]}}))

    def test_fixed_object_id_condition_defers_when_ids_are_missing(self):
        config = make_config({'sweep': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'distinct_ids', 'op': 'gte', 'value': 1}]}})
        batch = event_batch()
        for item in batch['events'][-19:]:
            item['record_id'] = None
        result = run_replay(batch['events'], api_id=API, actor='alice',
                            observed_start=batch['observed_start'], config=config)
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_custom_variables_cannot_overwrite_window_identity_or_id_completeness(self):
        for name in ("identified_requests", "api_id", "actor", "start", "end", "duration_seconds"):
            with self.subTest(name=name, kind="event"), self.assertRaises(ValueError):
                validate_rules(doc({}, event_variables={name: {"aggregate": "count"}}))
            with self.subTest(name=name, kind="derived"), self.assertRaises(ValueError):
                validate_rules(doc({}, derived={name: {"const": 1}}))

    def test_json_file_can_define_event_variable_derived_variable_and_rule(self):
        config = doc(
            {"frequent_404": {"enabled": True, "alert": True,
                "when": {"op": "gte", "args": [{"metric": "not_found_rate"}, {"const": .2}]}}},
            event_variables={"recent_requests": {"aggregate": "count"},
                             "not_found_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}},
            derived={"not_found_rate": {"op": "div", "args": [{"metric": "not_found_count"}, {"metric": "requests"}]}})
        batch = event_batch()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = run_replay(batch["events"], api_id=API, actor="alice",
                                observed_start=batch["observed_start"], config=load_rules(path))
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertEqual(result["signals"]["frequent_404"]["observed"]["not_found_rate"], .25)

    def test_json_cannot_expose_headers_or_execute_unknown_rule_operator(self):
        with self.assertRaises(ValueError):
            validate_rules(doc({}, event_variables={"leak": {"aggregate": "distinct", "field": "authorization"}}))
        with self.assertRaises(ValueError):
            validate_rules(doc({"bad": {"enabled": True, "alert": True,
                "when": {"op": "eval", "args": [{"metric": "requests"}, {"const": 1}]}}}))

    def test_status_only_rule_does_not_require_record_ids_or_two_requests(self):
        config = doc(
            {"single_denial": {"enabled": True, "alert": True,
                "when": {"op": "eq", "args": [{"metric": "denied"}, {"const": 1}]}}},
            event_variables={"denied": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}})
        config = validate_rules(config)
        batch = event_batch(observed_count=1)
        for item in batch["events"]:
            item["record_id"] = None
            item["status"] = 404
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            observed_start=batch["observed_start"], config=config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertEqual(result["signals"]["single_denial"]["observed"]["denied"], 1)

    def test_missing_observed_ids_cannot_turn_object_rule_into_normal(self):
        config = validate_rules(doc(
            {"object_sweep": {"enabled": True, "alert": True,
                "when": {"op": "gt", "args": [{"metric": "unique_objects"}, {"const": 2}]}}},
            event_variables={"unique_objects": {"aggregate": "distinct", "field": "record_id"}}))
        batch = event_batch()
        complete = run_replay(batch["events"], api_id=API, actor="alice",
                              observed_start=batch["observed_start"], config=config)
        self.assertEqual((complete["status"], complete["alert"]), ("ok", True))
        for item in batch["events"][-19:]:
            item["record_id"] = None
        incomplete = run_replay(batch["events"], api_id=API, actor="alice",
                                observed_start=batch["observed_start"], config=config)
        self.assertEqual((incomplete["status"], incomplete["alert"]), ("insufficient_data", None))

    def test_decisive_boolean_branch_skips_undefined_arithmetic(self):
        batch = event_batch(observed_count=1)
        undefined = {"op": "gt", "args": [{"op": "div", "args": [{"const": 1}, {"const": 0}]}, {"const": 0}]}
        for op, first, expected in (
            ("or", {"op": "gte", "args": [{"metric": "requests"}, {"const": 1}]}, True),
            ("and", {"op": "lt", "args": [{"metric": "requests"}, {"const": 1}]}, False),
        ):
            with self.subTest(op=op):
                config = make_config({"decisive": {"enabled": True, "alert": True,
                    "when": {"op": op, "args": [first, undefined]}}})
                result = run_replay(batch["events"], api_id=API, actor="alice",
                                    observed_start=batch["observed_start"], config=config)
                self.assertEqual(result["status"], "ok")
                self.assertIs(result["alert"], expected)

    def test_known_alert_survives_an_unrelated_undefined_rule(self):
        batch = event_batch(observed_count=1)
        batch["events"][-1]["status"] = 500
        config = make_config({
            "server_error": {"enabled": True, "alert": True, "all": [
                {"metric": "fixed_status_5xx_count", "op": "gt", "value": 0}]},
            "gap_needed": {"enabled": True, "alert": True, "all": [
                {"metric": "median_gap_seconds", "op": "lt", "value": 1}]}})
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            observed_start=batch["observed_start"], config=config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertIs(result["signals"]["server_error"]["matched"], True)
        self.assertIsNone(result["signals"]["gap_needed"]["matched"])

    def test_undefined_first_branch_without_decisive_later_branch_still_defers(self):
        config = make_config({"unknown_or_false": {"enabled": True, "alert": True,
            "when": {"op": "or", "args": [
                {"op": "gt", "args": [{"metric": "unique_objects"}, {"const": 2}]},
                {"op": "lt", "args": [{"metric": "requests"}, {"const": 1}]}]}}},
            event_variables={"recent_requests": {"aggregate": "count"},
                             "unique_objects": {"aggregate": "distinct", "field": "record_id"}})
        batch = event_batch(observed_count=1)
        batch["events"][-1]["record_id"] = None
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            observed_start=batch["observed_start"], config=config)
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))

    def test_rule_json_can_compare_arithmetic_expressions_with_boolean_logic(self):
        config = make_config({"slow_repeat": {"enabled": True, "alert": True,
            "when": {"op": "and", "args": [
                {"op": "gt", "args": [
                    {"op": "sub", "args": [{"metric": "requests"}, {"metric": "distinct_ids"}]}, {"const": 5}]},
                {"op": "lt", "args": [{"metric": "median_gap_seconds"}, {"const": 2}]}]}}})
        window = busy_window(config, same_object=True)  # requests 20, distinct_ids 1, gap 1s
        matched = evaluate(window, config)
        self.assertEqual(matched["status"], "ok")
        self.assertTrue(matched["signals"]["slow_repeat"]["matched"])
        self.assertTrue(matched["alert"])

    def test_normalized_event_fields_can_define_numeric_window_variables(self):
        config = validate_rules(doc(
            {"not_found": {"enabled": True, "alert": True, "all": [
                {"metric": "not_found_count", "op": "gt", "value": 4}]}},
            event_variables={
                "unique_apis": {"aggregate": "distinct", "field": "api_id"},
                "unique_actors": {"aggregate": "distinct", "field": "actor"},
                "unique_objects": {"aggregate": "distinct", "field": "record_id"},
                "unique_statuses": {"aggregate": "distinct", "field": "status"},
                "elapsed_seconds": {"aggregate": "span_seconds", "field": "timestamp"},
                "not_found_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}}))
        batch = event_batch()
        window = aggregate_window(batch["events"], API, "alice", batch["observed_start"], config=config)
        self.assertEqual({k: window[k] for k in config["event_variables"]}, {
            "unique_apis": 1, "unique_actors": 1, "unique_objects": 20,
            "unique_statuses": 2, "elapsed_seconds": 19, "not_found_count": 5})
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            observed_start=batch["observed_start"], config=config)
        self.assertTrue(result["signals"]["not_found"]["matched"])
        self.assertEqual(result["signals"]["not_found"]["observed"]["not_found_count"], 5)

    def test_event_variable_rejects_window_seconds_field(self):
        config = doc({}, event_variables={"legacy_count": {"aggregate": "count"}})
        self.assertEqual(validate_rules(config), config)
        # Per-variable observation windows are removed: window_seconds is not an allowed field.
        config["event_variables"]["legacy_count"]["window_seconds"] = 300
        with self.assertRaises(ValueError):
            validate_rules(config)

    def test_five_minute_observation_can_be_default_without_an_alert_threshold(self):
        config = validate_rules(doc({}, event_variables={"recent_requests": {"aggregate": "count"}}))
        events = [{"api_id": "api", "actor": "alice", "timestamp": "2026-01-01T00:04:00+00:00",
                   "status": 200, "record_id": "1"}]
        observed = aggregate_window(events, "api", "alice", "2026-01-01T00:00:00+00:00", config=config)
        self.assertEqual(observed["recent_requests"], 1)
        result = run_replay(events, api_id="api", actor="alice",
                            observed_start="2026-01-01T00:00:00+00:00", config=config)
        self.assertEqual((result["status"], result["alert"]), ("disabled", None))
        self.assertEqual(result["observed_variables"],
                         {"recent_requests": {"value": 1, "window_seconds": 300}})

    def test_shipped_defaults_observe_five_minutes_without_an_alert_threshold(self):
        config = load_rules()
        self.assertEqual(config["window_seconds"], 300)
        self.assertEqual(config["event_variables"]["recent_requests"], {"aggregate": "count"})
        self.assertNotIn("window_seconds", config["event_variables"]["recent_errors"])
        self.assertNotIn("limits", config)
        self.assertNotIn("min_normal_windows", config)
        self.assertEqual(set(config["rules"]), {"many_objects", "burst", "denials"})
        self.assertTrue(all(rule["enabled"] and rule["alert"] for rule in config["rules"].values()))

    def test_rejects_untrusted_expressions_and_unknown_metrics(self):
        for change in ({"op": "eval"}, {"metric": "__class__"}, {"metric": []}):
            config = doc({"bad": {"enabled": True, "alert": True,
                "all": [{"metric": "requests", "op": "gt", "value": 1}]}})
            config["rules"]["bad"]["all"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_rules(config)

    def test_rejects_non_integer_window_seconds(self):
        with self.assertRaises(ValueError):
            validate_rules(doc({}, window_seconds=True))
        with self.assertRaises(ValueError):
            validate_rules(doc({}, window_seconds=0))

    def test_reload_picks_up_json_edits(self):
        config = doc({"spike": {"enabled": True, "alert": True, "all": [
            {"metric": "requests", "op": "gte", "value": 1}]}})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            self.assertTrue(load_rules(path)["rules"]["spike"]["enabled"])
            config["rules"]["spike"]["enabled"] = False
            path.write_text(json.dumps(config), encoding="utf-8")
            self.assertFalse(load_rules(path)["rules"]["spike"]["enabled"])

    def test_json_condition_and_enablement_change_the_actual_alert(self):
        window = busy_window(make_config({}))  # requests 20, distinct_ids 20
        base = make_config({"many_objects": {"enabled": True, "alert": True, "all": [
            {"metric": "requests", "op": "gt", "value": 100}]}})
        self.assertFalse(evaluate(window, base)["alert"])
        config = deepcopy(base)
        config["rules"]["many_objects"]["all"] = [{"metric": "requests", "op": "gt", "value": 5}]
        self.assertTrue(evaluate(window, validate_rules(config))["alert"])
        config["rules"]["many_objects"]["enabled"] = False
        disabled = evaluate(window, validate_rules(config))
        self.assertEqual(disabled["status"], "disabled")
        self.assertIsNone(disabled["alert"])

    def test_json_derived_metric_can_drive_a_new_rule(self):
        config = validate_rules(doc(
            {"dense_reads": {"enabled": True, "alert": True, "all": [
                {"metric": "requests_per_object", "op": "gt", "value": 5}]}},
            derived={"requests_per_object": {"op": "div", "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]}}))
        window = busy_window(config, same_object=True)  # 20 requests / 1 object = 20
        result = evaluate(window, config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertTrue(result["signals"]["dense_reads"]["matched"])
        self.assertEqual(result["signals"]["dense_reads"]["observed"]["requests_per_object"], 20)

    def test_invalid_arithmetic_operator_is_rejected_as_config_error(self):
        with self.assertRaises(ValueError):
            validate_rules(doc({}, derived={"bad": {"op": [], "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]}}))

    def test_chained_derived_metrics_and_constants(self):
        config = validate_rules(doc(
            {"adjusted_load": {"enabled": True, "alert": True, "all": [
                {"metric": "adjusted", "op": "gt", "value": 100}]}},
            derived={
                "per_object": {"op": "div", "args": [{"metric": "requests"}, {"metric": "distinct_ids"}]},
                "adjusted": {"op": "add", "args": [{"metric": "per_object"}, {"const": 2}]}}))
        window = busy_window(config, same_object=True)  # per_object 20, adjusted 22
        self.assertEqual(evaluate(window, config)["signals"]["adjusted_load"]["observed"]["adjusted"], 22)

    def test_derived_metric_cycles_are_rejected(self):
        with self.assertRaises(ValueError):
            validate_rules(doc({}, derived={"first": {"metric": "second"}, "second": {"metric": "first"}}))

    def test_division_by_zero_does_not_hide_an_independent_alert(self):
        config = validate_rules(doc(
            {"repeat": {"enabled": True, "alert": True, "all": [
                {"metric": "repeat_factor", "op": "gt", "value": 0}]},
             "sweep": {"enabled": True, "alert": True, "all": [
                {"metric": "distinct_ids", "op": "gte", "value": 10}]}},
            derived={"repeat_factor": {"op": "div", "args": [
                {"metric": "requests"}, {"op": "sub", "args": [
                    {"metric": "requests"}, {"metric": "distinct_ids"}]}]}}))
        window = busy_window(config)  # requests 20, distinct_ids 20 -> repeat denom 0
        result = evaluate(window, config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertIsNone(result["signals"]["repeat"]["matched"])
        self.assertIs(result["signals"]["sweep"]["matched"], True)


if __name__ == "__main__":
    unittest.main()
