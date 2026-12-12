"""#234: the operations path computes record_sequential before object numbers are hashed; the raw numbers
of the last 600 seconds stay only in memory between auto-ingest reads."""
import json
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

    def test_memory_keeps_only_the_warm_up_and_numeric_ids(self):
        sequence = []
        normalize([read(0, 3), read(5, "0b9c2f1e-uuid"), read(10, 9)], sequence=sequence)
        self.assertEqual([item["record_id"] for item in sequence], ["3", "9"])  # #246 review: no UUIDs
        normalize([read(700, 20)], sequence=sequence)  # more than 600 s later
        self.assertEqual([item["record_id"] for item in sequence], ["20"])
        self.assertEqual(set(sequence[0]), {"timestamp", "actor", "api_id", "record_id"})

    def test_earlier_rows_keep_their_own_flags(self):
        sequence = []
        first = normalize([read(0, 3), read(10, 4)], sequence=sequence)
        normalize([read(20, 5)], sequence=sequence)
        self.assertEqual([r["record_sequential"] for r in first], [-1, 1])


class QueryObjectTests(unittest.TestCase):
    """#318: the operations path takes query object IDs the same way as collector_events."""

    def cart(self, t, user, path="/api/cart"):
        return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": "GET", "path": path,
                         "query": f"user_id={user}", "status": 200,
                         "request": {"headers": {"authorization": "hmac:john"}}})

    def test_owner_query_key_is_followed(self):
        from ap_eye.screening.ownership import Ownership
        ownership = Ownership({"owners": {"GET /api/cart": {"query": "user_id"}}})
        rows = normalize([self.cart(0, 3), self.cart(10, 4), self.cart(20, 5)], ownership=ownership)
        self.assertEqual([r["record_id"] for r in rows], ["3", "4", "5"])
        self.assertEqual([r["record_sequential"] for r in rows], [-1, 1, 1])
        self.assertIsNone(normalize([self.cart(0, 3)])[0]["record_id"])  # no reviewed rule: no ID

    def test_conditional_self_prefilter_uses_login_linked_query_owner(self):
        from ap_eye.screening.jev import Projection
        from ap_eye.screening.ownership import Ownership
        from ap_eye.screening.prefilter import Prefilter

        login = to_event({
            "time": BASE.isoformat(), "method": "POST", "path": "/api/auth/login", "status": 200,
            "request": {"headers": {}},
            "response": {"headers": {"content-type": "application/json"},
                         "body": {"bytes": 40, "logged": "full",
                                  "content": {"token": "hmac:john", "user": {"id": 5}}}},
        })

        def cart(t, user, token="hmac:john"):
            return to_event({
                "time": (BASE + timedelta(seconds=t)).isoformat(), "method": "GET", "path": "/api/cart",
                "query": f"user_id={user}", "status": 200,
                "request": {"headers": {"authorization": token}},
                "response": {"headers": {"content-type": "application/json"},
                             "body": {"bytes": 20, "logged": "full",
                                      "content": {"items": [{"id": 1}]}}},
            })

        ownership = Ownership({
            "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}},
            "owners": {"GET /api/cart": {"query": "user_id", "owner_only": True}},
        })
        screening = {
            "prefilter": Prefilter({"self_if_owner_matches": ["/api/cart"]}),
            "jev": None, "projection": Projection(b"k" * 32), "users": {}, "history": {},
        }
        result = normalize([login, cart(10, 5), cart(20, 6), cart(30, 7, "hmac:unknown")],
                           ownership=ownership, identity={}, screening=screening, pending_jev={})
        self.assertEqual([(row["owner_is_other"], row["prefilter"]) for row in result],
                         [(0, "public_or_self"), (1, "pass"), (-1, "pass")])

    def test_default_403_rule_counts_query_objects(self):
        """denied_multi_object_403 held such a window (an ID-less 403 could be any object); now it counts them."""
        from ap_eye.analyzers.behavior_rules import aggregate_window, evaluate
        from ap_eye.analyzers.rule_config import load_rules
        from ap_eye.screening.ownership import Ownership
        denied = [to_event({"time": (BASE + timedelta(seconds=i)).isoformat(), "method": "GET",
                            "path": "/api/getNote", "query": f"username=u{i}", "status": 403,
                            "request": {"headers": {"authorization": "hmac:john"}}}) for i in range(5)]
        rules = load_rules()
        for ownership, expected in ((None, "insufficient_data"),
                                    (Ownership({"owners": {"GET /api/getNote": {"query": "username"}}}), "ok")):
            rows = normalize(denied, ownership=ownership)
            window = aggregate_window(rows, rows[0]["api_id"], rows[0]["actor"], BASE.isoformat(), 300, config=rules)
            self.assertEqual(evaluate(window, rules)["status"], expected)
        self.assertEqual(window["denied_distinct_objects"], 5)
        self.assertTrue(evaluate(window, rules)["alert"])

    def test_masked_path_gets_no_query_object(self):
        from ap_eye.screening.ownership import Ownership
        ownership = Ownership({"owners": {"GET /api/cart": {"query": "user_id"}}})
        events = [self.cart(0, 3, path="/unmapped")]
        rows = normalize(events, ownership=ownership, rule_paths=["/api/cart"])
        self.assertIsNone(rows[0]["record_id"])

    def test_literal_unmapped_path_gets_no_query_object(self):
        """#333 review: an owner rule set on the sentinel path itself still gives no query object."""
        from ap_eye.screening.ownership import Ownership
        ownership = Ownership({"owners": {"GET /unmapped": {"query": "user_id"}}})
        rows = normalize([self.cart(0, 3, path="/unmapped")], ownership=ownership, rule_paths=["/unmapped"])
        self.assertIsNone(rows[0]["record_id"])

    def test_raw_query_value_stays_only_in_record_id(self):
        """#333 review: like collector_events, the raw value reaches no other field; callers hash record_id."""
        from ap_eye.screening.ownership import Ownership
        ownership = Ownership({"owners": {"GET /api/getNote": {"query": "username"}}})
        secret = "alice-raw-name"
        event = to_event({"time": BASE.isoformat(), "method": "GET", "path": "/api/getNote",
                          "query": f"username={secret}", "status": 200,
                          "request": {"headers": {"authorization": "hmac:john"}}})
        projected, sequence = [], []
        rows = normalize([event], ownership=ownership, projected=projected, sequence=sequence)
        self.assertEqual(rows[0]["record_id"], secret)
        self.assertNotIn(secret, json.dumps({k: v for k, v in rows[0].items() if k != "record_id"}))
        self.assertNotIn(secret, json.dumps(projected))
        self.assertEqual(sequence, [])  # memory keeps numeric IDs only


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
