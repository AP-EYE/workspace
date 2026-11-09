"""The platform's default traffic rules are declarative, not executable JSON."""
import json
from copy import deepcopy
import tempfile
import unittest
from pathlib import Path

from ap_eye.analyzers.rule_config import load_rules, rule_info, validate_rules
from ap_eye.analyzers.behavior_rules import aggregate_window, calibrate, evaluate, run_replay
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_behavior_rules import API, START, normal_windows
from ap_eye.tests.legacy_rules import legacy_rules


class RuleConfigTests(unittest.TestCase):
    def test_rule_evidence_retains_its_own_comparisons_and_quantiles(self):
        config = deepcopy(legacy_rules())
        config['rules']['many_objects']['all'].append(
            {'metric': 'requests', 'op': 'gte', 'value': 10})
        snapshot = rule_info(config)
        self.assertEqual(snapshot['many_objects']['all'], config['rules']['many_objects']['all'])
        self.assertEqual(snapshot['many_objects']['limit_definitions'], {
            'distinct_ids_high': config['limits']['distinct_ids_high'],
            'distinct_ratio_high': config['limits']['distinct_ratio_high']})
        self.assertNotIn('config', snapshot['many_objects'])
        config['rules']['many_objects']['all'][0]['op'] = 'lt'
        self.assertEqual(snapshot['many_objects']['all'][0]['op'], 'gt')

    def test_simple_rule_supports_five_operators_with_fixed_or_normal_reference(self):
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 1,
                   "distinct_ratio": .05, "median_gap_seconds": 1}
        for op, value, expected in (("lt", 20, False), ("lte", 20, True),
                                    ("eq", 20, True), ("gte", 20, True), ("gt", 20, False)):
            with self.subTest(op=op, value=value):
                config = deepcopy(legacy_rules())
                for rule in config["rules"].values():
                    rule["enabled"] = False
                config["rules"]["fixed"] = {"enabled": True, "alert": True,
                    "all": [{"metric": "requests", "op": op, "value": value}]}
                profile = calibrate(normal_windows(), api_id=API, actor="alice", config=config)
                result = evaluate(current, profile)
                self.assertEqual((result["status"], result["signals"]["fixed"]["matched"]), ("ok", expected))
                self.assertEqual(result["signals"]["fixed"]["limits"], {})
        config["rules"]["fixed"]["all"] = [{"metric": "requests", "op": "gte", "limit": "requests_high"}]
        self.assertEqual(evaluate(current, calibrate(normal_windows(), api_id=API, actor="alice", config=config))["status"], "ok")

    def test_fixed_comparison_rejects_non_finite_or_extra_fields(self):
        for condition in ({"metric": "requests", "op": "eq", "value": True},
                          {"metric": "requests", "op": "eq", "value": float('nan')},
                          {"metric": "requests", "op": "eq", "value": 1e13},
                          {"metric": "requests", "op": "eq", "value": 1, "limit": "requests_high"},
                          {"metric": "requests", "op": "ne", "value": 1}):
            with self.subTest(condition=condition):
                config = deepcopy(legacy_rules())
                config["rules"]["many_objects"]["all"] = [condition]
                with self.assertRaises(ValueError):
                    validate_rules(config)

    def test_fixed_object_id_condition_defers_when_ids_are_missing(self):
        config = deepcopy(legacy_rules())
        config['rules']['many_objects']['all'] = [
            {'metric': 'distinct_ids', 'op': 'gte', 'value': 1}]
        batch = event_batch()
        for item in batch['events'][-19:]:
            item['record_id'] = None
        result = run_replay(batch['events'], api_id=API, actor='alice',
                            normal_starts=batch['normal_starts'], observed_start=batch['observed_start'], config=config)
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_custom_variables_cannot_overwrite_window_identity_or_id_completeness(self):
        for name in ("identified_requests", "api_id", "actor", "start", "end", "duration_seconds"):
            with self.subTest(name=name, kind="event"):
                config = deepcopy(legacy_rules())
                config["event_variables"][name] = {"aggregate": "count"}
                with self.assertRaises(ValueError):
                    validate_rules(config)
            with self.subTest(name=name, kind="derived"):
                config = deepcopy(legacy_rules())
                config["derived_metrics"][name] = {"const": 1}
                with self.assertRaises(ValueError):
                    validate_rules(config)

    def test_json_file_can_define_event_variable_derived_variable_and_rule(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["event_variables"]["not_found_count"] = {
            "aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}
        config["derived_metrics"]["not_found_rate"] = {"op": "div", "args": [
            {"metric": "not_found_count"}, {"metric": "requests"}]}
        config["rules"]["frequent_404"] = {"enabled": True, "alert": True,
            "when": {"op": "gte", "args": [{"metric": "not_found_rate"}, {"const": .2}]}}
        batch = event_batch()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = run_replay(batch["events"], api_id=API, actor="alice",
                                normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                                config=load_rules(path))
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["alert"])
        self.assertEqual(result["signals"]["frequent_404"]["observed"]["not_found_rate"], .25)

    def test_json_cannot_expose_headers_or_execute_unknown_rule_operator(self):
        config = deepcopy(legacy_rules())
        config["event_variables"]["leak"] = {"aggregate": "distinct", "field": "authorization"}
        with self.assertRaises(ValueError):
            validate_rules(config)
        config = deepcopy(legacy_rules())
        config["rules"]["bad"] = {"enabled": True, "alert": True,
            "when": {"op": "eval", "args": [{"metric": "requests"}, {"const": 1}]}}
        with self.assertRaises(ValueError):
            validate_rules(config)

    def test_status_only_rule_does_not_require_record_ids_or_two_requests(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["event_variables"]["denied"] = {
            "aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}
        config["rules"]["single_denial"] = {"enabled": True, "alert": True,
            "when": {"op": "eq", "args": [{"metric": "denied"}, {"const": 1}]}}
        batch = event_batch(observed_count=1)
        for item in batch["events"]:
            item["record_id"] = None
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["alert"])
        self.assertEqual(result["signals"]["single_denial"]["observed"]["denied"], 1)

    def test_missing_observed_ids_cannot_turn_custom_object_rule_into_normal(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["event_variables"]["unique_objects"] = {"aggregate": "distinct", "field": "record_id"}
        config["derived_metrics"]["object_count"] = {"op": "add", "args": [
            {"metric": "unique_objects"}, {"const": 0}]}
        config["rules"]["object_sweep"] = {"enabled": True, "alert": True,
            "when": {"op": "gt", "args": [{"metric": "object_count"}, {"const": 2}]}}
        batch = event_batch()
        complete = run_replay(batch["events"], api_id=API, actor="alice",
                              normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                              config=config)
        self.assertEqual((complete["status"], complete["alert"]), ("ok", True))
        for item in batch["events"][-19:]:
            item["record_id"] = None
        incomplete = run_replay(batch["events"], api_id=API, actor="alice",
                                normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                                config=config)
        self.assertEqual(incomplete["status"], "insufficient_data")
        self.assertIsNone(incomplete["alert"])

    def test_missing_ids_cannot_make_non_null_count_look_clean(self):
        for derived in (False, True):
            with self.subTest(derived=derived):
                config = deepcopy(legacy_rules())
                for rule in config["rules"].values():
                    rule["enabled"] = False
                config["event_variables"]["identified"] = {
                    "aggregate": "count_if", "field": "record_id", "compare": "ne", "value": None}
                metric = "identified"
                if derived:
                    config["derived_metrics"]["identified_plus_zero"] = {"op": "add", "args": [
                        {"metric": "identified"}, {"const": 0}]}
                    metric = "identified_plus_zero"
                config["rules"]["identified_many"] = {"enabled": True, "alert": True,
                    "when": {"op": "gt", "args": [{"metric": metric}, {"const": 2}]}}
                batch = event_batch()
                complete = run_replay(batch["events"], api_id=API, actor="alice",
                                      normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                                      config=config)
                self.assertEqual((complete["status"], complete["alert"]), ("ok", True))
                for item in batch["events"][-19:]:
                    item["record_id"] = None
                incomplete = run_replay(batch["events"], api_id=API, actor="alice",
                                        normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                                        config=config)
                self.assertEqual((incomplete["status"], incomplete["alert"]), ("insufficient_data", None))

    def test_rule_json_can_compare_arithmetic_expressions_with_boolean_logic(self):
        config = deepcopy(legacy_rules())
        config["rules"]["slow_repeat"] = {
            "enabled": True, "alert": True,
            "when": {"op": "and", "args": [
                {"op": "gt", "args": [
                    {"op": "sub", "args": [{"metric": "requests"}, {"metric": "distinct_ids"}]},
                    {"limit": "requests_high"}]},
                {"op": "or", "args": [
                    {"op": "gte", "args": [{"metric": "error_ratio"}, {"const": .25}]},
                    {"op": "lt", "args": [{"metric": "median_gap_seconds"}, {"const": 2}]}]}]}}
        profile = calibrate(normal_windows(), api_id=API, actor="alice", config=config)
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 1,
                   "distinct_ratio": .05, "error_ratio": 0, "median_gap_seconds": 1}
        matched = evaluate(current, profile)
        self.assertEqual(matched["status"], "ok")
        self.assertTrue(matched["signals"]["slow_repeat"]["matched"])
        self.assertTrue(matched["alert"])
        quiet = evaluate({**current, "median_gap_seconds": 3}, profile)
        self.assertFalse(quiet["signals"]["slow_repeat"]["matched"])
        self.assertFalse(quiet["alert"])

    def test_decisive_boolean_branch_skips_undefined_arithmetic(self):
        batch = event_batch(observed_count=1)
        undefined = {"op": "gt", "args": [
            {"op": "div", "args": [{"const": 1}, {"const": 0}]}, {"const": 0}]}
        for op, first, expected in (
            ("or", {"op": "gte", "args": [{"metric": "requests"}, {"const": 1}]}, True),
            ("and", {"op": "lt", "args": [{"metric": "requests"}, {"const": 1}]}, False),
        ):
            with self.subTest(op=op):
                config = deepcopy(legacy_rules())
                for rule in config["rules"].values():
                    rule["enabled"] = False
                config["rules"]["decisive"] = {"enabled": True, "alert": True,
                    "when": {"op": op, "args": [first, undefined]}}
                result = run_replay(batch["events"], api_id=API, actor="alice",
                                    normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                                    config=config)
                self.assertEqual(result["status"], "ok")
                self.assertIs(result["alert"], expected)

    def test_decisive_branch_skips_undefined_derived_metric(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["derived_metrics"]["undefined"] = {"op": "div", "args": [
            {"const": 1}, {"const": 0}]}
        config["rules"]["any_request"] = {"enabled": True, "alert": True,
            "when": {"op": "or", "args": [
                {"op": "gte", "args": [{"metric": "requests"}, {"const": 1}]},
                {"op": "gt", "args": [{"metric": "undefined"}, {"const": 0}]}]}}
        batch = event_batch(observed_count=1)
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertEqual(result["signals"]["any_request"]["observed"], {"requests": 1})

    def test_known_5xx_alert_survives_an_unrelated_undefined_rule(self):
        batch = event_batch(observed_count=1)
        batch['events'][-1]['status'] = 500
        missing_gap = {'enabled': True, 'alert': True,
                       'when': {'op': 'lt', 'args': [{'metric': 'median_gap_seconds'}, {'const': 1}]}}
        for kind in ('flat', 'when'):
            for error_first in (False, True):
                with self.subTest(kind=kind, error_first=error_first):
                    config = deepcopy(legacy_rules())
                    for rule in config['rules'].values():
                        rule['enabled'] = False
                    error_rule = {'enabled': True, 'alert': True,
                                  'all': [{'metric': 'fixed_status_5xx_count', 'op': 'gt', 'value': 0}]}
                    if kind == 'flat':
                        missing_gap = {'enabled': True, 'alert': True,
                                       'all': [{'metric': 'median_gap_seconds', 'op': 'lt', 'value': 1}]}
                    config['rules'].update(([('server_error', error_rule), ('gap_needed', missing_gap)]
                                            if error_first else
                                            [('gap_needed', missing_gap), ('server_error', error_rule)]))
                    result = run_replay(batch['events'], api_id=API, actor='alice',
                                        normal_starts=batch['normal_starts'],
                                        observed_start=batch['observed_start'], config=config)
                    self.assertEqual((result['status'], result['alert']), ('ok', True))
                    self.assertIs(result['signals']['server_error']['matched'], True)
                    self.assertIsNone(result['signals']['gap_needed']['matched'])

    def test_decisive_branch_does_not_require_missing_gap(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["rules"]["any_request"] = {"enabled": True, "alert": True,
            "when": {"op": "or", "args": [
                {"op": "gte", "args": [{"metric": "requests"}, {"const": 1}]},
                {"op": "lt", "args": [{"metric": "median_gap_seconds"}, {"const": 2}]}]}}
        batch = event_batch(observed_count=1)
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertEqual(result["signals"]["any_request"]["observed"], {"requests": 1})

    def test_decisive_status_branch_alerts_even_if_skipped_id_branch_lacks_ids(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["event_variables"]["unique_objects"] = {"aggregate": "distinct", "field": "record_id"}
        config["event_variables"]["not_found"] = {
            "aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}
        config["rules"]["denial_or_sweep"] = {"enabled": True, "alert": True,
            "when": {"op": "or", "args": [
                {"op": "gte", "args": [{"metric": "not_found"}, {"const": 1}]},
                {"op": "gt", "args": [{"metric": "unique_objects"}, {"const": 2}]}]}}
        batch = event_batch(observed_count=1)
        batch["events"][-1]["record_id"] = None
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertEqual(result["signals"]["denial_or_sweep"]["observed"], {"not_found": 1})

    def test_later_decisive_branch_overrides_undefined_first_branch(self):
        batch = event_batch(observed_count=1)
        batch["events"][-1]["record_id"] = None
        undefined = {"op": "gt", "args": [{"metric": "unique_objects"}, {"const": 2}]}
        for op, second, expected in (
            ("or", {"op": "gte", "args": [{"metric": "not_found"}, {"const": 1}]}, True),
            ("and", {"op": "lt", "args": [{"metric": "requests"}, {"const": 1}]}, False),
        ):
            with self.subTest(op=op):
                config = deepcopy(legacy_rules())
                for rule in config["rules"].values():
                    rule["enabled"] = False
                config["event_variables"]["unique_objects"] = {
                    "aggregate": "distinct", "field": "record_id"}
                config["event_variables"]["not_found"] = {
                    "aggregate": "count_if", "field": "status", "compare": "eq", "value": 404}
                config["rules"]["decisive"] = {"enabled": True, "alert": True,
                    "when": {"op": op, "args": [undefined, second]}}
                result = run_replay(batch["events"], api_id=API, actor="alice",
                                    normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                                    config=config)
                self.assertEqual((result["status"], result["alert"]), ("ok", expected))
                self.assertEqual(result["signals"]["decisive"]["observed"],
                                 {"not_found": 1} if op == "or" else {"requests": 1})

    def test_undefined_first_branch_without_decisive_later_branch_still_defers(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["event_variables"]["unique_objects"] = {"aggregate": "distinct", "field": "record_id"}
        config["rules"]["unknown_or_false"] = {"enabled": True, "alert": True,
            "when": {"op": "or", "args": [
                {"op": "gt", "args": [{"metric": "unique_objects"}, {"const": 2}]},
                {"op": "lt", "args": [{"metric": "requests"}, {"const": 1}]}]}}
        batch = event_batch(observed_count=1)
        batch["events"][-1]["record_id"] = None
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))

    def test_skipped_limit_branch_does_not_recompute_limit_metric_in_observation(self):
        config = deepcopy(legacy_rules())
        for rule in config["rules"].values():
            rule["enabled"] = False
        config["derived_metrics"]["repeat_factor"] = {"op": "div", "args": [
            {"metric": "requests"}, {"op": "sub", "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]}]}
        config["limits"]["repeat_high"] = {"metric": "repeat_factor", "quantile": .95}
        config["rules"]["any_request"] = {"enabled": True, "alert": True,
            "when": {"op": "or", "args": [
                {"op": "gte", "args": [{"metric": "requests"}, {"const": 1}]},
                {"op": "gt", "args": [{"limit": "repeat_high"}, {"const": 0}]}]}}
        batch = event_batch(observed_count=1)
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))

    def test_normalized_event_fields_can_define_numeric_window_variables(self):
        config = deepcopy(legacy_rules())
        config["event_variables"] = {
            "unique_apis": {"aggregate": "distinct", "field": "api_id"},
            "unique_actors": {"aggregate": "distinct", "field": "actor"},
            "unique_objects": {"aggregate": "distinct", "field": "record_id"},
            "unique_statuses": {"aggregate": "distinct", "field": "status"},
            "elapsed_seconds": {"aggregate": "span_seconds", "field": "timestamp"},
            "not_found_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404},
        }
        config["limits"]["not_found_high"] = {"metric": "not_found_count", "quantile": .95}
        config["rules"]["not_found"] = {"enabled": True, "alert": True, "all": [
            {"metric": "not_found_count", "op": "gt", "limit": "not_found_high"}]}
        batch = event_batch()
        window = aggregate_window(batch["events"], API, "alice", batch["observed_start"], config=config)
        self.assertEqual({k: window[k] for k in config["event_variables"]}, {
            "unique_apis": 1, "unique_actors": 1, "unique_objects": 20,
            "unique_statuses": 2, "elapsed_seconds": 19, "not_found_count": 5})
        result = run_replay(batch["events"], api_id=API, actor="alice",
                            normal_starts=batch["normal_starts"], observed_start=batch["observed_start"],
                            config=config)
        self.assertTrue(result["signals"]["not_found"]["matched"])
        self.assertEqual(result["signals"]["not_found"]["observed"]["not_found_count"], 5)

    def test_loads_legacy_rule_definitions_from_json(self):
        config = legacy_rules()
        self.assertEqual(config["version"], 1)
        self.assertEqual(config["window_seconds"], 300)
        self.assertEqual(config["min_normal_windows"], 8)
        self.assertEqual(config["rules"]["many_objects"]["all"][0],
                         {"metric": "distinct_ids", "op": "gt", "limit": "distinct_ids_high"})
        self.assertTrue(config["rules"]["many_objects"]["alert"])
        self.assertFalse(config["rules"]["burst"]["alert"])

    def test_named_count_variable_accepts_bounded_lookback_and_legacy_shape(self):
        config = deepcopy(legacy_rules())
        config['event_variables']['last_five_minutes'] = {'aggregate': 'count', 'window_seconds': 300}
        config['event_variables']['legacy_count'] = {'aggregate': 'count'}
        self.assertEqual(validate_rules(config), config)
        for invalid in (0, -1, True, 86401, 1.5, '300'):
            with self.subTest(invalid=invalid):
                config['event_variables']['last_five_minutes']['window_seconds'] = invalid
                with self.assertRaises(ValueError):
                    validate_rules(config)

    def test_lookback_variable_cannot_be_calibrated_from_overlapping_normal_windows(self):
        config = deepcopy(legacy_rules())
        config['event_variables']['last_ten_minutes'] = {'aggregate': 'count', 'window_seconds': 600}
        config['limits']['recent_high'] = {'metric': 'last_ten_minutes', 'quantile': .95}
        with self.assertRaisesRegex(ValueError, 'variable window'):
            validate_rules(config)
        del config['limits']['recent_high']
        config['derived_metrics']['adjusted_recent'] = {'op': 'add', 'args': [
            {'metric': 'last_ten_minutes'}, {'const': 1}]}
        config['limits']['recent_high'] = {'metric': 'adjusted_recent', 'quantile': .95}
        with self.assertRaisesRegex(ValueError, 'variable window'):
            validate_rules(config)

    def test_five_minute_observation_can_be_default_without_an_alert_threshold(self):
        config = deepcopy(legacy_rules())
        config['event_variables'] = {'recent_requests': {'aggregate': 'count', 'window_seconds': 300}}
        config['limits'] = {}
        config['rules'] = {}
        self.assertEqual(validate_rules(config), config)
        events = [{'api_id': 'api', 'actor': 'alice', 'timestamp': '2026-01-01T00:04:00+00:00',
                   'status': 200, 'record_id': '1'}]
        observed = aggregate_window(events, 'api', 'alice', '2026-01-01T00:00:00+00:00', config=config)
        self.assertEqual(observed['recent_requests'], 1)
        result = run_replay(events, api_id='api', actor='alice', normal_starts=[],
                            observed_start='2026-01-01T00:00:00+00:00', config=config)
        self.assertEqual((result['status'], result['alert']), ('disabled', None))
        self.assertEqual(result['observed_variables'],
                         {'recent_requests': {'value': 1, 'window_seconds': 300}})

    def test_shipped_defaults_observe_five_minutes_without_inventing_an_alert_threshold(self):
        config = load_rules()
        self.assertEqual(config['window_seconds'], 300)
        self.assertEqual(config['event_variables']['recent_requests'],
                         {'aggregate': 'count', 'window_seconds': 300})
        self.assertEqual(config['event_variables']['recent_errors']['window_seconds'], 300)
        self.assertEqual((config['limits'], config['rules']), ({}, {}))

    def test_rejects_untrusted_expressions_and_unknown_metrics(self):
        for change in ({"op": "eval"}, {"metric": "__class__"}, {"metric": []}):
            config = deepcopy(legacy_rules())
            config["rules"]["many_objects"]["all"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_rules(config)

    def test_rejects_incorrect_types_and_mismatched_limits(self):
        config = deepcopy(legacy_rules())
        config["min_normal_windows"] = True
        with self.assertRaises(ValueError):
            validate_rules(config)
        config = deepcopy(legacy_rules())
        config["rules"]["many_objects"]["all"][0]["limit"] = "requests_high"
        with self.assertRaises(ValueError):
            validate_rules(config)

    def test_reload_picks_up_json_edits(self):
        config = legacy_rules()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            self.assertTrue(load_rules(path)["rules"]["many_objects"]["enabled"])
            config["rules"]["many_objects"]["enabled"] = False
            path.write_text(json.dumps(config), encoding="utf-8")
            self.assertFalse(load_rules(path)["rules"]["many_objects"]["enabled"])

    def test_json_condition_and_enablement_change_the_actual_alert(self):
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 1,
                   "distinct_ratio": .05, "median_gap_seconds": 1}
        base = calibrate(normal_windows(), api_id=API, actor="alice", config=legacy_rules())
        self.assertFalse(evaluate(current, base)["alert"])
        config = deepcopy(legacy_rules())
        config["rules"]["many_objects"]["all"] = [
            {"metric": "requests", "op": "gt", "limit": "requests_high"}]
        changed = calibrate(normal_windows(), api_id=API, actor="alice", config=config)
        self.assertTrue(evaluate(current, changed)["alert"])
        config["rules"]["many_objects"]["enabled"] = False
        disabled = calibrate(normal_windows(), api_id=API, actor="alice", config=config)
        self.assertEqual(evaluate(current, disabled)["status"], "disabled")
        self.assertIsNone(evaluate(current, disabled)["alert"])

    def test_json_minimum_and_quantile_change_calibration(self):
        config = deepcopy(legacy_rules())
        config["min_normal_windows"] = 2
        config["limits"]["distinct_ids_high"]["quantile"] = .5
        profile = calibrate(normal_windows()[:2], api_id=API, actor="alice", config=config)
        self.assertEqual(profile["status"], "ok")
        self.assertEqual(profile["min_windows"], 2)
        self.assertEqual(profile["limits"]["distinct_ids_high"], 1)

    def test_new_json_rule_and_limit_work_without_new_python_code(self):
        config = deepcopy(legacy_rules())
        config["limits"]["requests_mid"] = {"metric": "requests", "quantile": .5}
        config["rules"]["fast_denied"] = {
            "enabled": True, "alert": True, "all": [
                {"metric": "requests", "op": "gt", "limit": "requests_mid"},
                {"metric": "error_ratio", "op": "gt", "limit": "error_ratio_high"}]}
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 1,
                   "distinct_ratio": .05, "median_gap_seconds": 1, "error_ratio": .25}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            profile = calibrate(normal_windows(), api_id=API, actor="alice", config=load_rules(path))
        result = evaluate(current, profile)
        self.assertTrue(result["signals"]["fast_denied"]["matched"])
        self.assertFalse(result["signals"]["many_objects"]["matched"])
        self.assertTrue(result["alert"])

    def test_json_derived_metric_can_drive_a_new_rule(self):
        config = deepcopy(legacy_rules())
        config["derived_metrics"] = {
            "requests_per_object": {"op": "div", "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]}}
        config["limits"]["requests_per_object_high"] = {
            "metric": "requests_per_object", "quantile": .95}
        config["rules"]["dense_reads"] = {"enabled": True, "alert": True, "all": [
            {"metric": "requests_per_object", "op": "gt", "limit": "requests_per_object_high"}]}
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 1,
                   "distinct_ratio": .05, "median_gap_seconds": 1}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            profile = calibrate(normal_windows(), api_id=API, actor="alice", config=load_rules(path))
        result = evaluate(current, profile)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["alert"])
        self.assertTrue(result["signals"]["dense_reads"]["matched"])
        self.assertEqual(result["signals"]["dense_reads"]["observed"]["requests_per_object"], 20)

    def test_invalid_arithmetic_operator_is_rejected_as_config_error(self):
        config = deepcopy(legacy_rules())
        config["derived_metrics"]["bad"] = {"op": [], "args": [
            {"metric": "requests"}, {"metric": "distinct_ids"}]}
        with self.assertRaises(ValueError):
            validate_rules(config)

    def test_chained_derived_metrics_and_constants(self):
        config = deepcopy(legacy_rules())
        config["derived_metrics"] = {
            "per_object": {"op": "div", "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]},
            "adjusted": {"op": "add", "args": [
                {"metric": "per_object"}, {"const": 2}]}}
        config["limits"]["adjusted_high"] = {"metric": "adjusted", "quantile": .95}
        config["rules"]["adjusted_load"] = {"enabled": True, "alert": True, "all": [
            {"metric": "adjusted", "op": "gt", "limit": "adjusted_high"}]}
        profile = calibrate(normal_windows(), api_id=API, actor="alice", config=config)
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 1,
                   "distinct_ratio": .05, "median_gap_seconds": 1}
        self.assertEqual(evaluate(current, profile)["signals"]["adjusted_load"]["observed"]["adjusted"], 22)

    def test_derived_metric_cycles_are_rejected(self):
        config = deepcopy(legacy_rules())
        config["derived_metrics"] = {"first": {"metric": "second"}, "second": {"metric": "first"}}
        with self.assertRaises(ValueError):
            validate_rules(config)

    def test_division_by_zero_does_not_hide_an_independent_alert(self):
        config = deepcopy(legacy_rules())
        config["derived_metrics"]["repeat_factor"] = {"op": "div", "args": [
            {"metric": "requests"}, {"op": "sub", "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]}]}
        config["limits"]["repeat_high"] = {"metric": "repeat_factor", "quantile": .95}
        config["rules"]["repeat"] = {"enabled": True, "alert": True, "all": [
            {"metric": "repeat_factor", "op": "gt", "limit": "repeat_high"}]}
        profile = calibrate(normal_windows(), api_id=API, actor="alice", config=config)
        current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00",
                   "requests": 20, "identified_requests": 20, "distinct_ids": 20,
                   "distinct_ratio": 1, "median_gap_seconds": 1}
        result = evaluate(current, profile)
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertIsNone(result["signals"]["repeat"]["matched"])
        self.assertIs(result["signals"]["many_objects"]["matched"], True)

    def test_undefined_normal_metric_defers_calibration(self):
        config = deepcopy(legacy_rules())
        config["derived_metrics"]["repeat_factor"] = {"op": "div", "args": [
            {"metric": "requests"}, {"op": "sub", "args": [
                {"metric": "requests"}, {"metric": "distinct_ids"}]}]}
        config["limits"]["repeat_high"] = {"metric": "repeat_factor", "quantile": .95}
        config["rules"]["repeat"] = {"enabled": True, "alert": True, "all": [
            {"metric": "repeat_factor", "op": "gt", "limit": "repeat_high"}]}
        windows = normal_windows()
        windows[0] = {**windows[0], "distinct_ids": windows[0]["requests"], "distinct_ratio": 1}
        profile = calibrate(windows, api_id=API, actor="alice", config=config)
        self.assertEqual(profile["status"], "insufficient_baseline")


if __name__ == "__main__":
    unittest.main()
