"""세션 요약(#215): 32KB 이내 요약 포맷, 가명화, 같은 종류 객체 연결, 축약 규칙을 확인한다."""

import io
import json
import unittest
from unittest.mock import patch

from ap_eye.collector.session import group_session
from ap_eye.collector.session_summary import MAX_BYTES, SCHEMA, main, summarize_session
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


if __name__ == "__main__":
    unittest.main()
