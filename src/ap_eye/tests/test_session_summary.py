"""세션 요약(#215): 32KB 이내 요약 포맷, 가명화, 같은 종류 객체 연결, 축약 규칙을 확인한다."""

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.collector.session import group_session
from ap_eye.collector.session_summary import MAX_BYTES, MAX_FIELDS, MAX_LIST_IDS, SCHEMA, main, summarize_session
from ap_eye.screening.ownership import Ownership
from ap_eye.tests.test_collector_session import JANE, JOHN, FakeES, at, doc


def _size(summary: dict) -> int:
    return len(json.dumps(summary, ensure_ascii=False).encode("utf-8"))


class VulnShopSummaryTests(unittest.TestCase):
    """VulnShop 흐름: 정찰 2건 → login(token=JOHN, user.id=2) → 본인 조회 → 타인 조회(anchor), jane 섞임."""

    @classmethod
    def setUpClass(cls):
        cls.es = FakeES([
            doc(10, "/api/users", "r1", body=[{"id": 1, "name": "alice"}, {"id": 3, "name": "jane"}], conn="hmac:c1"),
            doc(11, "/api/products/2", "r2", body={"id": 2, "owner": "john"}, conn="hmac:c1"),
            doc(12, "/api/users/2", "jane-1", auth=JANE, ip="hmac:ip-jane", body={"id": 2}),
            doc(13, "/api/auth/login", "login", method="POST",
                body={"message": "ok", "data": {"access_token": JOHN},
                      "user": {"id": 2, "role": "user", "email": "john@example.com"}},
                conn="hmac:c1"),
            doc(14, "/api/users/2", "me", auth=JOHN, body={"id": 2, "owner": "john", "email": "john@example.com"}),
            doc(14, "/api/users/3", "jane-2", auth=JANE, ip="hmac:ip-jane", body={"id": 3}),
            doc(15, "/api/users/3", "anchor", auth=JOHN,
                body={"id": 3, "owner": "jane", "email": "jane@example.com", "visibility": "private"}),
        ])
        cls.events = group_session(cls.es, "anchor")
        cls.summary = summarize_session(cls.events)

    def test_flow_and_phases_show_recon_auth_object(self):
        self.assertEqual(self.summary["schema_version"], SCHEMA)
        self.assertEqual(self.summary["flow"], [["recon", 2], ["auth", 1], ["object", 2]])
        self.assertEqual([e["phase"] for e in self.summary["events"]],
                         ["recon", "recon", "auth", "object", "object"])
        self.assertEqual(self.summary["counts"],
                         {"total": 5, "kept": 5, "phases": {"recon": 2, "auth": 1, "object": 2}})

    def test_actor_login_ids_are_pseudonymized_and_comparable(self):
        a1 = self.summary["actors"]["A1"]
        self.assertEqual(a1["login_seq"], 3)
        self.assertEqual(a1["ids"]["user.role"], "user")
        self.assertTrue(a1["ids"]["user.id"].startswith("V"))
        self.assertNotIn("user.email", a1["ids"])
        self.assertEqual(self.summary["events"][2]["resp"]["issues"], "A1")
        me = self.summary["events"][3]
        anchor = self.summary["events"][4]
        # 본인 객체는 로그인 user.id와 같은 가명, 타인 객체와 소유자는 다른 가명이다
        self.assertEqual(me["object"], a1["ids"]["user.id"])
        self.assertNotEqual(anchor["object"], a1["ids"]["user.id"])
        self.assertNotEqual(me["resp"]["fields"]["owner"], anchor["resp"]["fields"]["owner"])

    def test_anchor_object_and_same_kind_from_link(self):
        me = self.summary["events"][3]
        anchor = self.summary["events"][4]
        self.assertEqual(anchor["seq"], self.summary["anchor_seq"])
        self.assertEqual(anchor["path"], "/api/users/{id}")
        self.assertEqual(me["from"], {"seq": 3, "field": "user.id"})
        self.assertEqual(anchor["from"], {"seq": 1, "field": "[]"})
        self.assertEqual(anchor["resp"]["fields"]["visibility"], "private")

    def test_no_raw_pii_or_hmac_in_summary_and_deterministic(self):
        raw = json.dumps(self.summary, ensure_ascii=False)
        for forbidden in ("hmac:", "john@example.com", "jane@example.com", "john", "jane", "alice"):
            self.assertNotIn(forbidden, raw)
        self.assertEqual(self.summary, summarize_session(self.events))


class ReviewRegressionTests(unittest.TestCase):
    """PR #247 리뷰 반영: 쿼리 원문·이메일·원시 값 제거 및 소유자/타 리소스 오연결 방지."""

    def test_query_raw_and_email_and_raw_owner_are_excluded_or_pseudonymized(self):
        es = FakeES([
            doc(10, "/signin", "login", method="POST", set_cookie={"memos_session": "hmac:bob"},
                body={"user": {"id": 7, "email": "bob@example.com"}}),
            doc(11, "/api/memo", "anchor", method="POST", cookie={"memos_session": "hmac:bob"},
                body={"id": 9, "creatorId": 8, "email": "alice@example.com", "visibility": "PRIVATE"}),
        ])
        es.hits[1]["_source"]["url"]["query"] = "memoId=9&email=secret@example.com&q=private_note"
        es.hits[1]["_source"]["ap_eye"]["request"]["body"] = {
            "logged": "full", "content": {"creatorId": 8, "email": "req@example.com", "visibility": "PRIVATE"}
        }
        events = group_session(es, "anchor")
        summary = summarize_session(events)
        raw = json.dumps(summary, ensure_ascii=False)
        for leaked in ("secret@example.com", "private_note", "bob@example.com", "alice@example.com", "req@example.com"):
            self.assertNotIn(leaked, raw)
        anchor = summary["events"][1]
        self.assertNotIn("query", anchor)
        self.assertEqual(anchor["object"], anchor["resp"]["fields"]["id"])
        self.assertEqual(anchor["resp"]["fields"]["visibility"], "private")
        self.assertEqual(anchor["req"]["fields"]["creatorId"], anchor["resp"]["fields"]["creatorId"])
        self.assertEqual(anchor["req"]["fields"]["visibility"], "private")

    def test_reviewed_string_path_parameter_is_pseudonymized_as_object(self):
        events = [{
            "time": "2026-12-14T00:00:00Z", "method": "GET", "path": "/api/user/Alice",
            "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
            "response": {"logged": "full", "content": {"data": {"username": "Alice"}}},
        }]
        summary = summarize_session(events, ownership={
            "owners": {"GET /api/user/{username}": {
                "owner": "/data/username", "read_access": "authenticated",
            }},
        })
        anchor = summary["events"][0]
        self.assertEqual(anchor["path"], "/api/user/{id}")
        self.assertRegex(anchor["object"], r"^V\d+$")
        self.assertEqual(anchor["phase"], "object")
        self.assertNotIn("Alice", json.dumps(summary, ensure_ascii=False))

        nested = summarize_session([{
            **events[0], "path": "/api/users/Alice/posts",
        }], ownership={
            "owners": {"GET /api/users/{username}/posts": {
                "owner": "/data/username", "read_access": "authenticated",
            }},
        })["events"][0]
        self.assertEqual(nested["path"], "/api/users/{id}/posts")
        self.assertNotIn("object", nested)
        self.assertNotIn("Alice", json.dumps(nested, ensure_ascii=False))

    def test_reviewed_path_is_masked_even_when_query_supplies_object(self):
        for username in ("Alice", "alice@example.test"):
            for suffix in ("", "/posts"):
                with self.subTest(username=username, suffix=suffix):
                    event = {
                        "time": "2026-12-14T00:00:00Z", "method": "GET",
                        "path": f"/api/users/{username}{suffix}", "query": "username=bob",
                        "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                    }
                    route = "GET /api/users/{username}" + suffix
                    summary = summarize_session([event], ownership={
                        "owners": {route: {"query": "username", "owner_only": True}},
                    })
                    item = summary["events"][0]
                    self.assertEqual(item["path"], "/api/users/{id}" + suffix)
                    self.assertEqual(item["object"], item["resp"]["owners"][0])
                    self.assertNotIn(username, json.dumps(summary))

    def test_reviewed_path_masks_parameter_alongside_numeric_path_id(self):
        for route in ("GET /api/users/{username}/posts/{post_id}", "GET /api/users/{username}/posts/123"):
            with self.subTest(route=route):
                event = {
                    "time": "2026-12-14T00:00:00Z", "method": "GET",
                    "path": "/api/users/Alice/posts/123", "query": "username=bob",
                    "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                }
                summary = summarize_session([event], ownership={
                    "owners": {route: {"query": "username", "owner_only": True}},
                })
                item = summary["events"][0]
                self.assertEqual(item["path"], "/api/users/{id}/posts/{id}")
                self.assertRegex(item["object"], r"^V\d+$")
                self.assertNotEqual(item["object"], item["resp"]["owners"][0])
                raw = json.dumps(summary, ensure_ascii=False)
                self.assertNotIn("Alice", raw)
                self.assertNotIn("bob", raw)
                self.assertNotIn("123", json.dumps(summary["events"], ensure_ascii=False))

    def test_from_excludes_owner_ids_and_different_resource_kinds(self):
        events = [
            {
                "time": "2026-11-22T01:00:00Z", "method": "GET", "path": "/api/memos/10",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"id": 10, "ownerId": 7, "creatorId": 7}},
            },
            {
                "time": "2026-11-22T01:00:10Z", "method": "GET", "path": "/api/products",
                "status": 200, "basis": "ip",
                "response": {"logged": "full", "content": [{"id": 7}]},
            },
            {
                "time": "2026-11-22T01:00:20Z", "method": "GET", "path": "/api/orders/7",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"id": 7, "productId": 8}},
            },
            {
                "time": "2026-11-22T01:00:30Z", "method": "GET", "path": "/api/products/7",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"id": 7}},
            },
            {
                "time": "2026-11-22T01:00:40Z", "method": "GET", "path": "/api/products/8",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"id": 8}},
            },
        ]
        summary = summarize_session(events)
        by_seq = {e["seq"]: e for e in summary["events"]}
        # seq 3 (/api/orders/7): ownerId=7(소유자 번호)과 /api/products의 id=7(다른 리소스) 모두 연결하면 안 된다
        self.assertNotIn("from", by_seq[3])
        # seq 4 (/api/products/7): 같은 리소스 /api/products 목록(seq 2)과 연결된다
        self.assertEqual(by_seq[4]["from"], {"seq": 2, "field": "[]"})
        # seq 5 (/api/products/8): seq 3의 productId=8(같은 종류 객체 ID)과 연결된다
        self.assertEqual(by_seq[5]["from"], {"seq": 3, "field": "productId"})


class BudgetAndCompactionTests(unittest.TestCase):
    def test_compaction_preserves_anchor_ownership_and_authorization(self):
        from ap_eye.model.stage2 import session_facts

        # Alternating phases make every row mandatory until the final compaction
        # step, including when the default 32 KiB limit is used.
        for budget, count in ((2048, 20), (MAX_BYTES, 160)):
            for owners, is_list, owner_only, expected in (
                (["other-user"], False, True, "denied"),
                (["requester"], False, True, "allowed"),
                (["requester"], True, True, None),
                (["requester", "other-user"], True, True, "denied"),
                (["other-user"], False, False, None),
            ):
                with self.subTest(budget=budget, owners=owners, is_list=is_list, owner_only=owner_only):
                    rule = {"owner": "/writer", "owner_only": owner_only}
                    if is_list:
                        rule["items"] = "/rows"
                    config = {
                        "logins": {"POST /api/auth/login": {"token": "/token", "user": "/memberNo"}},
                        "owners": {"GET /api/docs/{id}": rule},
                    }
                    events = [{
                        "time": "2026-11-27T01:00:00Z", "method": "POST", "path": "/api/auth/login",
                        "status": 200, "basis": "login",
                        "response": {"logged": "full", "content": {"token": JOHN, "memberNo": "requester"}},
                    }]
                    for i in range(1, count + 1):
                        events.append({
                            "time": f"2026-11-27T01:{i // 60:02d}:{i % 60:02d}Z",
                            "method": "GET", "path": "/api/ping" if i % 2 else f"/api/docs/{i}",
                            "status": 200, "actor": JOHN, "basis": "token", "anchor": i == count,
                            "response": {"logged": "full", "content": (
                                {"rows": [{"writer": owner} for owner in owners]}
                                if is_list else {"writer": owners[0]}
                            )},
                        })
                    full = summarize_session(events, ownership=config, max_bytes=1_000_000)
                    summary = summarize_session(events, ownership=config, max_bytes=budget)
                    self.assertLessEqual(_size(summary), budget)
                    self.assertLess(summary["counts"]["kept"], len(events))
                    anchor = next(item for item in summary["events"] if item.get("anchor"))
                    before = full["events"][-1]["resp"]
                    for key in ("owners", "owner_source", "owner_status", "owner_is_other", "owner_only", "read_access", "owner_list"):
                        self.assertEqual((key in anchor["resp"], anchor["resp"].get(key)),
                                         (key in before, before.get(key)), key)
                    facts = session_facts(summary)
                    self.assertEqual(facts, session_facts(full))
                    self.assertEqual(facts.get("authorization"), expected)
                    self.assertEqual(facts["identity"], "confirmed")
                    self.assertEqual(facts["access"], "returned")
                    for raw in ("hmac:", "requester", "other-user"):
                        self.assertNotIn(raw, json.dumps(summary))

    def test_anchor_name_candidates_stay_unconfirmed_after_compaction(self):
        from ap_eye.model.stage2 import session_facts

        events = self._big_session(n_recon=30, n_object=30)
        summary = summarize_session(events, max_bytes=2048)
        anchor = next(item for item in summary["events"] if item.get("anchor"))
        self.assertLessEqual(_size(summary), 2048)
        self.assertTrue(anchor["resp"]["owner_candidates"])
        self.assertEqual(anchor["resp"]["owner_source"], "name")
        self.assertNotIn("owners", anchor["resp"])
        self.assertNotIn("authorization", session_facts(summary))

    def test_budget_cannot_discard_required_anchor_ownership(self):
        event = {
            "time": "2026-11-27T01:00:00Z", "method": "GET", "path": "/api/docs/1",
            "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
            "response": {"logged": "full", "content": {"writer": "other-user"}},
        }
        config = {"owners": {"GET /api/docs/{id}": {"owner": "/writer", "owner_only": True}}}
        minimum = summarize_session([event], ownership=config)
        minimum["events"][0]["resp"].pop("fields")
        with self.assertRaisesRegex(ValueError, "session summary budget too small"):
            summarize_session([event], ownership=config, max_bytes=_size(minimum) - 1)

    def _big_session(self, n_recon=260, n_object=260):
        docs = [
            at(1, 0, "/api/orders", "recon-0", conn="hmac:c1",
               body=[{"id": i, "note": "x" * 200} for i in range(1, 15)]),
        ]
        for i in range(1, n_recon):
            docs.append(at(1, 1 + (i // 60), f"/api/products/{i}", f"recon-{i}", conn="hmac:c1",
                           body={"id": i, "owner": f"user_{i}", "description": "big " * 120,
                                 "user_id": i, "email": f"u{i}@example.com"}))
        docs.append(at(1, 6, "/api/auth/login", "login", method="POST", conn="hmac:c1",
                       body={"token": JOHN, "user": {"id": 2, "email": "john@example.com"}}))
        for i in range(n_object - 1):
            docs.append(at(1, 7 + (i // 60), f"/api/orders/{100 + i}", f"obj-{i}", auth=JOHN,
                           body={"id": 100 + i, "owner_id": 2, "detail": "payload " * 150,
                                 "visibility": "private", "creator": "john"}))
        docs.append(at(1, 15, "/api/orders/12", "anchor", auth=JOHN,
                       body={"id": 12, "owner_id": 9, "visibility": "private", "detail": "secret " * 100}))
        for offset, d in enumerate(docs):
            d["log"] = {"offset": offset}
        from ap_eye.collector.gateway import to_event
        from ap_eye.collector.session import to_record
        events = []
        for d in docs:
            ev = to_event(to_record(d))
            rid = d["http"]["request"]["id"]
            basis = "login" if rid == "login" else "token" if ev["actor"] else "connection"
            ev.update(basis=basis, anchor=(rid == "anchor"))
            events.append(ev)
        return events

    def test_large_session_520_events_fits_32kb_and_preserves_counts(self):
        events = self._big_session()
        self.assertGreater(len(events), 500)
        summary = summarize_session(events)
        self.assertLessEqual(_size(summary), MAX_BYTES)
        self.assertNotIn("hmac:", json.dumps(summary, ensure_ascii=False))
        kept_seqs = {e["seq"] for e in summary["events"]}
        self.assertIn(summary["anchor_seq"], kept_seqs)
        self.assertIn(summary["actors"]["A1"]["login_seq"], kept_seqs)
        omitted_total = sum(g["count"] for g in summary["omitted"])
        self.assertEqual(omitted_total + summary["counts"]["kept"], summary["counts"]["total"])

    def test_small_max_bytes_is_respected(self):
        events = self._big_session(n_recon=30, n_object=30)
        summary = summarize_session(events, max_bytes=4096)
        self.assertLessEqual(_size(summary), 4096)
        self.assertTrue(any(e.get("anchor") for e in summary["events"]))

    def test_too_small_max_bytes_raises(self):
        events = self._big_session(n_recon=5, n_object=5)
        with self.assertRaises(ValueError):
            summarize_session(events, max_bytes=200)

    def test_distinct_paths_trigger_step3_priority_compaction(self):
        events = []
        for i in range(150):
            events.append({
                "time": f"2026-11-22T01:00:{i % 60:02d}Z",
                "method": "GET",
                "path": f"/api/r{i}/info",
                "status": 200,
                "basis": "ip",
            })
        events.append({
            "time": "2026-11-22T01:03:00Z",
            "method": "POST",
            "path": "/api/auth/login",
            "status": 200,
            "basis": "login",
            "response": {"logged": "full", "content": {"token": JOHN, "user": {"id": 2}}},
        })
        for i in range(150):
            events.append({
                "time": f"2026-11-22T01:04:{i % 60:02d}Z",
                "method": "GET",
                "path": f"/api/res{i}/10",
                "status": 200,
                "actor": JOHN,
                "basis": "token",
                "anchor": i == 149,
                "response": {"logged": "full", "bytes": 500, "content": {"id": 10, "owner": "jane"}},
            })
        summary = summarize_session(events)
        self.assertLessEqual(_size(summary), MAX_BYTES)
        self.assertGreater(summary["counts"]["kept"], 10)
        self.assertEqual(sum(g["count"] for g in summary["omitted"]) + summary["counts"]["kept"],
                         summary["counts"]["total"])

    def test_must_heavy_session_triggers_step4_strip_and_must_drop(self):
        events = []
        for i in range(60):
            events.append({
                "time": f"2026-11-22T01:{i // 60:02d}:{i % 60:02d}Z",
                "method": "GET",
                "path": "/api/ping" if i % 2 == 0 else f"/api/users/{i}",
                "status": 200,
                "actor": JOHN,
                "basis": "token",
                "anchor": i == 59,
                "response": {"logged": "full", "bytes": 100, "content": {"id": i, "owner": "x" * 60}},
            })
        summary = summarize_session(events, max_bytes=2048)
        self.assertLessEqual(_size(summary), 2048)
        self.assertTrue(any(e.get("anchor") for e in summary["events"]))


class ActorSummaryTests(unittest.TestCase):
    config = {
        "selves": {"GET /api/profile": {"user": "/memberNo"}},
        "owners": {"GET /api/docs/{id}": {"owner": "/writer", "owner_only": True}},
    }

    @staticmethod
    def _row(i, path, body, *, anchor=False):
        return {
            "time": f"2026-11-27T01:{i // 60:02d}:{i % 60:02d}Z",
            "method": "GET", "path": path, "status": 200, "anchor": anchor,
            "actor": "memos_session=hmac:example", "basis": "cookie",
            "response": {"logged": "full", "content": body},
        }

    def test_configured_profile_takes_priority_over_earlier_cookie(self):
        issued = {
            "time": "2026-11-27T01:00:00Z", "method": "POST", "path": "/api/signin",
            "status": 200, "basis": "login",
            "response": {"logged": "full", "set_cookie": {"memos_session": "hmac:example"}},
        }
        profile = self._row(1, "/api/profile", {"memberNo": 10})
        anchor = self._row(2, "/api/docs/1", {"writer": 10}, anchor=True)
        later = self._row(3, "/api/profile", {"memberNo": 20})
        summary = summarize_session([issued, profile, anchor, later], ownership=self.config)
        actor = summary["actors"]["A1"]
        self.assertEqual(actor["login_seq"], 2)
        self.assertEqual(actor["source"], "config")
        self.assertEqual(actor["user"], summary["events"][2]["resp"]["owners"][0])

        # A profile recorded only after the anchor cannot upgrade the earlier observation.
        fallback = summarize_session([issued, anchor, later], ownership=self.config)
        self.assertEqual(fallback["actors"]["A1"], {"login_seq": 1, "ids": {}})
        self.assertEqual(summarize_session([anchor, later], ownership=self.config)["actors"], {})

    def test_latest_configured_profile_through_anchor_is_used(self):
        events = [
            self._row(0, "/api/profile", {"memberNo": 10}),
            self._row(1, "/api/profile", {"memberNo": 20}),
            self._row(2, "/api/docs/1", {"writer": 20}, anchor=True),
            self._row(3, "/api/profile", {"memberNo": 30}),
        ]
        summary = summarize_session(events, ownership=self.config)
        actor = summary["actors"]["A1"]
        self.assertEqual(actor["login_seq"], 2)
        self.assertEqual(actor["user"], summary["events"][2]["resp"]["owners"][0])

    def test_compaction_keeps_the_profile_linked_to_the_anchor(self):
        from ap_eye.model.stage2 import session_facts

        for budget, count in ((2048, 20), (24576, 160), (MAX_BYTES, 160)):
            with self.subTest(budget=budget):
                events = [self._row(0, "/api/profile", {"memberNo": 10})]
                for i in range(1, count + 1):
                    if i % 2:
                        events.append(self._row(i, "/api/ping", {"ok": True}))
                    else:
                        events.append(self._row(i, f"/api/docs/{i}", {"writer": 10}, anchor=i == count))
                full = summarize_session(events, ownership=self.config, max_bytes=1_000_000)
                small = summarize_session(events, ownership=self.config, max_bytes=budget)
                self.assertLessEqual(_size(small), budget)
                self.assertLess(small["counts"]["kept"], len(events))
                self.assertEqual(small["actors"], full["actors"])
                self.assertIn(1, [row["seq"] for row in small["events"]])
                self.assertEqual(session_facts(small), session_facts(full))

    def test_budget_cannot_discard_the_only_configured_profile(self):
        events = [
            self._row(0, "/api/profile", {"memberNo": 10}),
            self._row(1, "/api/docs/1", {"writer": 10}, anchor=True),
        ]
        minimum = summarize_session(events, ownership=self.config)
        minimum.pop("relations", None)
        for row in minimum["events"]:
            row["resp"].pop("fields", None)
        limit = _size(minimum)
        self.assertEqual(summarize_session(events, ownership=self.config, max_bytes=limit), minimum)
        with self.assertRaisesRegex(ValueError, "session summary budget too small"):
            summarize_session(events, ownership=self.config, max_bytes=limit - 1)


class EdgeCaseTests(unittest.TestCase):
    def test_empty_and_validation(self):
        empty = summarize_session([])
        self.assertEqual(empty["events"], [])
        self.assertIsNone(empty["anchor_seq"])
        self.assertEqual(empty["counts"]["total"], 0)
        for bad in ("not-a-list", [{"method": "GET", "path": "/", "status": 200}],
                    [{"time": "2026-11-22T01:00:00Z", "path": "/", "status": 200}],
                    [{"time": "2026-11-22T01:00:00Z", "method": "GET", "status": 200}],
                    [{"time": "2026-11-22T01:00:00Z", "method": "GET", "path": "/"}]):
            with self.assertRaises(ValueError):
                summarize_session(bad)

    def test_flow_truncated_and_cli_main(self):
        events = []
        for i in range(40):
            is_auth = i % 2 == 0
            events.append({
                "time": f"2026-11-22T01:00:{i:02d}Z",
                "method": "POST" if is_auth else "GET",
                "path": "/login" if is_auth else f"/api/users/{i}",
                "status": 200,
                "actor": JOHN,
                "basis": "login" if is_auth else "token",
                "anchor": i == 39,
            })
        summary = summarize_session(events)
        self.assertTrue(summary.get("flow_truncated"))
        self.assertEqual(len(summary["flow"]), 32)

        buf_out, buf_err = io.StringIO(), io.StringIO()
        with patch("ap_eye.collector.session_summary.es_search", return_value=lambda b: []), \
             patch("ap_eye.collector.session_summary.group_session", return_value=events[:3]), \
             patch("sys.stdout", buf_out), patch("sys.stderr", buf_err):
            code = main(["req-1", "--max-bytes", "8192"])
        self.assertEqual(code, 0)
        parsed = json.loads(buf_out.getvalue())
        self.assertEqual(parsed["schema_version"], SCHEMA)
        self.assertIn("summary_bytes=", buf_err.getvalue())


EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


class OwnershipConfigSummaryTests(unittest.TestCase):
    """#259: 운영 소유자 설정(AP_EYE_OWNERSHIP) 우선 추출, 이름 기반 후보 구분, owner_is_other 및 안전장치."""

    @staticmethod
    def _nonstandard_events():
        return [
            {
                "time": "2026-11-27T01:00:00Z", "method": "POST", "path": "/api/signin",
                "status": 200, "basis": "login",
                "response": {"logged": "full", "content": {"jwt": JOHN, "memberNo": 10}},
            },
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/docs/1",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"id": 1, "writer": 10}},
            },
            {
                "time": "2026-11-27T01:00:20Z", "method": "GET", "path": "/api/docs/2",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"id": 2, "writer": 20}},
            },
        ]

    @staticmethod
    def _nonstandard_config():
        return {
            "owners": {"GET /api/docs/{id}": {"owner": "/writer"}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/memberNo"}},
        }

    def test_nonstandard_owner_writer_and_member_no_before_and_after_config(self):
        events = self._nonstandard_events()
        without_cfg = summarize_session(events)
        self.assertEqual(without_cfg["actors"]["A1"]["ids"], {})
        self.assertNotIn("user", without_cfg["actors"]["A1"])
        self.assertNotIn("owners", without_cfg["events"][1].get("resp", {}))
        self.assertNotIn("owners", without_cfg["events"][2].get("resp", {}))
        self.assertNotIn("owner_candidates", without_cfg["events"][2].get("resp", {}))
        self.assertNotIn("writer", without_cfg["events"][2]["resp"]["fields"])

        cfg = self._nonstandard_config()
        with_cfg = summarize_session(events, ownership=cfg)
        a1 = with_cfg["actors"]["A1"]
        self.assertEqual(a1["login_seq"], 1)
        self.assertEqual(a1["source"], "config")
        self.assertTrue(a1["user"].startswith("V"))
        self.assertEqual(a1["ids"]["/memberNo"], a1["user"])
        self.assertEqual(with_cfg["events"][0]["resp"]["issues"], "A1")
        self.assertEqual(with_cfg["ownership_revision"], Ownership(cfg).revision)

        own_resp = with_cfg["events"][1]["resp"]
        other_resp = with_cfg["events"][2]["resp"]
        self.assertEqual(own_resp["owner_source"], "config")
        self.assertEqual(own_resp["owner_status"], "ok")
        self.assertEqual(own_resp["owner_is_other"], 0)
        self.assertEqual(own_resp["owners"], [a1["user"]])
        self.assertEqual(own_resp["fields"]["writer"], a1["user"])

        self.assertEqual(other_resp["owner_source"], "config")
        self.assertEqual(other_resp["owner_status"], "ok")
        self.assertEqual(other_resp["owner_is_other"], 1)
        self.assertEqual(other_resp["owners"], [other_resp["fields"]["writer"]])
        self.assertNotEqual(other_resp["owners"][0], a1["user"])

        raw = json.dumps(with_cfg, ensure_ascii=False)
        for secret in (JOHN, "hmac:", '"10"', '"20"'):
            self.assertNotIn(secret, raw)

    def test_mixed_session_uses_config_for_configured_api_and_name_candidate_for_unconfigured(self):
        cfg = {
            "owners": {"GET /api/docs/{id}": {"owner": "/writer"}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/memberNo"}},
        }
        events = [
            *self._nonstandard_events()[:2],
            {
                "time": "2026-11-27T01:00:30Z", "method": "GET", "path": "/api/notes/5",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"id": 5, "creatorId": 77}},
            },
        ]
        summary = summarize_session(events, ownership=cfg)
        doc_resp = summary["events"][1]["resp"]
        note_resp = summary["events"][2]["resp"]
        self.assertEqual(doc_resp["owner_source"], "config")
        self.assertEqual(doc_resp["owner_is_other"], 0)
        self.assertEqual(note_resp["owner_source"], "name")
        self.assertEqual(note_resp["owner_candidates"], [note_resp["fields"]["creatorId"]])
        self.assertNotIn("owners", note_resp)
        self.assertNotIn("owner_is_other", note_resp)
        self.assertNotIn("owner_status", note_resp)
        self.assertNotIn("owner_only", note_resp)

    def test_vulnshop_regression_with_and_without_example_config(self):
        cfg = json.loads((EXAMPLES / "ownership-vulnshop.json").read_text(encoding="utf-8"))
        events = [
            {
                "time": "2026-11-27T02:00:00Z", "method": "POST", "path": "/api/auth/login",
                "status": 200, "basis": "login",
                "response": {"logged": "full", "content": {"token": JOHN, "user": {"id": 2, "email": "john@x.test"}}},
            },
            {
                "time": "2026-11-27T02:00:10Z", "method": "GET", "path": "/api/users/2",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"user": {"id": 2, "email": "john@x.test"}}},
            },
            {
                "time": "2026-11-27T02:00:20Z", "method": "GET", "path": "/api/users/3",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"user": {"id": 3, "email": "jane@x.test"}}},
            },
            {
                "time": "2026-11-27T02:00:30Z", "method": "GET", "path": "/api/orders",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"orders": [{"id": 10, "user_id": 2}, {"id": 11, "user_id": 5}]}},
            },
        ]
        fallback = summarize_session(events)
        self.assertEqual(fallback["events"][1]["resp"]["owner_source"], "name")
        self.assertEqual(fallback["events"][1]["resp"]["owner_candidates"],
                         [fallback["events"][1]["resp"]["fields"]["user.id"]])
        self.assertNotIn("owners", fallback["events"][1]["resp"])
        self.assertNotIn("owners", fallback["events"][3]["resp"])
        self.assertNotIn("owner_candidates", fallback["events"][3]["resp"])

        configured = summarize_session(events, ownership=cfg)
        a1 = configured["actors"]["A1"]
        self.assertEqual(a1["source"], "config")
        self.assertEqual(configured["events"][1]["resp"]["owner_is_other"], 0)
        self.assertEqual(configured["events"][1]["resp"]["owners"], [a1["user"]])
        self.assertTrue(configured["events"][1]["resp"]["owner_only"])
        self.assertEqual(configured["events"][2]["resp"]["owner_is_other"], 1)
        orders_resp = configured["events"][3]["resp"]
        self.assertEqual(orders_resp["owner_source"], "config")
        self.assertEqual(orders_resp["owner_status"], "ok")
        self.assertEqual(orders_resp["owner_is_other"], 1)
        self.assertEqual(len(orders_resp["owners"]), 2)
        self.assertIn(a1["user"], orders_resp["owners"])
        self.assertNotIn("owner_only", orders_resp)
        dumped = json.dumps(configured, ensure_ascii=False)
        for forbidden in ("john@x.test", "jane@x.test", "hmac:"):
            self.assertNotIn(forbidden, dumped)

    def test_memos_cookie_login_and_visibility_regression(self):
        cfg = json.loads((EXAMPLES / "ownership-memos.json").read_text(encoding="utf-8"))
        cookie_actor = "memos_session=hmac:alice-s"
        events = [
            {
                "time": "2026-11-27T03:00:00Z", "method": "POST", "path": "/api/auth/signin",
                "status": 200, "basis": "login",
                "response": {
                    "logged": "full",
                    "set_cookie": {"memos_session": "hmac:alice-s"},
                    "content": {"data": {"id": 1, "role": "USER"}},
                },
            },
            {
                "time": "2026-11-27T03:00:10Z", "method": "GET", "path": "/api/memo",
                "status": 200, "actor": cookie_actor, "basis": "cookie",
                "response": {
                    "logged": "full",
                    "content": {"data": [{"id": 10, "creatorId": 2, "visibility": "PUBLIC"},
                                         {"id": 11, "creatorId": 3, "visibility": "PRIVATE"}]},
                },
            },
            {
                "time": "2026-11-27T03:00:20Z", "method": "GET", "path": "/api/memo/1",
                "status": 200, "actor": cookie_actor, "basis": "cookie",
                "response": {"logged": "full", "content": {"data": {"id": 1, "creatorId": 1, "visibility": "PRIVATE"}}},
            },
            {
                "time": "2026-11-27T03:00:30Z", "method": "GET", "path": "/api/memo/4",
                "status": 200, "actor": cookie_actor, "basis": "cookie",
                "response": {"logged": "full", "content": {"data": {"id": 4, "creatorId": 2, "visibility": "PUBLIC"}}},
            },
            {
                "time": "2026-11-27T03:00:40Z", "method": "GET", "path": "/api/memo/6",
                "status": 200, "actor": cookie_actor, "basis": "cookie", "anchor": True,
                "response": {"logged": "full", "content": {"data": {"id": 6, "creatorId": 2, "visibility": "PRIVATE"}}},
            },
        ]
        fallback = summarize_session(events)
        self.assertEqual(fallback["actors"]["A1"]["login_seq"], 1)
        self.assertEqual(fallback["events"][0]["resp"]["issues"], "A1")
        self.assertEqual(fallback["events"][4]["resp"]["owner_source"], "name")
        self.assertEqual(fallback["events"][4]["resp"]["owner_candidates"],
                         [fallback["events"][4]["resp"]["fields"]["data.creatorId"]])
        self.assertNotIn("owners", fallback["events"][4]["resp"])
        self.assertEqual(fallback["events"][4]["resp"]["fields"]["data.visibility"], "private")

        configured = summarize_session(events, ownership=cfg)
        a1 = configured["actors"]["A1"]
        self.assertEqual(a1["login_seq"], 1)
        self.assertEqual(a1["source"], "config")
        self.assertEqual(configured["events"][0]["resp"]["issues"], "A1")
        self.assertEqual(configured["events"][1]["resp"]["owner_status"], "ok")
        self.assertEqual(configured["events"][1]["resp"]["owner_is_other"], 1)
        self.assertEqual(len(configured["events"][1]["resp"]["owners"]), 1)  # PUBLIC creatorId=2 제외
        self.assertEqual((configured["events"][2]["resp"]["owner_status"], configured["events"][2]["resp"]["owner_is_other"]), ("ok", 0))
        self.assertEqual(configured["events"][2]["resp"]["owners"], [a1["user"]])
        self.assertEqual((configured["events"][3]["resp"]["owner_status"], configured["events"][3]["resp"]["owners"],
                          configured["events"][3]["resp"]["owner_is_other"]), ("public", [], -1))
        self.assertEqual((configured["events"][4]["resp"]["owner_status"], configured["events"][4]["resp"]["owner_is_other"]), ("ok", 1))
        self.assertNotIn("alice-s", json.dumps(configured, ensure_ascii=False))

    def test_security_and_edge_cases(self):
        cfg = self._nonstandard_config()
        # 1) 위조 토큰은 A1 로그인을 상속하지 않고 owner_is_other == -1 유지
        forged_events = [
            self._nonstandard_events()[0],
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/docs/2",
                "status": 200, "actor": "hmac:forged", "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"id": 2, "writer": 10}},
            },
        ]
        forged = summarize_session(forged_events, ownership=cfg)
        self.assertEqual(forged["events"][1]["resp"]["owner_is_other"], -1)
        self.assertNotIn("A2", forged["actors"])

        # 2) 조회 뒤 로그인은 과거 요청에 쓰지 않는다 (시간 인과 보장)
        late_login = [
            {
                "time": "2026-11-27T01:00:00Z", "method": "GET", "path": "/api/docs/1",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"id": 1, "writer": 10}},
            },
            {
                "time": "2026-11-27T01:00:10Z", "method": "POST", "path": "/api/signin",
                "status": 200, "basis": "login",
                "response": {"logged": "full", "content": {"jwt": JOHN, "memberNo": 10}},
            },
        ]
        self.assertEqual(summarize_session(late_login, ownership=cfg)["events"][0]["resp"]["owner_is_other"], -1)

        # 3) 설정된 쿠키 로그인 응답에 유효한 set_cookie가 없으면 actors 미생성, owner_is_other == -1
        memos_cfg = json.loads((EXAMPLES / "ownership-memos.json").read_text(encoding="utf-8"))
        for bad_set_cookie in (None, {}, {"memos_session": ""}, {"memos_session": "***"}):
            cookie_fail = [
                {
                    "time": "2026-11-27T03:00:00Z", "method": "POST", "path": "/api/auth/signin",
                    "status": 200, "basis": "login",
                    "response": {
                        "logged": "full",
                        **({"set_cookie": bad_set_cookie} if bad_set_cookie is not None else {}),
                        "content": {"data": {"id": 1}},
                    },
                },
                {
                    "time": "2026-11-27T03:00:10Z", "method": "GET", "path": "/api/memo/1",
                    "status": 200, "actor": "memos_session=hmac:alice-s", "basis": "cookie", "anchor": True,
                    "response": {"logged": "full", "content": {"data": {"id": 1, "creatorId": 1, "visibility": "PRIVATE"}}},
                },
            ]
            res = summarize_session(cookie_fail, ownership=memos_cfg)
            self.assertEqual(res["actors"], {})
            self.assertEqual(res["events"][1]["resp"]["owner_is_other"], -1)

        # 4) logged="skipped" -> no_body, 403 -> no_success
        status_cases = [
            self._nonstandard_events()[0],
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/docs/1",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "skipped", "bytes": 40},
            },
            {
                "time": "2026-11-27T01:00:20Z", "method": "GET", "path": "/api/docs/2",
                "status": 403, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "skipped", "bytes": 40},
            },
        ]
        status_summary = summarize_session(status_cases, ownership=cfg)
        self.assertEqual((status_summary["events"][1]["resp"]["owner_status"],
                          status_summary["events"][1]["resp"]["owners"],
                          status_summary["events"][1]["resp"]["owner_is_other"]), ("no_body", [], -1))
        self.assertEqual((status_summary["events"][2]["resp"]["owner_status"],
                          status_summary["events"][2]["resp"]["owners"],
                          status_summary["events"][2]["resp"]["owner_is_other"]), ("no_success", [], -1))

        # 5) 10명 초과 목록에서 중복 제거 후 MAX_LIST_IDS 상한 적용 + 13번째 타인 소유자도 owner_is_other=1 유지
        list_cfg = {
            "owners": {"GET /api/items": {"items": "/items", "owner": "/writer"}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/memberNo"}},
        }
        items = [{"id": i, "writer": 10} for i in range(12)] + [{"id": 99, "writer": 999}]
        dedup_summary = summarize_session([
            self._nonstandard_events()[0],
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/items",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"items": items}},
            },
        ], ownership=list_cfg)
        dedup_resp = dedup_summary["events"][1]["resp"]
        self.assertEqual(len(dedup_resp["owners"]), 2)
        self.assertEqual(dedup_resp["owner_is_other"], 1)

        extra_owners = [{"id": 100 + i, "writer": 200 + i} for i in range(15)]
        many_summary = summarize_session([
            self._nonstandard_events()[0],
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/items",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"items": items + extra_owners}},
            },
        ], ownership=list_cfg)
        many_resp = many_summary["events"][1]["resp"]
        self.assertEqual(len(many_resp["owners"]), MAX_LIST_IDS)
        self.assertEqual(many_resp["owner_is_other"], 1)

        # 6) 깊이 4 설정 소유자와 8개 초과 응답 필드에서도 설정 소유자가 보존된다
        deep_cfg = {
            "owners": {"GET /api/deep/{id}": {"owner": "/a/b/c/writer"}},
            "logins": {"POST /api/signin": {"token": "/jwt", "user": "/memberNo"}},
        }
        many_fields_body = {f"owner_{i}": i for i in range(10)}
        many_fields_body["a"] = {"b": {"c": {"writer": 20}}}
        deep_events = [
            self._nonstandard_events()[0],
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/deep/1",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": many_fields_body},
            },
        ]
        deep_summary = summarize_session(deep_events, ownership=deep_cfg)
        deep_resp = deep_summary["events"][1]["resp"]
        self.assertLessEqual(len(deep_resp["fields"]), MAX_FIELDS)
        self.assertIn("a.b.c.writer", deep_resp["fields"])
        self.assertEqual(deep_resp["owners"], [deep_resp["fields"]["a.b.c.writer"]])
        self.assertEqual(deep_resp["owner_is_other"], 1)

        # 7) selves + query 소유자 규칙에서도 인과 순서를 지켜 owner_is_other를 0/1/-1로 계산한다
        self_query_cfg = {
            "owners": {"GET /api/getNote": {"query": "username", "owner_only": True}},
            "selves": {"GET /api/profile": {"user": "/user/username"}},
        }
        sq_events = [
            {
                "time": "2026-11-27T01:00:00Z", "method": "GET", "path": "/api/getNote", "query": "username=alice",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"note": "before"}},
            },
            {
                "time": "2026-11-27T01:00:05Z", "method": "GET", "path": "/api/profile",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"user": {"username": "alice"}}},
            },
            {
                "time": "2026-11-27T01:00:10Z", "method": "GET", "path": "/api/getNote", "query": "username=alice",
                "status": 200, "actor": JOHN, "basis": "token",
                "response": {"logged": "full", "content": {"note": "mine"}},
            },
            {
                "time": "2026-11-27T01:00:15Z", "method": "GET", "path": "/api/getNote", "query": "username=bob",
                "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "content": {"note": "theirs"}},
            },
        ]
        sq_summary = summarize_session(sq_events, ownership=self_query_cfg)
        self.assertEqual([e["resp"]["owner_is_other"] for e in sq_summary["events"] if "owner_is_other" in e["resp"]],
                         [-1, 0, 1])
        self.assertNotIn("owner_candidates", sq_summary["events"][1]["resp"])
        self.assertNotIn("owner_source", sq_summary["events"][1]["resp"])

    def test_large_and_tight_compaction_with_ownership_stays_within_budget(self):
        cfg = json.loads((EXAMPLES / "ownership-vulnshop.json").read_text(encoding="utf-8"))
        big_events = BudgetAndCompactionTests()._big_session()
        summary = summarize_session(big_events, ownership=Ownership(cfg))
        self.assertLessEqual(_size(summary), MAX_BYTES)
        self.assertNotIn("hmac:", json.dumps(summary, ensure_ascii=False))
        self.assertEqual(summary, summarize_session(big_events, ownership=Ownership(cfg)))

        tight_events = [self._nonstandard_events()[0]] + [
            {
                "time": f"2026-11-27T01:{i // 60:02d}:{i % 60:02d}Z",
                "method": "GET", "path": f"/api/docs/{i}", "status": 200,
                "actor": JOHN, "basis": "token", "anchor": i == 59,
                "response": {"logged": "full", "bytes": 100, "content": {"id": i, "writer": 100 + i}},
            }
            for i in range(1, 60)
        ]
        tight = summarize_session(tight_events, max_bytes=2048, ownership=self._nonstandard_config())
        self.assertLessEqual(_size(tight), 2048)
        self.assertTrue(any(e.get("anchor") for e in tight["events"]))
        self.assertIn("A1", tight["actors"])

    def test_cli_main_supports_ownership_flag_and_env(self):
        events = self._nonstandard_events()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "ownership.json"
            cfg_path.write_text(json.dumps(self._nonstandard_config()), encoding="utf-8")

            buf_out, buf_err = io.StringIO(), io.StringIO()
            with patch("ap_eye.collector.session_summary.es_search", return_value=lambda b: []), \
                 patch("ap_eye.collector.session_summary.group_session", return_value=events), \
                 patch("sys.stdout", buf_out), patch("sys.stderr", buf_err):
                code = main(["req-1", "--ownership", str(cfg_path)])
            self.assertEqual(code, 0)
            parsed = json.loads(buf_out.getvalue())
            self.assertEqual(parsed["actors"]["A1"]["source"], "config")
            self.assertEqual(parsed["events"][2]["resp"]["owner_source"], "config")
            self.assertEqual(parsed["events"][2]["resp"]["owner_is_other"], 1)

            buf_env, buf_env_err = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, {"AP_EYE_OWNERSHIP": str(cfg_path)}), \
                 patch("ap_eye.collector.session_summary.es_search", return_value=lambda b: []), \
                 patch("ap_eye.collector.session_summary.group_session", return_value=events), \
                 patch("sys.stdout", buf_env), patch("sys.stderr", buf_env_err):
                code2 = main(["req-1"])
            self.assertEqual(code2, 0)
            self.assertEqual(json.loads(buf_env.getvalue()), parsed)


if __name__ == "__main__":
    unittest.main()
