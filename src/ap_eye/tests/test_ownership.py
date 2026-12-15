"""#233: response owners and the login-linked requester ID, never raw IDs, tokens or bodies."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from ap_eye.collector.gateway import to_event
from ap_eye.ops.live_analysis import OWNER_REASON, semif_result
from ap_eye.screening.features import collector_events, window
from ap_eye.screening.ownership import Ownership, pointer_value

BASE = datetime(2026, 11, 25, tzinfo=timezone.utc)
KEY = b"test-key-1234567890"
# VulnShop (sr33jih/vulnshop backend/routes/auth.js, GET /api/users/:id) and Memos shapes.
CONFIG = {"owners": {"GET /api/users/{id}": {"owner": "/user/id"},
                     "GET /api/memo": {"items": "/data", "owner": "/creatorId",
                                       "visibility": "/visibility", "public": ["PUBLIC"]}},
          "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}


def record(t, method, path, *, status=200, token=None, body=None, logged="full"):
    """A gateway log line. With #222 the Authorization fingerprint equals the login token fingerprint."""
    response = {"headers": {"content-type": "application/json"}, "body": {"bytes": 80, "logged": logged}}
    if body is not None and logged == "full":
        response["body"]["content"] = body
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path,
                     "status": status, "request": {"headers": {"authorization": token} if token else {}},
                     "response": response})


def login(t, token, user_id):
    return record(t, "POST", "/api/auth/login",
                  body={"message": "Login successful", "token": token,
                        "user": {"id": user_id, "username": "alice", "credit_card": "4111-0000-alice"}})


def read_user(t, token, user_id, status=200):
    body = {"user": {"id": user_id, "email": f"user{user_id}@x.test"}} if status == 200 else {"error": "x"}
    return record(t, "GET", f"/api/users/{user_id}", status=status, token=token, body=body)


def rows(records, config=CONFIG):
    return collector_events(records, pseudonym_key=KEY, ownership=config)


class PointerAndConfigTests(unittest.TestCase):
    def test_json_pointer(self):
        doc = {"user": {"id": 6}, "data": [{"creatorId": 1}], "a/b": 2}
        self.assertEqual(pointer_value(doc, "/user/id"), 6)
        self.assertEqual(pointer_value(doc, "/data/0/creatorId"), 1)
        self.assertEqual(pointer_value(doc, "/a~1b"), 2)
        with self.assertRaises(LookupError):
            pointer_value(doc, "/user/name")

    def test_routes_match_any_segment_for_a_parameter(self):
        ownership = Ownership(CONFIG)
        self.assertIsNotNone(ownership.owner_rule("GET", "/api/users/6"))
        self.assertIsNone(ownership.owner_rule("GET", "/api/users/6/orders"))
        self.assertIsNone(ownership.owner_rule("POST", "/api/users/6"))
        with self.assertRaises(ValueError):
            Ownership({"owners": {"GET /x": {}}})

    def test_reviewed_read_access_is_distinct_from_legacy_false(self):
        authenticated = Ownership({"owners": {"GET /x": {
            "owner": "/user/id", "read_access": "authenticated",
        }}}).owner_rule("GET", "/x")
        self.assertEqual((authenticated.read_access, authenticated.owner_only), ("authenticated", False))
        legacy_false = Ownership({"owners": {"GET /x": {
            "owner": "/user/id", "owner_only": False,
        }}}).owner_rule("GET", "/x")
        self.assertEqual((legacy_false.read_access, legacy_false.owner_only), (None, False))
        legacy_true = Ownership({"owners": {"GET /x": {
            "owner": "/user/id", "owner_only": True,
        }}}).owner_rule("GET", "/x")
        self.assertEqual((legacy_true.read_access, legacy_true.owner_only), ("owner_only", True))
        with self.assertRaisesRegex(ValueError, "unknown read_access 'public'"):
            Ownership({"owners": {"GET /x": {"owner": "/id", "read_access": "public"}}})
        with self.assertRaisesRegex(ValueError, "cannot combine 'read_access' and 'owner_only'"):
            Ownership({"owners": {"GET /x": {
                "owner": "/id", "read_access": "authenticated", "owner_only": False,
            }}})


class VulnShopFlowTests(unittest.TestCase):
    """Demo flow (#229): log in -> my info -> someone else's info."""

    def test_foreign_read_is_marked_and_own_read_is_not(self):
        result = rows([login(0, "hmac:alice-token", 5), read_user(10, "hmac:alice-token", 5),
                       read_user(20, "hmac:alice-token", 6)])
        self.assertEqual([r["owner_is_other"] for r in result], [-1, 0, 1])  # login itself: no owner rule
        self.assertEqual([r["owner_status"] for r in result], ["not_configured", "ok", "ok"])

    def test_forged_or_unlinked_token_is_unknown_not_own(self):
        """A token that never came from a login response (e.g. a forged JWT) is never taken as the owner."""
        result = rows([login(0, "hmac:alice-token", 5), read_user(10, "hmac:forged-token", 6)])
        self.assertEqual(result[1]["owner_is_other"], -1)

    def test_only_earlier_logins_count(self):
        result = rows([read_user(0, "hmac:alice-token", 6), login(10, "hmac:alice-token", 5)])
        self.assertEqual(result[0]["owner_is_other"], -1)  # the login came later: no future information

    def test_without_the_222_fingerprint_fix_nothing_is_linked(self):
        """Before #222 the header fingerprint is hmac("Bearer xxx") and differs from the login token: unknown."""
        result = rows([login(0, "hmac:alice-token", 5), read_user(10, "hmac:bearer-alice-token", 6)])
        self.assertEqual(result[1]["owner_is_other"], -1)

    def test_denied_and_unlogged_responses_have_no_owner(self):
        result = rows([login(0, "hmac:t", 5), read_user(10, "hmac:t", 7, status=403),
                       record(20, "GET", "/api/users/8", token="hmac:t", logged="withheld")])
        self.assertEqual([(r["owners"], r["owner_status"]) for r in result[1:]], [([], "no_success"), ([], "no_body")])
        self.assertEqual([r["owner_is_other"] for r in result[1:]], [-1, -1])

    def test_no_raw_ids_tokens_or_bodies_are_kept(self):
        result = rows([login(0, "hmac:alice-token", 5), read_user(10, "hmac:alice-token", 6)])
        dumped = json.dumps(result)
        for raw in ("alice-token", "4111-0000-alice", "user6@x.test", '"6"', '"5"'):
            self.assertNotIn(raw, dumped)
        # The new #233 fields are never null (older fields such as actor are a separate cleanup).
        self.assertFalse([r for r in result for key in ("owners", "owner_status", "owner_is_other") if r[key] is None])

    def test_without_configuration_keys_are_present_and_unknown(self):
        result = rows([read_user(0, "hmac:t", 6)], config=None)[0]
        self.assertEqual((result["owners"], result["owner_status"], result["owner_is_other"]), ([], "not_configured", -1))


# Memos 0.9 (neosmemo/memos:0.9.0, docs/akto/baseline/runs/20261021-memos090-har): POST /api/auth/signin answers
# {"data": {"id": ...}} and sets the memos_session cookie; later requests send it back in the Cookie header.
MEMOS = {"owners": {"GET /api/memo": {"items": "/data", "owner": "/creatorId",
                                      "visibility": "/visibility", "public": ["PUBLIC"]},
                    "GET /api/memo/{id}": {"owner": "/data/creatorId",
                                           "visibility": "/data/visibility", "public": ["PUBLIC"]}},
         "logins": {"POST /api/auth/signin": {"cookie": "memos_session", "user": "/data/id"}}}


def memos(t, method, path, *, cookie=None, set_cookie=None, body=None, status=200):
    request = {"headers": {"cookie": cookie} if cookie else {}}
    response = {"headers": {"content-type": "application/json", **({"set-cookie": set_cookie} if set_cookie is not None else {})},
                "body": {"bytes": 80, "logged": "full", "content": body}}
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path,
                     "status": status, "request": request, "response": response})


def signin(t, session, user_id):
    return memos(t, "POST", "/api/auth/signin", set_cookie={"memos_session": session},
                 body={"data": {"id": user_id, "username": f"user{user_id}", "role": "USER"}})


def memo(t, session, memo_id, creator, visibility="PRIVATE"):
    return memos(t, "GET", f"/api/memo/{memo_id}", cookie={"memos_session": session},
                 body={"data": {"id": memo_id, "creatorId": creator, "visibility": visibility, "content": "secret text"}})


class MemosCookieLoginTests(unittest.TestCase):
    """#233: a cookie-session app links the requester through the login's Set-Cookie fingerprint."""

    def test_foreign_private_memo_is_marked_and_own_is_not(self):
        result = rows([signin(0, "hmac:alice-session", 1), memo(10, "hmac:alice-session", 1, 1),
                       memo(20, "hmac:alice-session", 6, 2)], MEMOS)
        self.assertEqual([r["owner_is_other"] for r in result[1:]], [0, 1])

    def test_list_reads_and_public_memos(self):
        listing = memos(10, "GET", "/api/memo", cookie={"memos_session": "hmac:alice-session"},
                        body={"data": [{"id": 6, "creatorId": 2, "visibility": "PRIVATE"},
                                       {"id": 4, "creatorId": 2, "visibility": "PUBLIC"}]})
        public = memo(20, "hmac:alice-session", 4, 2, "PUBLIC")
        result = rows([signin(0, "hmac:alice-session", 1), listing, public], MEMOS)
        self.assertEqual(result[1]["owner_is_other"], 1)  # the private one counts, the public one is skipped
        self.assertEqual((result[2]["owner_status"], result[2]["owner_is_other"]), ("public", -1))

    def test_unlinked_logged_out_or_unmasked_cookies_stay_unknown(self):
        for issued in ("", "***", None):
            login = signin(0, issued, 1) if issued is not None else memos(
                0, "POST", "/api/auth/signin", body={"data": {"id": 1}})  # no Set-Cookie at all
            result = rows([login, memo(10, "hmac:alice-session", 6, 2)], MEMOS)
            self.assertEqual(result[1]["owner_is_other"], -1, issued)
        self.assertEqual(rows([memo(10, "hmac:alice-session", 6, 2)], MEMOS)[0]["owner_is_other"], -1)
        # a different session (another browser) is not linked by alice's login
        result = rows([signin(0, "hmac:alice-session", 1), memo(10, "hmac:other-session", 6, 2)], MEMOS)
        self.assertEqual(result[1]["owner_is_other"], -1)

    def test_set_cookie_fingerprints_only_reach_the_event(self):
        event = signin(0, "hmac:alice-session", 1)
        self.assertEqual(event["response"]["set_cookie"], {"memos_session": "hmac:alice-session"})
        self.assertNotIn("set_cookie", event["request"])
        mixed = memos(0, "POST", "/api/auth/signin", set_cookie={"memos_session": "***", "theme": "", "a": "hmac:x"},
                      body={"data": {"id": 1}})
        self.assertEqual(mixed["response"]["set_cookie"], {"a": "hmac:x"})
        legacy = memos(0, "POST", "/api/auth/signin", set_cookie="memos_session=raw; Path=/", body={"data": {"id": 1}})
        self.assertEqual(legacy["response"]["set_cookie"], {})  # old string logs: nothing usable, nothing copied

    def test_no_raw_ids_cookies_or_bodies_are_kept(self):
        dumped = json.dumps(rows([signin(0, "hmac:alice-session", 1), memo(10, "hmac:alice-session", 6, 2)], MEMOS))
        for raw in ("hmac:alice-session", "memos_session", "secret text", "user1"):
            self.assertNotIn(raw, dumped)

    def test_login_rules_need_exactly_one_credential(self):
        for bad in ({"user": "/data/id"}, {"cookie": "s", "token": "/t", "user": "/u"}, {"cookie": "", "user": "/u"},
                    {"cookie": 3, "user": "/u"}, {"cookie": "s"}):
            with self.assertRaises(ValueError, msg=bad):
                Ownership({"logins": {"POST /api/auth/signin": bad}})


class ListAndVisibilityTests(unittest.TestCase):
    def test_list_items_and_public_objects(self):
        body = {"data": [{"creatorId": 1, "visibility": "PRIVATE"}, {"creatorId": 2, "visibility": "PUBLIC"},
                         {"creatorId": 3, "visibility": "PROTECTED"}]}
        result = rows([record(0, "GET", "/api/memo", token="hmac:t", body=body)])[0]
        self.assertEqual((len(result["owners"]), result["owner_status"]), (2, "ok"))  # the PUBLIC memo is left out
        only_public = rows([record(0, "GET", "/api/memo", token="hmac:t",
                                   body={"data": [{"creatorId": 2, "visibility": "PUBLIC"}]})])[0]
        self.assertEqual((only_public["owners"], only_public["owner_status"]), ([], "public"))


def win(result, start=0, seconds=300):
    begin = BASE + timedelta(seconds=start)
    return window(result, api_id=result[-1]["api_id"], actor=result[-1]["actor"], start=begin.isoformat(),
                  seconds=seconds, coverage_start=BASE.isoformat(),
                  coverage_end=(BASE + timedelta(seconds=start + seconds)).isoformat())


class WindowFeatureTests(unittest.TestCase):
    def test_stage1_own_consecutive_objects_have_one_owner(self):
        """PR #191 review: count owners only among enumeration-like requests."""
        mine = rows([record(i, "GET", f"/api/users/{201 + i}", token="hmac:t", body={"user": {"id": 5}})
                     for i in range(5)])
        self.assertEqual(win(mine)["values"]["sequential_owner_count"], 1)
        others = rows([record(i, "GET", f"/api/users/{301 + i}", token="hmac:t", body={"user": {"id": 301 + i}})
                       for i in range(5)])
        self.assertEqual(win(others)["values"]["sequential_owner_count"], 4)  # 302..305 are sequential
        self.assertEqual(win(others)["support"]["sequential_owner_count"], 4)

    def test_stage2_other_owner_ratio(self):
        result = rows([login(0, "hmac:t", 5), read_user(10, "hmac:t", 5), read_user(20, "hmac:t", 6)])
        values = win(result)
        self.assertEqual(values["values"]["owner_other_ratio"], 0.5)
        self.assertEqual(values["support"]["owner_other_ratio"], 2)

    def test_reasons_when_unknown(self):
        unlinked = rows([read_user(10, "hmac:t", 6)])
        self.assertEqual(win(unlinked)["missing"]["owner_other_ratio"], "no_owner_identity")
        plain = [{**row} for row in unlinked]
        for row in plain:
            for key in ("owners", "owner_status", "owner_is_other"):
                row.pop(key)
        self.assertEqual(win(plain)["missing"]["owner_other_ratio"], "not_computed")

    def test_reason_for_a_route_without_owner_rule_is_not_configured(self):
        """#318: no owner rule is a configuration gap, not a login that failed to link."""
        result = rows([login(0, "hmac:t", 5), record(10, "GET", "/api/products/7", token="hmac:t", body={"id": 7})])
        missing = win(result)["missing"]
        self.assertEqual(missing["owner_other_ratio"], "not_configured")
        self.assertEqual(missing["sequential_owner_count"], "not_configured")


QUERY_CONFIG = {"owners": {"GET /api/getNote": {"query": "username", "owner_only": True},
                           "GET /api/cart": {"query": "user_id", "owner_only": True}}}


def query_read(t, path, query, token="hmac:t"):
    return to_event({"time": (BASE + timedelta(seconds=t)).isoformat(), "method": "GET", "path": path,
                     "query": query, "status": 200, "request": {"headers": {"authorization": token}},
                     "response": {"headers": {"content-type": "application/json"}, "body": {"bytes": 20}}})


class QueryObjectTests(unittest.TestCase):
    """#318: an API that names its object in the query (DVAPI getNote, VulnShop cart) has object IDs."""

    def test_owner_query_key_is_the_object_id(self):
        result = rows([query_read(0, "/api/getNote", "username=alice"), query_read(10, "/api/getNote", "username=bob"),
                       query_read(20, "/api/getNote", "username=alice")], QUERY_CONFIG)
        ids = [row["record_id"] for row in result]
        self.assertTrue(all(ids) and ids[0] == ids[2] != ids[1])
        self.assertNotIn("alice", json.dumps(result))  # pseudonymized like path IDs
        self.assertEqual(win(result)["values"]["distinct_object_count"], 2)

    def test_numeric_query_ids_get_the_sequential_flag(self):
        result = rows([query_read(t, "/api/cart", f"user_id={n}") for t, n in ((0, 3), (10, 4), (20, 5))],
                      QUERY_CONFIG)
        self.assertEqual([row["record_sequential"] for row in result], [-1, 1, 1])

    def test_no_rule_missing_repeated_or_empty_key_has_no_id(self):
        self.assertIsNone(rows([query_read(0, "/api/getNote", "username=alice")], CONFIG)[0]["record_id"])
        for query in ("", "other=1", "username=a&username=b", "username="):
            self.assertIsNone(rows([query_read(0, "/api/getNote", query)], QUERY_CONFIG)[0]["record_id"], query)

    def test_path_variable_wins_over_the_query(self):
        config = {"owners": {"GET /api/notes/{id}": {"query": "username"}}}
        same_path = rows([query_read(0, "/api/notes/7", "username=alice"),
                          query_read(10, "/api/notes/7", "username=bob")], config)
        self.assertEqual(same_path[0]["record_id"], same_path[1]["record_id"])


class OwnerRuleTests(unittest.TestCase):
    """#233 decision 6: other-owner reads are suspect without waiting for a 12-window baseline."""

    def judge(self, result, start):
        begin = BASE + timedelta(seconds=start)
        return semif_result(result, api_id=result[-1]["api_id"], actor=result[-1]["actor"], start=begin.isoformat(),
                            seconds=300, coverage_start=BASE.isoformat(),
                            coverage_end=(begin + timedelta(seconds=300)).isoformat(), case_id="owner",
                            scorer=lambda _row: {"option_ids": ["normal", "suspect", "insufficient"],
                                                 "probabilities": [.98, .01, .01]})[0]

    def test_new_user_reading_someone_else_is_suspect(self):
        result = self.judge(rows([login(0, "hmac:t", 5), read_user(10, "hmac:t", 5), read_user(20, "hmac:t", 6)]), 0)
        self.assertEqual((result["status"], result["decision"], result["alert"]), ("ok", "suspect", True))
        self.assertIn("owner_is_other", result["signals"])
        self.assertTrue(result["reason"].startswith(OWNER_REASON + "; needs 12"), result["reason"])

    def test_capture_starting_mid_window_is_not_an_error(self):
        """Operations coverage starts at the first event (e.g. 10:00:30), not on the window boundary."""
        def judge_mid(result):
            return semif_result(result, api_id=result[-1]["api_id"], actor=result[-1]["actor"],
                                start=BASE.isoformat(), seconds=300,
                                coverage_start=(BASE + timedelta(seconds=10)).isoformat(),
                                coverage_end=(BASE + timedelta(seconds=300)).isoformat(), case_id="mid")[0]
        own = judge_mid(rows([login(10, "hmac:t", 5), read_user(20, "hmac:t", 5)]))
        self.assertEqual(own["status"], "insufficient_baseline")  # develop behaviour, no ValueError
        foreign = judge_mid(rows([login(10, "hmac:t", 5), read_user(20, "hmac:t", 6)]))
        self.assertEqual((foreign["decision"], foreign["alert"]), ("suspect", True))

    @staticmethod
    def after_baseline(scorer, per=2, own=0):
        """12 windows of `per` own reads, then `own` own reads and one read of someone else's profile."""
        records = [login(0, "hmac:t", 5)]
        for w in range(12):
            records += [read_user(w * 300 + 10 + i * 20, "hmac:t", 5) for i in range(per)]
        records += [read_user(12 * 300 + 10 + i * 20, "hmac:t", 5) for i in range(own)]
        records += [read_user(12 * 300 + 250, "hmac:t", 6)]
        result = rows(records)
        begin = BASE + timedelta(seconds=12 * 300)
        return semif_result(result, api_id=result[-1]["api_id"], actor=result[-1]["actor"], start=begin.isoformat(),
                            seconds=300, coverage_start=BASE.isoformat(),
                            coverage_end=(begin + timedelta(seconds=300)).isoformat(), case_id="baseline",
                            scorer=scorer)[0]

    def test_owner_rule_does_not_wait_for_an_installed_model(self):
        """A server without SemIf ("unavailable") still flags the other-owner read.
        1 of 6 reads is someone else's (under the 0.2 numeric guard) and every observation feature is
        computable, so the first stage really is "unavailable" and only the owner rule can flag it."""
        from ap_eye.analyzers.contract import AnalyzerUnavailable
        def missing(_row):
            raise AnalyzerUnavailable("SemIf not installed")
        judged = self.after_baseline(missing, per=6, own=5)
        self.assertEqual((judged["status"], judged["decision"], judged["alert"]), ("ok", "suspect", True))
        self.assertEqual(judged["detail"]["first_stage_status"], "unavailable")
        # PR #237 review: the reason names the owner rule, not only the model's failure
        self.assertTrue(judged["reason"].startswith(OWNER_REASON + "; first stage unavailable"), judged["reason"])

    def test_owner_rule_over_a_normal_model_says_why(self):
        """PR #237 review: overriding a model "normal" must not leave the reason empty.
        1 of 6 reads is someone else's (ratio under the 0.2 numeric guard), so only the owner rule fires."""
        normal = lambda _row: {"option_ids": ["normal", "suspect", "insufficient"], "probabilities": [.98, .01, .01]}
        judged = self.after_baseline(normal, per=6, own=5)
        self.assertEqual((judged["decision"], judged["alert"]), ("suspect", True))
        self.assertFalse(judged["detail"].get("numeric_guard_triggered"))
        self.assertEqual(judged["reason"], OWNER_REASON + "; first stage normal")

    def test_new_user_reading_only_own_objects_stays_insufficient(self):
        result = self.judge(rows([login(0, "hmac:t", 5), read_user(10, "hmac:t", 5)]), 0)
        self.assertEqual(result["status"], "insufficient_baseline")

    def test_baseline_with_routine_foreign_reads_is_left_to_the_first_stage(self):
        records = [login(0, "hmac:t", 5)]
        for w in range(13):  # every window reads someone else's (e.g. shared) object
            records += [read_user(w * 300 + 10, "hmac:t", 5), read_user(w * 300 + 20, "hmac:t", 6)]
        result = self.judge(rows(records), 12 * 300)
        self.assertNotIn("owner_is_other", result.get("signals", {}))
        self.assertEqual(result["decision"], "normal")

    def test_consecutive_foreign_windows_stay_suspect_before_a_full_baseline(self):
        """PR #237 review: one earlier window with someone else's object is not "routine sharing" yet.
        Reading others' objects in two windows in a row must flag both, not fall to insufficient baseline."""
        records = [login(0, "hmac:t", 5), read_user(10, "hmac:t", 6), read_user(310, "hmac:t", 7)]
        for start in (0, 300):
            result = self.judge(rows(records), start)
            self.assertEqual((result["decision"], result["alert"]), ("suspect", True), start)
        records = [login(0, "hmac:t", 5)]
        for w in range(6):  # half a baseline, every window with someone else's object
            records += [read_user(w * 300 + 10, "hmac:t", 5), read_user(w * 300 + 20, "hmac:t", 6)]
        self.assertEqual(self.judge(rows(records), 5 * 300)["decision"], "suspect")

    def test_first_foreign_read_after_a_clean_baseline_is_suspect(self):
        records = [login(0, "hmac:t", 5)]
        for w in range(12):
            records += [read_user(w * 300 + 10, "hmac:t", 5), read_user(w * 300 + 20, "hmac:t", 5)]
        records += [read_user(12 * 300 + 10, "hmac:t", 5), read_user(12 * 300 + 20, "hmac:t", 6)]
        result = self.judge(rows(records), 12 * 300)
        self.assertEqual((result["decision"], result["alert"]), ("suspect", True))
        self.assertTrue(result["detail"]["owner_rule_triggered"])


if __name__ == "__main__":
    unittest.main()
