"""Cloudflare-inspired candidate: the object ID of an opted-in route also appears in the query.

Cloudflare API Shield BOLA detection looks for the same object identifier in an expected path
parameter and an unexpected query parameter with a different value in a response below 400
(https://developers.cloudflare.com/api-shield/security/bola-vulnerability-detection/).

Here this is a *candidate*, disabled by default, applicable only to routes an operator lists
explicitly, and it only ever stores a derived tri-state flag (1 conflict, 0 checked and clear,
-1 unknown). It is a traffic signal, not a BOLA verdict, and 403/404 handling is unchanged.
"""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from ap_eye.analyzers import DEFAULT_ANALYZER, build_event_input, run_analyzer
from ap_eye.analyzers.behavior_rules import aggregate_window, run_replay
from ap_eye.analyzers.contract import EVENT_KEYS, validate_input
from ap_eye.analyzers.path_query_conflict import FIELD, conflict_flag, load_routes, validate_routes
from ap_eye.analyzers.rule_config import load_rules, validate_rules
from ap_eye.collector.gateway import to_event
from ap_eye.screening.features import collector_events

API = "GET /users/{userId}"
NESTED = "GET /orgs/{orgId}/users/{userId}"
START = "2026-10-01T00:00:00+00:00"
RULE = "path_query_object_conflict"
VARIABLE = "path_query_conflict_requests"
SECRET = "obj-raw-7731"


def routes(*entries):
    return validate_routes({"version": 1, "routes": [{"api_id": a, "param": p} for a, p in entries]})


ROUTES = routes((API, "userId"), (NESTED, "userId"))


def flag(path, query, status=200, api=API, table=ROUTES):
    return conflict_flag(api, path, query, status, table)


class FlagTests(unittest.TestCase):
    def test_equal_values_are_clear_and_different_values_conflict(self):
        self.assertEqual(flag("/users/7", "userId=7"), 0)
        self.assertEqual(flag("/users/7", "userId=8"), 1)
        self.assertEqual(flag("/users/abc", "userId=abd"), 1)

    def test_no_query_or_other_parameters_are_clear(self):
        for query in ("", "page=2", "id=8", "UserId=8", "userId[]=8", "user_id=8", "xuserId=8"):
            self.assertEqual(flag("/users/7", query), 0, query)

    def test_status_below_400_only(self):
        self.assertEqual(flag("/users/7", "userId=8", 399), 1)
        self.assertEqual(flag("/users/7", "userId=8", 100), 1)
        for status in (400, 403, 404, 500):
            self.assertEqual(flag("/users/7", "userId=8", status), 0, status)

    def test_missing_or_invalid_status_is_unknown(self):
        for status in (None, "200", True, 99, 600, 200.0):
            self.assertEqual(flag("/users/7", "userId=8", status), -1, repr(status))

    def test_missing_query_capture_is_unknown_not_clear(self):
        self.assertEqual(flag("/users/7", None), -1)
        self.assertEqual(flag("/users/7", 3), -1)
        self.assertEqual(flag("/users/7", b"userId=8"), -1)

    def test_unsupported_route_is_not_applicable(self):
        self.assertIsNone(flag("/items/7", "itemId=8", api="GET /items/{itemId}"))
        self.assertIsNone(flag("/users/7", "userId=8", api="POST /users/{userId}"))
        self.assertIsNone(flag("/users/7", "userId=8", table={}))

    def test_nested_resource_compares_only_the_named_variable(self):
        self.assertEqual(flag("/orgs/5/users/7", "userId=7", api=NESTED), 0)
        self.assertEqual(flag("/orgs/5/users/7", "userId=5", api=NESTED), 1)  # not the org segment
        self.assertEqual(flag("/orgs/5/users/7", "orgId=9", api=NESTED), 0)
        self.assertEqual(flag("/orgs/5/users", "userId=7", api=NESTED), -1)  # cannot align segments

    def test_repeated_query_key(self):
        self.assertEqual(flag("/users/7", "userId=7&userId=7"), 0)
        self.assertEqual(flag("/users/7", "userId=8&userId=9"), 1)  # every candidate differs
        self.assertEqual(flag("/users/7", "userId=7&userId=8"), -1)  # which one the app uses is unknown
        self.assertEqual(flag("/users/7", "userId=8&userId=%zz"), -1)

    def test_empty_value_or_bare_key_is_unknown(self):
        for query in ("userId=", "userId", "a=1&userId=&b=2"):
            self.assertEqual(flag("/users/7", query), -1, query)

    def test_malformed_percent_decoding(self):
        for query in ("userId=%zz", "userId=%", "userId=%4", "userId=%ff", "userId=%c3", "user%zzId=8", "%ff=1"):
            self.assertEqual(flag("/users/7", query), -1, query)
        self.assertEqual(flag("/users/7", "other=%zz&page=1"), 0)  # unrelated malformed pair
        self.assertEqual(flag("/users/%zz", "userId=7"), -1)
        self.assertEqual(flag("/users/%ff", "userId=7"), -1)

    def test_percent_encoded_names_and_values_are_decoded_once(self):
        self.assertEqual(flag("/users/7", "%75serId=8"), 1)
        self.assertEqual(flag("/users/7", "userId=%37"), 0)
        self.assertEqual(flag("/users/%37", "userId=7"), 0)
        self.assertEqual(flag("/users/7", "userId=%2537"), -1)  # literal "%37": a double-decoding app reads 7

    def test_numeric_encodings_are_ambiguous_not_conflicts_or_clears(self):
        for value in ("007", "7.0", "%2B7", "0x7", "7e0", "%EF%BC%97", "%0A7", "7%20", "+7", "٧"):
            self.assertEqual(flag("/users/7", f"userId={value}"), -1, value)
        self.assertEqual(flag("/users/10", "userId=1e1"), -1)
        self.assertEqual(flag("/users/7", "userId=9"), 1)
        self.assertEqual(flag("/users/007", "userId=7"), -1)

    def test_case_variants_of_the_same_token_are_ambiguous(self):
        a, b = "0F8FAD5B-D9CB-469F-A165-70867728950E", "0f8fad5b-d9cb-469f-a165-70867728950e"
        self.assertEqual(flag(f"/users/{a}", f"userId={b}"), -1)
        self.assertEqual(flag(f"/users/{a}", f"userId={a}"), 0)
        self.assertEqual(flag(f"/users/{a}", "userId=0f8fad5b-d9cb-469f-a165-70867728950f"), 1)

    def test_server_masked_value_is_unknown(self):
        for value in ("***", "hmac:0123456789abcdef"):
            self.assertEqual(flag("/users/7", f"userId={value}"), -1, value)

    def test_semicolon_separator_that_hides_the_name_is_unknown(self):
        self.assertEqual(flag("/users/7", "a=1;userId=8"), -1)
        self.assertEqual(flag("/users/7", "a=1;b=2"), 0)


class RouteConfigTests(unittest.TestCase):
    def doc(self, *entries, **extra):
        return {"version": 1, "routes": list(entries), **extra}

    def test_shipped_default_has_no_routes(self):
        self.assertEqual(load_routes(), {})

    def test_valid_routes(self):
        table = validate_routes(self.doc({"api_id": NESTED, "param": "userId"}))
        self.assertEqual(table, {NESTED: "userId"})

    def test_rejects_ambiguous_generic_or_unmatched_parameters(self):
        for entry in (
            {"api_id": API, "param": "id"}, {"api_id": "GET /u/{id}", "param": "id"},
            {"api_id": "GET /u/{ID}", "param": "ID"},
            {"api_id": API, "param": "UserId"},  # exact name only
            {"api_id": API, "param": "orgId"},  # not a variable of the template
            {"api_id": "GET /a/{x}/b/{x}", "param": "x"},  # two variables with that name
            {"api_id": "GET /files/{name}.json", "param": "name"},  # variable is not a whole segment
            {"api_id": "GET /users/7", "param": "userId"},  # no template variable
            {"api_id": "users/{userId}", "param": "userId"}, {"api_id": "get /users/{userId}", "param": "userId"},
            {"api_id": API}, {"param": "userId"}, {"api_id": API, "param": ""},
            {"api_id": API, "param": "userId", "extra": 1}, {"api_id": 1, "param": "userId"},
            {"api_id": API, "param": ["userId"]},
        ):
            with self.assertRaises(ValueError, msg=repr(entry)):
                validate_routes(self.doc(entry))

    def test_rejects_bad_documents(self):
        good = {"api_id": API, "param": "userId"}
        for bad in ({}, {"version": 2, "routes": []}, {"version": 1}, {"version": 1, "routes": {}},
                    {"version": 1, "routes": [], "x": 1}, self.doc(good, good), [], None,
                    self.doc(*[{"api_id": f"GET /r{i}/{{userId}}", "param": "userId"} for i in range(257)])):
            with self.assertRaises(ValueError, msg=repr(bad)[:60]):
                validate_routes(bad)

    def test_invalid_file_disables_the_candidate_instead_of_breaking_ingestion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "routes.json")
            path.write_text('{"version": 1, "routes": [{"api_id": "GET /u/{id}", "param": "id"}]}')
            with self.assertLogs("ap_eye.analyzers.path_query_conflict", "WARNING"):
                self.assertEqual(load_routes(path), {})
            path.write_text(json.dumps(self.doc({"api_id": API, "param": "userId"})))
            self.assertEqual(load_routes(path), {API: "userId"})


def row(second, flag_value="absent", *, actor="alice", api_id=API, status=200, record_id="p1"):
    item = {"timestamp": f"2026-10-01T00:{second // 60:02}:{second % 60:02}+00:00", "api_id": api_id,
            "actor": actor, "record_id": record_id, "status": status}
    if flag_value != "absent":
        item[FIELD] = flag_value
    return item


CANDIDATE = pathlib.Path(__file__).parents[1] / "analyzers" / "candidates" / "path_query_object_conflict.rules.json"


def candidate_config(enabled=False):
    config = load_rules(CANDIDATE)
    config["rules"][RULE]["enabled"] = enabled
    return validate_rules(config)


def enabled_config():
    return candidate_config(True)


class ShippedCandidateTests(unittest.TestCase):
    def test_shipped_defaults_do_not_contain_the_candidate(self):
        shipped = load_rules()
        self.assertEqual(list(shipped["rules"]), ["denied_multi_object_403"])
        self.assertNotIn(VARIABLE, shipped["event_variables"])
        self.assertNotIn("path_query", (pathlib.Path(CANDIDATE).parents[1] / "rules.json").read_text())

    def test_candidate_template_is_the_shipped_defaults_plus_one_disabled_rule(self):
        config, shipped = load_rules(CANDIDATE), load_rules()
        self.assertEqual(config["rules"]["denied_multi_object_403"], shipped["rules"]["denied_multi_object_403"])
        self.assertEqual({k: v for k, v in config["event_variables"].items() if k != VARIABLE},
                         shipped["event_variables"])
        self.assertEqual(list(config["rules"]), ["denied_multi_object_403", RULE])
        self.assertEqual(config["window_seconds"], shipped["window_seconds"])
        rule = config["rules"][RULE]
        self.assertEqual((rule["enabled"], rule["alert"]), (False, True))
        self.assertEqual(rule["all"], [{"metric": VARIABLE, "op": "gte", "value": 1}])
        self.assertEqual(config["event_variables"][VARIABLE], {
            "aggregate": "count_if", "field": FIELD, "compare": "eq", "value": 1})
        text = rule["description"].lower()
        for word in ("uncalibrated", "disabled", "not an authorization verdict"):
            self.assertIn(word, text)

    def test_field_is_part_of_the_event_contract(self):
        self.assertIn(FIELD, EVENT_KEYS)
        event = row(1, 1)
        validate_input(build_event_input([event], api_id=API, actor="alice", observed_start=START))
        for bad in (2, -2, True, "1", 1.0):
            with self.assertRaises(ValueError, msg=repr(bad)):
                validate_input(build_event_input([row(1, bad)], api_id=API, actor="alice", observed_start=START))
        validate_input(build_event_input([row(1, None)], api_id=API, actor="alice", observed_start=START))

    def test_contract_still_rejects_unknown_event_fields(self):
        data = build_event_input([row(1)], api_id=API, actor="alice", observed_start=START)
        data["events"][0]["query"] = "userId=8"
        with self.assertRaises(ValueError):
            validate_input(data)


class RuleBehaviourTests(unittest.TestCase):
    def replay(self, events, config=None):
        return run_replay(events, api_id=API, actor="alice", observed_start=START, config=config,
                          path_query_routes=ROUTES)

    def test_unconfigured_or_disabled_candidate_never_holds_or_alerts_even_with_unknown_events(self):
        for events in ([row(1, 1)], [row(1, -1)], [row(1, 0), row(2, -1)]):
            result = self.replay(events)  # shipped config has no candidate at all
            self.assertEqual((result["status"], result["alert"]), ("ok", False), events)
            self.assertNotIn(RULE, result["signals"])
            result = self.replay(events, candidate_config(False))  # present but disabled
            self.assertEqual((result["status"], result["alert"]), ("ok", False), events)
            self.assertIs(result["signals"][RULE]["matched"], False)

    def test_enabled_conflict_alerts_with_counts_only(self):
        result = self.replay([row(1, 1, record_id=SECRET), row(2, 0), row(3, 0)], enabled_config())
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertIs(result["signals"][RULE]["matched"], True)
        self.assertEqual(result["signals"][RULE]["observed"], {VARIABLE: 1})
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertIn("not an authorization verdict", result["meaning"])

    def test_enabled_clear_window_is_clear(self):
        result = self.replay([row(1, 0), row(2, 0)], enabled_config())
        self.assertEqual((result["status"], result["alert"]), ("ok", False))
        self.assertIs(result["signals"][RULE]["matched"], False)

    def test_enabled_unknown_without_a_conflict_is_insufficient_not_clear(self):
        result = self.replay([row(1, 0), row(2, -1)], enabled_config())
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))
        self.assertIsNone(result["signals"][RULE]["matched"])

    def test_a_conflict_is_not_hidden_by_an_unknown_event(self):
        result = self.replay([row(1, -1), row(2, 1)], enabled_config())
        self.assertEqual((result["status"], result["alert"]), ("ok", True))

    def test_unsupported_route_events_are_not_applicable_and_do_not_hold(self):
        events = [row(1), row(2)]  # no flag: the route is not opted in
        result = run_replay(events, api_id=API, actor="alice", observed_start=START,
                            config=enabled_config(), path_query_routes={})
        self.assertEqual((result["status"], result["alert"]), ("ok", False))
        window = aggregate_window(events, API, "alice", START, config=enabled_config(), path_query_routes={})
        self.assertEqual(window[VARIABLE], 0)

    def test_403_and_404_do_not_feed_the_candidate_and_the_active_rule_is_unchanged(self):
        denied = [row(i, 0, status=403, record_id=f"o{i}") for i in range(5)]
        result = self.replay(denied, enabled_config())
        self.assertEqual((result["status"], result["alert"]), ("ok", True))
        self.assertIs(result["signals"]["denied_multi_object_403"]["matched"], True)
        self.assertIs(result["signals"][RULE]["matched"], False)
        renamed = [row(i, 0, status=404, record_id=f"o{i}") for i in range(30)]
        self.assertEqual(self.replay(renamed, enabled_config())["alert"], False)

    def test_other_actor_and_api_flags_are_not_pooled(self):
        events = [row(1, 1, actor="bob"), row(2, 1, api_id="GET /else"), row(3, 0)]
        self.assertIs(self.replay(events, enabled_config())["signals"][RULE]["matched"], False)


class RouteSnapshotTests(unittest.TestCase):
    """Old normalized events meet the *current* route opt-in (env-file configured, no kwargs)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name, "routes.json")
        patcher = mock.patch.dict("os.environ", {"AP_EYE_PATH_QUERY_ROUTES": str(self.path)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def configure(self, *entries):
        self.path.write_text(json.dumps({"version": 1, "routes": [
            {"api_id": a, "param": p} for a, p in entries]}))

    def replay(self, events):
        return run_replay(events, api_id=API, actor="alice", observed_start=START, config=enabled_config())

    def test_opted_in_route_with_old_event_lacking_the_field_is_insufficient_not_clear(self):
        self.configure((API, "userId"))
        result = self.replay([row(1), row(2)])
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))
        self.assertIsNone(result["signals"][RULE]["matched"])

    def test_opted_in_route_old_event_plus_stored_conflict_still_alerts(self):
        self.configure((API, "userId"))
        result = self.replay([row(1), row(2, 1)])
        self.assertEqual((result["status"], result["alert"]), ("ok", True))

    def test_opted_in_route_with_every_event_decided_is_clear(self):
        self.configure((API, "userId"))
        result = self.replay([row(1, 0), row(2, 0)])
        self.assertEqual((result["status"], result["alert"]), ("ok", False))

    def test_unconfigured_route_missing_field_is_not_applicable(self):
        self.configure()
        result = self.replay([row(1), row(2)])
        self.assertEqual((result["status"], result["alert"]), ("ok", False))
        self.assertIs(result["signals"][RULE]["matched"], False)

    def test_opt_out_ignores_an_old_stored_positive_flag(self):
        self.configure()
        result = self.replay([row(1, 1), row(2, 0)])
        self.assertEqual((result["status"], result["alert"]), ("ok", False))
        self.assertEqual(result["signals"][RULE]["observed"], {VARIABLE: 0})

    def test_opt_out_ignores_an_old_unknown_flag_instead_of_holding(self):
        self.configure()
        result = self.replay([row(1, -1)])
        self.assertEqual((result["status"], result["alert"]), ("ok", False))

    def test_other_api_opt_in_does_not_affect_this_api(self):
        self.configure(("GET /else/{userId}", "userId"))
        self.assertEqual(self.replay([row(1)])["alert"], False)

    def test_explicit_snapshot_wins_over_the_current_file(self):
        self.configure()
        result = run_replay([row(1)], api_id=API, actor="alice", observed_start=START,
                            config=enabled_config(), path_query_routes=ROUTES)
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))
        self.configure((API, "userId"))
        result = run_replay([row(1, 1)], api_id=API, actor="alice", observed_start=START,
                            config=enabled_config(), path_query_routes={})
        self.assertEqual((result["status"], result["alert"]), ("ok", False))


class RealCollectorPathTests(unittest.TestCase):
    """gateway log line -> to_event -> normalizer -> analyzer contract -> rules."""

    KEY = b"unit-test-pseudonym-key-0123456789"

    def log(self, path, query, status=200, *, with_query=True):
        record = {"time": "2026-10-01T00:00:10Z", "method": "GET", "path": path, "status": status,
                  "request": {"headers": {"authorization": "Bearer actor-one-token"}}}
        if with_query:
            record["query"] = query
        return record

    def rows(self, *records, table=ROUTES):
        templates = []
        from ap_eye.inventory.traffic import spec_templates
        templates = spec_templates([{"method": "GET", "path": "/users/{userId}"}])
        return collector_events([to_event(r) for r in records], pseudonym_key=self.KEY,
                                templates=templates, path_query_routes=table)

    def test_flag_flows_through_and_no_raw_value_is_stored(self):
        rows = self.rows(self.log("/users/obj-aaa-111", "userId=obj-bbb-222"),
                         self.log("/users/obj-aaa-111", "userId=obj-aaa-111"),
                         self.log("/users/obj-aaa-111", "", with_query=True),
                         self.log("/users/obj-aaa-111", None, with_query=False))
        self.assertEqual([item[FIELD] for item in rows], [1, 0, 0, -1])
        dumped = json.dumps(rows)
        for raw in ("obj-aaa-111", "obj-bbb-222", "userId=", "\"query\""):
            self.assertNotIn(raw, dumped)
        self.assertEqual({item["api_id"] for item in rows}, {API})

    def test_unconfigured_routes_get_no_field_at_all(self):
        rows = self.rows(self.log("/users/7", "userId=8"), table={})
        self.assertNotIn(FIELD, rows[0])

    def test_missing_query_stays_unknown_in_security_features_not_false(self):
        from ap_eye.analyzers.security_features import filter_event
        features = lambda record: filter_event(to_event(record))["features"]["has_query"]
        self.assertIsNone(features(self.log("/users/7", None, with_query=False)))
        self.assertIs(features(self.log("/users/7", "")), False)
        self.assertIs(features(self.log("/users/7", "a=1")), True)

    def test_gateway_keeps_a_missing_query_distinct_from_an_empty_one(self):
        self.assertIsNone(to_event(self.log("/users/7", None, with_query=False))["query"])
        self.assertEqual(to_event(self.log("/users/7", ""))["query"], "")

    def test_analyzer_contract_accepts_the_normalized_rows_and_rule_alerts_when_enabled(self):
        rows = self.rows(self.log("/users/7", "userId=8"))
        for item in rows:
            item["actor"] = "alice"
        data = build_event_input(rows, api_id=API, actor="alice", observed_start="2026-10-01T00:00:00Z")
        validate_input(data)
        self.assertEqual(data["events"][0][FIELD], 1)
        self.assertNotIn('"query"', json.dumps(data))
        shipped = run_analyzer(DEFAULT_ANALYZER, data)
        self.assertEqual(shipped["status"], "ok")
        self.assertFalse(shipped["anomalous"])
        result = run_replay(data["events"], api_id=API, actor="alice", observed_start="2026-10-01T00:00:00Z",
                            config=enabled_config(), path_query_routes=ROUTES)
        self.assertIs(result["signals"][RULE]["matched"], True)
        self.assertEqual(result["signals"][RULE]["observed"], {VARIABLE: 1})

    def test_operations_normalizer_adds_the_same_flag_without_raw_values(self):
        from ap_eye.ops import operations
        row = {"method": "GET", "path": "/users/obj-aaa-111", "query": "userId=obj-bbb-222", "status": 200,
               "time": "2026-10-01T00:00:10Z", "actor": "token-a", "client_ip": "", "user_agent": ""}
        apis = [{"method": "GET", "path": "/users/{userId}", "sources": ["openapi"]}]
        with mock.patch.object(operations, "list_apis", return_value=apis), \
                mock.patch.object(operations, "load_path_query_routes", return_value=ROUTES):
            safe, anonymous = operations.normalize_events(object(), [row, {**row, "query": None}])
        self.assertEqual((anonymous, [item[FIELD] for item in safe]), (0, [1, -1]))
        self.assertNotIn("obj-bbb-222", json.dumps(safe))
        self.assertNotIn("query", set(safe[0]))
        with mock.patch.object(operations, "list_apis", return_value=apis), \
                mock.patch.object(operations, "load_path_query_routes", return_value={}):
            self.assertNotIn(FIELD, operations.normalize_events(object(), [row])[0][0])

    def test_live_analysis_keeps_the_field_for_rules(self):
        from ap_eye.ops import live_analysis
        stored = {**row(1, 1), "ip": "x", "ip_kind": "private", "ua": "", "ua_kind": "unknown"}
        self.assertEqual(live_analysis._core(stored)[FIELD], 1)
        self.assertNotIn("ip", live_analysis._core(stored))

    def test_events_stored_before_the_field_existed_still_match_after_it_is_added(self):
        from ap_eye.ops import live_analysis
        old = {**row(1), "ip": "x", "ip_kind": "private", "ua": "", "ua_kind": "unknown"}
        new = {**old, FIELD: 0}
        start = live_analysis.retained_input_start(
            "2026-09-30T00:00:00+00:00", [new], {"events": [old], "min_valid_start": None})
        self.assertEqual(start, live_analysis.retained_input_start(
            "2026-09-30T00:00:00+00:00", [old], {"events": [old], "min_valid_start": None}))

    def test_events_read_again_after_the_route_is_opted_out_do_not_look_lost(self):
        from ap_eye.ops import live_analysis
        old = {**row(1, 0), "ip": "x", "ip_kind": "private", "ua": "", "ua_kind": "unknown"}
        new = {key: value for key, value in old.items() if key != FIELD}
        first = "2026-09-30T00:00:00+00:00"
        self.assertEqual(live_analysis.retained_input_start(first, [new], {"events": [old], "min_valid_start": None}),
                         live_analysis.retained_input_start(first, [old], {"events": [old], "min_valid_start": None}))

    def test_a_really_lost_event_still_advances_the_boundary_when_the_flag_presence_differs(self):
        from ap_eye.ops import live_analysis
        old = [{**row(s, 0), "ip": "x", "ip_kind": "private", "ua": "", "ua_kind": "unknown"} for s in (1, 2)]
        new = [{k: v for k, v in old[1].items() if k != FIELD}]
        first = "2026-09-30T00:00:00+00:00"
        kept = live_analysis.retained_input_start(first, new, {"events": old, "min_valid_start": None})
        self.assertGreater(kept, live_analysis.retained_input_start(first, [], {"events": [], "min_valid_start": None}))


if __name__ == "__main__":
    unittest.main()
