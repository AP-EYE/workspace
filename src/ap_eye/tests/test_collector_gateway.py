"""게이트웨이 어댑터(#70): #69 게이트웨이 로그 샘플 → 공통 이벤트와 집계."""

import json
import os
import re
from pathlib import Path
import unittest

from ap_eye.collector.gateway import IP_KINDS, UA_KINDS, UNKNOWN, read_gateway_log, to_event
from ap_eye.screening.features import AUTOMATION_UA, NON_AUTOMATION_UA

SAMPLE = os.path.join(os.path.dirname(__file__), "data", "gateway_access.jsonl")


class GatewaySampleTests(unittest.TestCase):
    """샘플은 실제 게이트웨이를 거친 요청 10건이다(데모 테스트 API, 2026-10-30)."""

    @classmethod
    def setUpClass(cls) -> None:
        with open(SAMPLE, encoding="utf-8") as handle:
            cls.events, cls.stats = read_gateway_log(handle)

    def test_every_line_becomes_an_event(self) -> None:
        self.assertEqual(self.stats, {"received": 10, "parsed": 10, "failed": 0, "failures": []})

    def test_event_has_common_fields(self) -> None:
        event = self.events[0]
        self.assertEqual((event["source"], event["method"], event["path"], event["status"]),
                         ("gateway", "GET", "/api/records/2", 200))
        self.assertTrue(event["time"].endswith("Z"))
        self.assertEqual(event["response"]["content_type"], "application/json")
        self.assertEqual(event["response"]["content"], {"id": 2, "owner": "bob", "value": "synthetic-only"})
        self.assertEqual(event["request"]["logged"], "empty")

    def test_actor_groups_requests_by_credential(self) -> None:
        actors = [event["actor"] for event in self.events]
        alice, bob = actors[0], actors[1]
        self.assertTrue(alice.startswith("hmac:"))
        self.assertNotEqual(alice, bob)
        self.assertEqual({actors[i] for i in (0, 2, 4, 5)}, {alice})  # 샘플에서 alice 토큰으로 보낸 요청
        self.assertEqual(actors[3], bob)
        self.assertEqual(actors[6:8], [None, None])  # 비로그인

    def test_cookie_is_actor_when_no_authorization(self) -> None:
        self.assertTrue(self.events[8]["actor"].startswith("hmac:"))

    def test_merchant_api_key_fingerprint_is_actor_but_plain_key_is_not(self) -> None:
        base = {"time": "2026-11-22T00:00:00+00:00", "method": "GET",
                "path": "/api/v1/payments/merchant_id/17", "status": 200}
        record = {**base, "request": {"headers": {"x-merchant-api-key": "hmac:aa11bb22cc33dd44"}}}
        self.assertEqual(to_event(record)["actor"], "hmac:aa11bb22cc33dd44")
        record["request"]["headers"]["x-merchant-api-key"] = "synthetic-plain-key"
        self.assertIsNone(to_event(record)["actor"])
        record["request"]["headers"]["x-merchant-api-key"] = "hmac:short"
        self.assertIsNone(to_event(record)["actor"])
        record["request"]["headers"]["authorization"] = "hmac:bearer"
        self.assertEqual(to_event(record)["actor"], "hmac:bearer")

    def test_body_state_is_kept(self) -> None:
        login, big = self.events[8], self.events[9]
        self.assertEqual(login["request"]["content"], {"username": "alice", "password": "***"})
        self.assertEqual((big["request"]["bytes"], big["request"]["logged"]), (None, "none"))

    def test_masked_query_is_kept(self) -> None:
        self.assertTrue(self.events[7]["query"].startswith("page=1&access_token=hmac:"))


class GatewayCookieActorTests(unittest.TestCase):
    """#213: 게이트웨이가 쿠키를 {이름: 지문}으로 남기면 세션 쿠키로 요청자를 묶는다."""

    @staticmethod
    def actor(cookie, authorization=None) -> str | None:
        headers = {"cookie": cookie} if authorization is None else {"cookie": cookie, "authorization": authorization}
        record = {"time": "2026-11-21T13:00:00+09:00", "method": "GET", "path": "/a", "status": 200,
                  "request": {"headers": headers}}
        return to_event(record)["actor"]

    def test_other_cookies_do_not_change_actor(self) -> None:
        first = self.actor({"sid": "hmac:aaa", "_ga": "hmac:111"})
        self.assertEqual(self.actor({"_ga": "hmac:222", "sid": "hmac:aaa", "theme": "hmac:dark"}), first)
        self.assertNotEqual(self.actor({"sid": "hmac:bbb", "_ga": "hmac:111"}), first)

    def test_session_cookie_names_ignore_unrelated_substrings(self) -> None:
        for name in ("memos_session", "JSESSIONID", "PHPSESSID", "connect.sid", "sessionid"):
            with self.subTest(name=name):
                first = self.actor({name: "hmac:session", "sidebar_state": "hmac:open"})
                self.assertEqual(first, f"{name}=hmac:session")
                self.assertEqual(self.actor({name: "hmac:session", "sidebar_state": "hmac:closed"}), first)

    def test_empty_session_cookies_do_not_identify_an_actor(self) -> None:
        self.assertIsNone(self.actor({"sid": ""}))
        self.assertIsNone(self.actor({"sid": "", "_ga": "hmac:analytics"}))
        self.assertEqual(self.actor({"sid": "", "connect.sid": "hmac:session"}), "connect.sid=hmac:session")

    def test_all_cookies_when_no_session_name(self) -> None:
        self.assertEqual(self.actor({"b": "hmac:2", "empty": "", "a": "hmac:1"}), "a=hmac:1; b=hmac:2")
        self.assertIsNone(self.actor({"empty": ""}))

    def test_authorization_wins_and_old_string_cookie_still_works(self) -> None:
        self.assertEqual(self.actor({"sid": "hmac:aaa"}, "hmac:tok"), "hmac:tok")
        self.assertEqual(self.actor("hmac:whole"), "hmac:whole")
        self.assertIsNone(self.actor({}))

    def test_cookie_value_that_is_not_text_fails(self) -> None:
        with self.assertRaises(ValueError):
            self.actor({"sid": 1})


class GatewayFailureTests(unittest.TestCase):
    def test_broken_lines_are_counted_not_dropped(self) -> None:
        good = {"time": "2026-10-30T13:00:00+09:00", "method": "get", "path": "/a", "status": 200}
        lines = [
            json.dumps(good),
            "",
            "not json",
            json.dumps({"method": "GET"}),
            json.dumps({**good, "time": "2026-10-30T13:00:00"}),
            json.dumps([1, 2]),
            json.dumps({**good, "request": "x"}),
        ]
        events, stats = read_gateway_log(lines)
        self.assertEqual((stats["received"], stats["parsed"], stats["failed"]), (6, 1, 5))
        self.assertEqual([failure["line"] for failure in stats["failures"]], [3, 4, 5, 6, 7])
        self.assertIn("missing time, path, status", stats["failures"][1]["reason"])
        self.assertIn("timezone", stats["failures"][2]["reason"])
        self.assertEqual((events[0]["time"], events[0]["method"]), ("2026-10-30T04:00:00Z", "GET"))

    def test_wrong_types_and_ranges_fail_with_fixed_reasons(self) -> None:
        """#83 리뷰: 범위 밖 상태, 객체형 경로, 시간 칸의 토큰."""
        good = {"time": "2026-10-30T13:00:00+09:00", "method": "GET", "path": "/a", "status": 200}
        cases = [
            ({**good, "status": 700}, "invalid status"),
            ({**good, "status": "200"}, "invalid status"),
            ({**good, "status": True}, "invalid status"),
            ({**good, "path": {"x": 1}}, "invalid path"),
            ({**good, "path": "a/b"}, "invalid path"),
            ({**good, "method": "GET /x"}, "invalid method"),
            ({**good, "time": "Bearer example-token"}, "invalid time"),
            ({**good, "request": {"headers": []}}, "invalid request"),
            ({**good, "query": 3}, "invalid query"),
        ]
        events, stats = read_gateway_log([json.dumps(record) for record, _ in cases])
        self.assertEqual((events, stats["failed"]), ([], len(cases)))
        self.assertEqual([failure["reason"] for failure in stats["failures"]], [reason for _, reason in cases])
        self.assertNotIn("example-token", json.dumps(stats))

    def test_no_lines_is_zero_received_not_success(self) -> None:
        self.assertEqual(read_gateway_log([]), ([], {"received": 0, "parsed": 0, "failed": 0, "failures": []}))


class GatewayOriginTests(unittest.TestCase):
    """#188: IP·UA는 게이트웨이 지문과 종류로만 옮기고 원문은 복사하지 않는다."""

    good = {"time": "2026-11-20T13:00:00+09:00", "method": "GET", "path": "/a", "status": 200}

    def test_fingerprints_and_kinds_are_kept(self) -> None:
        client = {"ip": "hmac:1111aaaa2222bbbb", "ip_kind": "private", "ua": "hmac:3333cccc4444dddd", "ua_kind": "tool"}
        event = to_event({**self.good, "client": client})
        self.assertEqual((event["client_ip"], event["client_ip_kind"], event["user_agent"], event["user_agent_kind"]),
                         ("hmac:1111aaaa2222bbbb", "private", "hmac:3333cccc4444dddd", "tool"))

    def test_raw_values_are_never_copied(self) -> None:
        """#188 이전 로그(IP 원문 문자열), 키가 없을 때의 ***, 지문이 아닌 값은 모두 모름("")이다. null은 없다."""
        for client in ("172.29.0.1", {"ip": "203.0.113.9", "ua": "curl/8.12.1"}, {"ip": "***", "ua": "***"}, None):
            event = to_event({**self.good, "client": client})
            self.assertEqual((event["client_ip"], event["user_agent"]), ("", ""), client)
            self.assertNotIn("203.0.113.9", json.dumps(event))
            self.assertNotIn("curl", json.dumps(event))
        self.assertEqual(to_event(self.good)["client_ip_kind"], "unknown")
        self.assertNotIn(None, [to_event({**self.good, "client": c})[k] for c in (None, "1.2.3.4", {})
                                for k in ("client_ip", "client_ip_kind", "user_agent", "user_agent_kind")])

    def test_sample_log_before_188_has_no_origin(self) -> None:
        with open(SAMPLE, encoding="utf-8") as handle:
            events, _ = read_gateway_log(handle)
        self.assertTrue(all(event["client_ip"] == "" and event["user_agent"] == "" for event in events))
        self.assertNotIn("172.29.0.1", json.dumps(events))

    def test_unknown_kinds_become_unknown_not_failures(self) -> None:
        """#190 리뷰: origin.js에 종류를 더해도 수집이 멈추지 않게 모르는 종류는 "unknown"으로 둔다."""
        cases = [{"ip_kind": "office", "ua_kind": "robot", "ip": "hmac:aaaa", "ua": "hmac:bbbb"},
                 {"ip_kind": ["private"], "ua_kind": 3}]
        events, stats = read_gateway_log([json.dumps({**self.good, "client": client}) for client in cases])
        self.assertEqual(stats["failed"], 0)
        self.assertEqual([(e["client_ip_kind"], e["user_agent_kind"]) for e in events], [("unknown", "unknown")] * 2)
        self.assertEqual((events[0]["client_ip"], events[0]["user_agent"]), ("hmac:aaaa", "hmac:bbbb"))

    def test_client_that_is_not_an_object_fails(self) -> None:
        events, stats = read_gateway_log([json.dumps({**self.good, "client": [1]})])
        self.assertEqual((events, [failure["reason"] for failure in stats["failures"]]), ([], ["invalid client"]))


class OriginKindListTests(unittest.TestCase):
    """#190 리뷰: origin.js, 수집기 목록, 피처의 자동화 구분이 서로 어긋나면 머지 전에 테스트가 실패한다."""

    @classmethod
    def setUpClass(cls) -> None:
        source = (Path(__file__).parents[1] / "gateway" / "origin.js").read_text(encoding="utf-8")
        source = re.sub(r"//.*", "", source)  # comments may quote kind names
        cls.ua = set(re.findall(r"'(\w+)'", source[source.index("const UA_KINDS"):source.index("function ipKind")]))
        cls.ip = set(re.findall(r"'(\w+)'", source[source.index("function ipKind"):source.index("function client")]))

    def test_collector_lists_match_origin_js(self) -> None:
        self.assertEqual(self.ua, UA_KINDS)
        self.assertEqual(self.ip, IP_KINDS)

    def test_every_ua_kind_is_either_automation_or_not(self) -> None:
        self.assertEqual(AUTOMATION_UA | NON_AUTOMATION_UA, UA_KINDS)
        self.assertFalse(AUTOMATION_UA & NON_AUTOMATION_UA)
        self.assertNotIn(UNKNOWN, AUTOMATION_UA | NON_AUTOMATION_UA)  # unknown must stay -1, never 0


if __name__ == "__main__":
    unittest.main()
