"""세션 묶기(#224): ES 없이 작은 가짜 검색으로 묶는 규칙을 확인한다. 실제 ES 확인은 조사 문서 8절."""

import datetime
import unittest

from ap_eye.collector.session import group_session, to_record


def _leaves(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from _leaves(value)
    elif isinstance(node, list):
        for value in node:
            yield from _leaves(value)
    else:
        yield node


def _get(doc, path):
    for key in path.split("."):
        doc = doc.get(key) if isinstance(doc, dict) else None
    return doc


def _match(doc, clause):
    kind, body = next(iter(clause.items()))
    if kind == "term":
        field, value = next(iter(body.items()))
        found = _get(doc, field)
        return value in _leaves(found) if isinstance(found, dict) else found == value  # flattened 루트는 아무 값
    if kind == "terms":
        field, values = next(iter(body.items()))
        return _get(doc, field) in values
    if kind == "exists":
        return _get(doc, body["field"]) is not None
    if kind == "range" and "log.offset" in body:
        found = _get(doc, "log.offset")
        return found is not None and found > body["log.offset"]["gt"]
    if kind == "range":
        low, high = body["@timestamp"]["gte"], body["@timestamp"]["lte"]
        at = datetime.datetime.fromisoformat(doc["@timestamp"])
        return datetime.datetime.fromisoformat(low) <= at <= datetime.datetime.fromisoformat(high)
    query = body
    return (all(_match(doc, c) for c in query.get("filter", []))
            and not any(_match(doc, c) for c in query.get("must_not", []))
            and (not query.get("should") or any(_match(doc, c) for c in query["should"])))


class FakeES:
    """term(평범한 필드, flattened 루트)·exists·range·bool·sort·size만 흉내 낸다."""

    def __init__(self, docs):
        self.hits = [{"_id": str(i), "_source": doc} for i, doc in enumerate(docs)]

    def __call__(self, body):
        found = [hit for hit in self.hits if _match(hit["_source"], body["query"])]
        desc = body.get("sort", [{}])[0].get("@timestamp") == "desc"
        found.sort(key=lambda hit: (hit["_source"]["@timestamp"], (hit["_source"].get("log") or {}).get("offset", 0)),
                   reverse=desc)
        return found[:body.get("size", 10)]


def doc(minute, path, rid, *, ip="hmac:ip-shared", auth=None, cookie=None, body=None, set_cookie=None, method="GET",
        ua="hmac:ua", conn=None):
    request_headers = {**({"authorization": auth} if auth else {}), **({"cookie": cookie} if cookie else {})}
    response = {"headers": {"set-cookie": set_cookie} if set_cookie else {}, "body": {"logged": "full", "content": body}}
    return {"@timestamp": f"2026-11-22T01:{minute:02d}:00+00:00", "http": {"request": {"id": rid, "method": method},
            "response": {"status_code": 200}}, "url": {"path": path, "query": ""},
            "ap_eye": {"client": {"ip": ip, "ip_kind": "private", "ua": ua, "ua_kind": "tool"},
                       **({"connection": {"id": conn, "seq": 1}} if conn else {}),
                       "request": {"headers": request_headers}, "response": response}}


JOHN, JANE = "hmac:john-tok", "hmac:jane-tok"


class TokenSessionTests(unittest.TestCase):
    """VulnShop 흐름: 정찰 → 로그인(응답에 토큰) → 내 정보 → 남의 정보(BOLA). jane의 요청이 섞여 있다."""

    @classmethod
    def setUpClass(cls):
        cls.es = FakeES([
            doc(0, "/api/products", "old-recon"),  # 로그인 10분보다 전이라 빠진다
            doc(12, "/api/products", "recon"),
            doc(13, "/api/products", "jane-anon", cookie={"sid": "hmac:jane-sid"}),  # 다른 세션 쿠키라 빠진다
            doc(13, "/api/auth/login", "jane-login", method="POST", body={"token": JANE}),  # 다른 사람 로그인이라 빠진다
            doc(14, "/api/auth/login", "login", method="POST", body={"message": "ok", "data": {"access_token": JOHN}}),
            doc(15, "/api/users/2", "me", auth=JOHN),
            doc(16, "/api/users/2", "jane-me", auth=JANE),
            doc(17, "/api/users/3", "bola", auth=JOHN),
            doc(30, "/api/products", "after"),  # 로그인 뒤의 비로그인 요청은 정찰이 아니다
        ])
        cls.events = group_session(cls.es, "bola")

    def test_flow_in_time_order_with_basis(self):
        # 같은 IP에서 jane이 john보다 먼저 로그인했으니, 그 앞의 비로그인 요청(recon)은 누구 것인지 모른다. 붙이지 않는다
        self.assertEqual([(e["request_id"], e["basis"]) for e in self.events],
                         [("login", "login"), ("me", "token"), ("bola", "token")])

    def test_anchor_is_marked(self):
        self.assertEqual([e["request_id"] for e in self.events if e["anchor"]], ["bola"])

    def test_events_use_common_format(self):
        login = self.events[0]
        self.assertEqual((login["method"], login["path"], login["status"], login["source"]), ("POST", "/api/auth/login", 200, "gateway"))
        self.assertEqual(self.events[1]["actor"], JOHN)

    def test_missing_request_fails(self):
        with self.assertRaises(LookupError):
            group_session(self.es, "nope")


class CookieSessionTests(unittest.TestCase):
    def test_session_cookie_links_set_cookie_login_and_ignores_other_cookies(self):
        es = FakeES([
            doc(10, "/login", "login", method="POST", set_cookie={"sid": "hmac:s1", "theme": "hmac:dark"}),
            doc(11, "/a", "a", cookie={"sid": "hmac:s1", "_ga": "hmac:1"}),
            doc(12, "/b", "b", cookie={"sid": "hmac:s1", "_ga": "hmac:2", "theme": "hmac:dark"}),
            doc(13, "/c", "other", cookie={"sid": "hmac:s2", "theme": "hmac:dark"}),
        ])
        events = group_session(es, "b")
        self.assertEqual([(e["request_id"], e["basis"]) for e in events], [("login", "login"), ("a", "cookie"), ("b", "cookie")])


class ReviewTests(unittest.TestCase):
    """PR #225 리뷰 사례."""

    def test_other_token_with_same_cookie_is_excluded(self):
        es = FakeES([
            doc(10, "/a", "a", auth=JOHN, cookie={"sid": "hmac:s1"}),
            doc(11, "/b", "b", auth=JANE, cookie={"sid": "hmac:s1"}),  # 쿠키는 같아도 토큰이 다르다
            doc(12, "/c", "c", cookie={"sid": "hmac:s1"}),  # 토큰 없이 쿠키만 같으면 붙인다
        ])
        self.assertEqual([(e["request_id"], e["basis"]) for e in group_session(es, "a")], [("a", "token"), ("c", "cookie")])

    def test_login_must_come_before_session(self):
        es = FakeES([
            doc(9, "/x", "before"),  # 앞선 발급 응답이 없으니 IP로 붙이지 않는다
            doc(10, "/a", "a", cookie={"sid": "hmac:s1"}),
            doc(11, "/x", "anon"),
            doc(12, "/b", "b", cookie={"sid": "hmac:s1"}, set_cookie={"sid": "hmac:s1"}),  # 같은 쿠키를 다시 내려줌
        ])
        self.assertEqual([(e["request_id"], e["basis"]) for e in group_session(es, "a")], [("a", "cookie"), ("b", "cookie")])

    def test_same_second_login_after_first_request_is_not_login(self):
        """같은 초면 파일 순서로 선후를 가린다. 첫 요청 뒤에 쓴 응답은 로그인이 아니다."""
        docs = [doc(10, "/a", "a", cookie={"sid": "hmac:s1"}), doc(10, "/x", "anon"),
                doc(10, "/b", "b", cookie={"sid": "hmac:s1"}, set_cookie={"sid": "hmac:s1"})]
        for offset, item in enumerate(docs):
            item["log"] = {"offset": offset * 100}
        self.assertEqual([(e["request_id"], e["basis"]) for e in group_session(FakeES(docs), "a")], [("a", "cookie"), ("b", "cookie")])

    def test_empty_session_cookie_does_not_link(self):
        """#219 리뷰: 빈 쿠키(로그아웃 뒤)는 게이트웨이가 빈 문자열로 남긴다. 그걸로 남과 묶지 않는다."""
        es = FakeES([
            doc(10, "/a", "a", ip="hmac:ip-a", cookie={"sid": ""}),
            doc(11, "/b", "b", ip="hmac:ip-b", cookie={"sid": ""}),
        ])
        self.assertEqual([e["request_id"] for e in group_session(es, "a")], ["a"])


def at(hour, minute, *args, **kwargs):
    item = doc(0, *args, **kwargs)
    item["@timestamp"] = f"2026-11-22T{hour:02d}:{minute:02d}:00+00:00"
    return item


class GapTests(unittest.TestCase):
    """세션은 요청 간격으로 자른다: 토큰·쿠키 30분(IDLE), IP 10분(IP_GAP)."""

    def test_token_session_is_cut_by_idle_gap_not_by_fixed_window(self):
        es = FakeES([at(1, 0, "/old", "old", auth=JOHN),  # 31분 쉬었으니 다른 방문
                     at(1, 31, "/a", "a", auth=JOHN), at(1, 55, "/b", "b", auth=JOHN),
                     at(2, 20, "/c", "c", auth=JOHN), at(2, 45, "/d", "d", auth=JOHN)])  # 기준에서 70분 뒤지만 이어짐
        self.assertEqual([e["request_id"] for e in group_session(es, "b")], ["a", "b", "c", "d"])

    def test_recon_chain_follows_ip_gap(self):
        es = FakeES([at(1, 0, "/x", "too-far"),  # 11분 간격이라 끊긴다
                     at(1, 11, "/x", "r1"), at(1, 20, "/x", "r2"), at(1, 29, "/x", "r3"),  # 9분씩 이어짐
                     at(1, 30, "/login", "login", method="POST", body={"token": JOHN}),
                     at(1, 31, "/me", "me", auth=JOHN)])
        self.assertEqual([e["request_id"] for e in group_session(es, "me")], ["r1", "r2", "r3", "login", "me"])


class LimitTests(unittest.TestCase):
    """#224 규모 시험: 요청이 limit보다 많아도 기준 요청과 그 근처, 토큰·로그인이 남는다."""

    def test_anchor_and_strong_evidence_survive_limit(self):
        docs = [at(1, 0, f"/noise{i}", f"n{i}") for i in range(8)]  # 같은 IP 비로그인 8건
        docs.append(at(1, 1, "/login", "login", method="POST", body={"token": JOHN}))
        docs += [at(1, 2, "/me", f"t{i}", auth=JOHN) for i in range(8)]
        docs.append(at(1, 3, "/api/users/3", "bola", auth=JOHN))
        for n, item in enumerate(docs):
            item["log"] = {"offset": n}
        events = group_session(FakeES(docs), "bola", limit=5)
        self.assertEqual([e["request_id"] for e in events], ["login", "t5", "t6", "t7", "bola"])  # 로그인은 멀어도 남는다


class BoundaryTests(unittest.TestCase):
    def test_ip_chain_stops_at_someone_elses_login(self):
        """#224 Memos 시험: 로그인에서 거슬러 올라가다 다른 사람의 로그인을 만나면 멈춘다. 건너뛰면 그 앞 요청이 섞인다."""
        es = FakeES([at(1, 0, "/products", "other-recon"),
                     at(1, 1, "/login", "other-login", method="POST", body={"token": JANE}),
                     at(1, 3, "/status", "my-recon"),
                     at(1, 4, "/signin", "login", method="POST", set_cookie={"memos_session": "hmac:bob"}),
                     at(1, 5, "/memo/1", "anchor", cookie={"memos_session": "hmac:bob"})])
        self.assertEqual([(e["request_id"], e["basis"]) for e in group_session(es, "anchor")],
                         [("my-recon", "ip"), ("login", "login"), ("anchor", "cookie")])

    def test_other_gateway_logs_are_not_mixed(self):
        """같은 ES에 여러 PC가 보내도 기준 요청과 같은 Filebeat(agent.id)의 로그만 본다."""
        mine, theirs = at(1, 0, "/a", "mine", auth=JOHN), at(1, 1, "/b", "theirs", auth=JOHN)
        mine["agent"], theirs["agent"] = {"id": "pc-1"}, {"id": "pc-2"}
        self.assertEqual([e["request_id"] for e in group_session(FakeES([mine, theirs]), "mine")], ["mine"])


class SameIpTests(unittest.TestCase):
    """#224: 모두 IP가 같아도(NAT, 로컬 Docker) 연결 지문과 User-Agent로 다른 사람을 가른다.
    두 시험 모두 jane이 john보다 먼저 같은 IP로 로그인해서, IP만으로는 john의 정찰을 붙일 수 없는 상황이다."""

    def test_same_connection_links_recon_even_when_ip_chain_stops(self):
        es = FakeES([at(1, 0, "/products", "john-recon", conn="hmac:c1"),
                     at(1, 1, "/login", "jane-login", method="POST", body={"token": JANE}, conn="hmac:c2"),
                     at(1, 2, "/login", "login", method="POST", body={"token": JOHN}, conn="hmac:c1"),
                     at(1, 3, "/users/3", "bola", auth=JOHN, conn="hmac:c1")])
        self.assertEqual([(e["request_id"], e["basis"]) for e in group_session(es, "bola")],
                         [("john-recon", "connection"), ("login", "login"), ("bola", "token")])

    def test_other_user_agent_does_not_stop_or_join_ip_chain(self):
        es = FakeES([at(1, 0, "/products", "john-recon", ua="hmac:curl"),
                     at(1, 1, "/products", "jane-recon", ua="hmac:browser"),
                     at(1, 1, "/login", "jane-login", method="POST", body={"token": JANE}, ua="hmac:browser"),
                     at(1, 2, "/login", "login", method="POST", body={"token": JOHN}, ua="hmac:curl"),
                     at(1, 3, "/users/3", "bola", auth=JOHN, ua="hmac:curl")])
        self.assertEqual([(e["request_id"], e["basis"]) for e in group_session(es, "bola")],
                         [("john-recon", "ip"), ("login", "login"), ("bola", "token")])


class AfterLoginTests(unittest.TestCase):
    def test_recon_never_includes_requests_after_login_in_same_second(self):
        """#224 시험: 로그인과 같은 초에 뒤이어 온 비로그인 요청(다음 사람의 정찰)이 붙었다. 파일 순서로 뒤면 뺀다."""
        before, login, after = (at(1, 0, "/p", "before"), at(1, 0, "/login", "login", method="POST", body={"token": JOHN}),
                                at(1, 0, "/p", "after"))
        anchor = at(1, 1, "/users/3", "bola", auth=JOHN)
        for n, item in enumerate((before, login, after, anchor)):
            item["log"] = {"offset": n}
        self.assertEqual([e["request_id"] for e in group_session(FakeES([before, login, after, anchor]), "bola")],
                         ["before", "login", "bola"])


class OrderTests(unittest.TestCase):
    def test_same_second_keeps_file_order(self):
        """게이트웨이 시각은 초 단위다. 같은 초면 파일에 쓴 순서(log.offset)를 따른다."""
        second, first = doc(5, "/b", "b", auth=JOHN), doc(5, "/a", "a", auth=JOHN)
        second["log"], first["log"] = {"offset": 200}, {"offset": 100}
        self.assertEqual([e["request_id"] for e in group_session(FakeES([second, first]), "b")], ["a", "b"])


class NoLoginTests(unittest.TestCase):
    def test_token_without_login_adds_no_ip_requests(self):
        es = FakeES([doc(10, "/x", "anon"), doc(11, "/y", "t", auth=JOHN)])
        self.assertEqual([e["request_id"] for e in group_session(es, "t")], ["t"])

    def test_anonymous_anchor_groups_by_ip_within_window(self):
        es = FakeES([doc(0, "/x", "far", ip="hmac:a"), doc(40, "/x", "near", ip="hmac:a"),
                     doc(41, "/y", "anchor", ip="hmac:a"), doc(42, "/z", "other-ip", ip="hmac:b"),
                     doc(43, "/w", "logged-in", ip="hmac:a", auth=JOHN)])
        events = group_session(es, "anchor")
        self.assertEqual([(e["request_id"], e["basis"]) for e in events], [("near", "ip"), ("anchor", "ip")])


class RecordTests(unittest.TestCase):
    def test_wrapped_scalar_body_is_unwrapped(self):
        source = doc(0, "/x", "r", body={"_value": [1, 2]})
        self.assertEqual(to_record(source)["response"]["body"]["content"], [1, 2])


if __name__ == "__main__":
    unittest.main()
