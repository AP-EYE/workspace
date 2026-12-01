"""#232: per-request features use only the past, keep every key, and never copy raw values."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from ap_eye.collector.gateway import to_event
from ap_eye.screening.features import collector_events, window
from ap_eye.screening.request_features import FEATURES, REQUEST_WARMUP_SECONDS, request_rows, validate_row

BASE = datetime(2026, 11, 23, tzinfo=timezone.utc)
KEY = b"test-key-1234567890"


def record(t, number, *, actor="hmac:alice", status=200, path="/api/memos/{}", ua_kind="browser", rid=None,
           duration_ms=0):
    """`t` is when the response completed (the gateway `time`); the request arrived duration_ms earlier."""
    body = {"bytes": 50, "logged": "full", "content": {"id": number}} if status == 200 else {"bytes": 300, "logged": "skipped"}
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": "GET", "duration_ms": duration_ms,
                     "path": path.format(number), "status": status, "request_id": rid or f"req-{t}",
                     "client": {"ip": "hmac:ip-1", "ip_kind": "private", "ua": "hmac:ua-1", "ua_kind": ua_kind},
                     "request": {"headers": {"authorization": actor} if actor else {}},
                     "response": {"headers": {"content-type": "application/json"}, "body": body}})


def rows(records):
    return request_rows(collector_events(records, pseudonym_key=KEY))


class RequestFeatureTests(unittest.TestCase):
    def test_single_read_is_scorable_where_a_window_is_not(self):
        """#232: one read of someone else's object. The window lacks gap features; the row is complete."""
        only = rows([record(10, 734101)])[0]
        validate_row(only)
        self.assertEqual(only["values"]["recent_requests"], 0)
        self.assertEqual(only["values"]["object_seen_before"], 0)
        self.assertEqual(only["values"]["response_objects"], 1)
        self.assertEqual(set(only["missing"]), {"seconds_since_previous", "sequential", "owner_is_other"})
        self.assertEqual(only["missing"]["owner_is_other"], "not_configured")  # no ownership configuration
        events = collector_events([record(10, 734101)], pseudonym_key=KEY)
        win = window(events, api_id=events[0]["api_id"], actor=events[0]["actor"], start=BASE.isoformat(),
                     seconds=300, coverage_start=BASE.isoformat(), coverage_end=(BASE + timedelta(seconds=300)).isoformat())
        self.assertEqual(win["values"]["median_gap_seconds"], -1)

    def test_only_earlier_requests_are_used(self):
        """Adding later requests must not change an earlier row (no future leakage)."""
        early = rows([record(0, 1), record(10, 2)])
        with_future = rows([record(0, 1), record(10, 2), record(20, 3, status=403), record(30, 2)])
        self.assertEqual(early[1]["values"], with_future[1]["values"])
        self.assertEqual(with_future[2]["values"]["recent_denied"], 0)  # its own 403 is not history
        self.assertEqual(with_future[2]["values"]["response_denied"], 1)
        self.assertEqual(with_future[3]["values"]["recent_denied"], 1)
        self.assertEqual(with_future[3]["values"]["object_seen_before"], 1)

    def test_history_counts_inside_the_lookback(self):
        result = rows([record(0, 1), record(5, 2, status=404), record(9, 2), record(400, 3)])
        self.assertEqual([r["values"]["recent_requests"] for r in result], [0, 1, 2, 0])  # 400 s: forgotten
        self.assertEqual(result[2]["values"]["recent_distinct_objects"], 2)
        self.assertEqual(result[2]["values"]["recent_not_found"], 1)
        self.assertEqual(result[2]["values"]["seconds_since_previous"], 4)
        self.assertEqual(result[3]["values"]["seconds_since_previous"], -1)

    def test_rows_point_to_their_own_request(self):
        """#232: a score must be traceable to the request that caused it."""
        result = rows([record(0, 1, rid="abc"), record(1, 2, rid="def", status=403)])
        self.assertEqual([r["request_id"] for r in result], ["abc", "def"])
        self.assertEqual([r["values"]["response_denied"] for r in result], [0, 1])

    def test_sequential_and_user_agent_come_from_the_shared_projection(self):
        result = rows([record(0, 10), record(1, 11, ua_kind="tool"), record(2, 12), record(3, 13)])
        self.assertEqual([r["values"]["sequential"] for r in result], [-1, 1, 1, 1])
        self.assertEqual([r["values"]["ua_automation"] for r in result], [0, 1, 0, 0])

    def test_anonymous_and_unknown_values_are_minus_one_with_reasons(self):
        anonymous = rows([record(0, 1, actor=None)])[0]
        validate_row(anonymous)
        self.assertEqual({name: anonymous["values"][name] for name in ("recent_requests", "object_seen_before")},
                         {"recent_requests": -1, "object_seen_before": -1})
        self.assertEqual(anonymous["missing"]["recent_requests"], "anonymous")
        self.assertEqual(anonymous["actor"], "")
        unknown_kind = rows([record(0, 1, ua_kind="robot")])[0]
        self.assertEqual((unknown_kind["values"]["ua_automation"], unknown_kind["missing"]["ua_automation"]),
                         (-1, "origin_kind_unknown"))

    def test_error_responses_received_nothing(self):
        result = rows([record(0, 1, status=404)])[0]
        self.assertEqual((result["values"]["response_bytes"], result["values"]["response_objects"]), (0, 0))

    def test_every_key_present_no_null_no_raw_values(self):
        result = rows([record(0, 734101), record(1, 734102, status=403), record(2, 5, actor=None)])
        for row in result:
            validate_row(row)
            self.assertEqual(list(row["values"]), list(FEATURES))
        dumped = json.dumps(result)
        for raw in ("734101", "hmac:alice", "hmac:ip-1", "hmac:ua-1"):
            self.assertNotIn(raw, dumped)
        self.assertNotIn("null", dumped)

    def test_same_rows_however_the_log_is_split(self):
        """Rows match the whole log when a batch starts REQUEST_WARMUP_SECONDS before the scored request."""
        log = [record(0, 2), record(250, 4), record(500, 6), record(700, 7, status=404), record(900, 8)]
        whole = rows(log)
        start = 900 - REQUEST_WARMUP_SECONDS  # 300 s: the 0 s request is not needed
        later = rows([r for r, t in zip(log, (0, 250, 500, 700, 900)) if t >= start])
        self.assertEqual(whole[-1]["values"], later[-1]["values"])


class ArrivalTimeTests(unittest.TestCase):
    """#260 review: the gateway `time` is when the response completed, so history follows arrival."""

    def test_a_response_completed_after_this_arrival_is_not_history(self):
        """The review case: A completes at 0 s with 403; B completes at 1 s but arrived at -4 s (5000 ms)."""
        a, b = rows([record(0, 1, status=403, duration_ms=10), record(1, 2, duration_ms=5000)])
        self.assertEqual((b["values"]["recent_requests"], b["values"]["recent_denied"]), (0, 0))  # A not there yet
        self.assertEqual(b["missing"]["seconds_since_previous"], "no_recent_request")
        # A arrived at -0.01 s, after B arrived, while B was still in progress: B is a request, not yet an answer.
        self.assertEqual((a["values"]["recent_requests"], a["values"]["recent_denied"]), (1, 0))
        self.assertEqual(a["values"]["seconds_since_previous"], 3.99)
        self.assertEqual(a["values"]["object_seen_before"], 0)

    def test_a_denial_counts_once_its_response_has_completed(self):
        slow = record(3, 1, status=403, duration_ms=3000)  # arrived at 0 s, denied at 3 s
        during, after = rows([record(1, 2), slow, record(5, 3)])[0::2]
        self.assertEqual((during["values"]["recent_requests"], during["values"]["recent_denied"]), (1, 0))
        self.assertEqual((after["values"]["recent_requests"], after["values"]["recent_denied"]), (2, 1))

    def test_lookback_and_gap_follow_arrival(self):
        result = rows([record(0, 1), record(310, 2, duration_ms=20_000)])  # arrived at 290 s: inside 300 s
        self.assertEqual(result[1]["values"]["recent_requests"], 1)
        self.assertEqual(result[1]["values"]["seconds_since_previous"], 290)

    def test_unknown_duration_has_no_history_and_never_leaks_into_others(self):
        unknown = record(2, 1, status=403, duration_ms=None)
        first, second = rows([unknown, record(3, 2, duration_ms=2500)])  # the second arrived at 0.5 s
        self.assertEqual({first["values"][name] for name in ("recent_requests", "recent_denied", "object_seen_before")},
                         {-1})
        self.assertEqual(first["missing"]["recent_requests"], "arrival_unknown")
        validate_row(first)
        # The unknown one may have arrived any time up to 2 s; it is placed at 2 s, after the second arrived.
        self.assertEqual((second["values"]["recent_requests"], second["values"]["recent_denied"]), (0, 0))

    def test_rows_keep_the_input_order(self):
        result = rows([record(0, 1, rid="a", duration_ms=10), record(1, 2, rid="b", duration_ms=5000)])
        self.assertEqual([r["request_id"] for r in result], ["a", "b"])


class ValidateRowTests(unittest.TestCase):
    """#260 review: counts are whole numbers and flags are 0 or 1."""

    def test_fractional_counts_and_other_flags_are_rejected(self):
        good = rows([record(0, 1), record(1, 2)])[1]
        validate_row(good)
        for name, value in (("recent_requests", 1.5), ("response_objects", 0.5), ("object_seen_before", 2),
                            ("owner_is_other", 0.5), ("sequential", 3)):
            row = json.loads(json.dumps(good))
            row["values"][name] = value
            with self.assertRaises(ValueError, msg=name):
                validate_row(row)

    def test_fractional_gap_is_allowed(self):
        row = rows([record(0, 1), record(1, 2, duration_ms=500)])[1]
        self.assertEqual(row["values"]["seconds_since_previous"], 0.5)
        validate_row(row)


# VulnShop (sr33jih/vulnshop): POST /api/auth/login -> {"token", "user": {"id"}}; GET /api/users/:id -> {"user"}
OWNERSHIP = {"owners": {"GET /api/users/{id}": {"owner": "/user/id"}},
             "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}


def vulnshop(t, method, path, *, token=None, body=None, status=200):
    response = {"headers": {"content-type": "application/json"}, "body": {"bytes": 80, "logged": "full"}}
    if body is not None:
        response["body"]["content"] = body
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path,
                     "status": status, "request_id": f"req-{t}", "duration_ms": 0,
                     "request": {"headers": {"authorization": token} if token else {}}, "response": response})


def login(t, token, user):  # the login request itself has no Authorization header
    return vulnshop(t, "POST", "/api/auth/login", body={"token": token, "user": {"id": user, "email": f"u{user}@x.test"}})


def profile(t, token, user, status=200):
    return vulnshop(t, "GET", f"/api/users/{user}", token=token, status=status,
                    body={"user": {"id": user, "email": f"u{user}@x.test"}} if status == 200 else None)


def owner_rows(records):
    return request_rows(collector_events(records, pseudonym_key=KEY, ownership=OWNERSHIP))


class OwnerFeatureTests(unittest.TestCase):
    """request-features/2: the row of a single read of another user's object says so (#233)."""

    def test_own_and_other_reads_after_login(self):
        result = owner_rows([login(0, "hmac:john", 2), profile(10, "hmac:john", 2), profile(20, "hmac:john", 3)])
        self.assertEqual([r["values"]["owner_is_other"] for r in result[1:]], [0, 1])
        for row in result:
            validate_row(row)
        self.assertNotIn("owner_is_other", result[2]["missing"])

    def test_a_single_foreign_read_is_flagged_without_any_history(self):
        """The window needs gap features and a baseline; this row needs only the login and the response."""
        row = owner_rows([login(0, "hmac:john", 2), profile(5, "hmac:john", 3)])[1]
        self.assertEqual((row["values"]["owner_is_other"], row["values"]["recent_requests"]), (1, 0))

    def test_unknown_owner_is_minus_one_with_the_reason(self):
        result = owner_rows([profile(0, "hmac:john", 3),                       # no login seen yet
                             login(5, "hmac:john", 2), profile(10, "hmac:john", 3, status=403),  # denied
                             profile(20, None, 3)])                             # anonymous
        reasons = [(r["values"]["owner_is_other"], r["missing"].get("owner_is_other")) for r in result]
        self.assertEqual(reasons[0], (-1, "requester_not_linked"))
        self.assertEqual(reasons[2], (-1, "no_success"))          # an error response has no owner
        self.assertEqual(reasons[3][0], -1)
        self.assertEqual(reasons[3][1], "anonymous")
        self.assertEqual(owner_rows([profile(0, "hmac:john", 3)])[0]["missing"]["owner_is_other"],
                         "requester_not_linked")

    def test_rows_without_owner_keys_are_not_computed(self):
        """Events from another projection without the #233 keys: -1 'not_computed', not a guess."""
        events = collector_events([record(0, 1)], pseudonym_key=KEY)
        for event in events:
            for key in ("owners", "owner_status", "owner_is_other"):
                event.pop(key, None)
        self.assertEqual(request_rows(events)[0]["missing"]["owner_is_other"], "not_computed")

    def test_no_raw_owner_or_token_in_rows(self):
        dumped = json.dumps(owner_rows([login(0, "hmac:john", 2), profile(10, "hmac:john", 3)]))
        for raw in ("hmac:john", "u3@x.test", "u2@x.test"):
            self.assertNotIn(raw, dumped)
        self.assertNotIn("null", dumped)

if __name__ == "__main__":
    unittest.main()
