"""인벤토리 변경 이력(#72): 명세 추가·변경·삭제, 트래픽 첫 관측, 사라짐."""

import datetime
import os
import unittest
from unittest import mock

from ap_eye.inventory.openapi import import_spec
from ap_eye.inventory.store import connect, get_api, list_changes, mark_gone
from ap_eye.inventory.traffic import record_traffic
from ap_eye.tests.test_inventory_store import DSN, database_up

OK = {"200": {"description": "ok"}}


def spec(paths: dict) -> dict:
    return {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths}


def item(id_type: str) -> dict:
    return {"get": {"parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": id_type}}],
                    "responses": OK}}


V1 = spec({"/a/{id}": item("integer"), "/b": {"get": {"responses": OK}}, "/d": {"get": {"responses": OK}}})
V2 = spec({"/a/{id}": item("string"), "/c": {"get": {"responses": OK}}})


def event(path: str, time: str = "2026-10-30T04:00:00Z") -> dict:
    return {"method": "GET", "path": path, "time": time, "status": 200}


def changes(conn) -> list[tuple]:
    return [(row["api_id"], row["change"]) for row in list_changes(conn)]


@unittest.skipUnless(database_up(), f"PostgreSQL not reachable at {DSN}; run docker compose up -d --wait in src/")
class HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = connect(DSN)
        self.conn.execute("TRUNCATE apis, api_changes")

    def tearDown(self) -> None:
        self.conn.close()

    def test_two_spec_versions_leave_added_changed_removed(self) -> None:
        import_spec(self.conn, V1)
        record_traffic(self.conn, [event("/d")])  # /d는 명세에서 빠져도 트래픽 행으로 남아야 한다
        self.conn.execute("TRUNCATE api_changes")
        import_spec(self.conn, V2)
        self.assertEqual(sorted(changes(self.conn)), [
            ("GET /a/{id}", "changed"), ("GET /b", "removed"), ("GET /c", "added"), ("GET /d", "removed"),
        ])
        changed = list_changes(self.conn, "GET /a/{id}")[0]["detail"]
        self.assertEqual(changed["before"]["parameters"][0]["schema"], {"type": "integer"})
        self.assertEqual(changed["after"]["parameters"][0]["schema"], {"type": "string"})
        self.assertIsNone(get_api(self.conn, "GET /b"))  # 명세에만 있던 행은 지운다(이력은 남음)
        d = get_api(self.conn, "GET /d")
        self.assertEqual((d["sources"], d["status"]), (["traffic"], "traffic_only"))

    def test_same_spec_again_leaves_no_history(self) -> None:
        import_spec(self.conn, V1)
        self.conn.execute("TRUNCATE api_changes")
        import_spec(self.conn, V1)
        self.assertEqual(changes(self.conn), [])

    def test_new_api_in_traffic_is_observed_once(self) -> None:
        import_spec(self.conn, V1)
        self.conn.execute("TRUNCATE api_changes")
        record_traffic(self.conn, [event("/a/1"), event("/x/9")])
        record_traffic(self.conn, [event("/a/2", "2026-10-30T05:00:00Z"), event("/x/8")])
        self.assertEqual(changes(self.conn), [("GET /a/{id}", "observed"), ("GET /x/{id}", "observed")])
        self.assertEqual(list_changes(self.conn, "GET /x/{id}")[0]["detail"], {"first_seen": "2026-10-30T04:00:00Z"})

    def test_gone_after_configured_idle_time(self) -> None:
        record_traffic(self.conn, [event("/a/1", "2026-10-01T00:00:00Z"), event("/b", "2026-10-25T00:00:00Z")])
        now = datetime.datetime(2026, 11, 1, tzinfo=datetime.timezone.utc)
        self.assertEqual(mark_gone(self.conn, now), ["GET /a/{id}"])  # 기본 30일
        self.assertEqual(mark_gone(self.conn, now), [])  # 한 번만 남긴다
        self.assertEqual(mark_gone(self.conn, now, after_days=5), ["GET /b"])
        with mock.patch.dict(os.environ, {"AP_EYE_GONE_AFTER_DAYS": "60"}):
            self.conn.execute("TRUNCATE api_changes")
            self.assertEqual(mark_gone(self.conn, now), [])

    def test_seen_again_then_idle_again_is_gone_again(self) -> None:
        record_traffic(self.conn, [event("/a/1", "2026-09-01T00:00:00Z")])
        mark_gone(self.conn, datetime.datetime(2026, 10, 15, tzinfo=datetime.timezone.utc))
        record_traffic(self.conn, [event("/a/1", "2026-10-20T00:00:00Z")])
        self.assertEqual(mark_gone(self.conn, datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)), ["GET /a/{id}"])
        self.assertEqual([row["change"] for row in list_changes(self.conn)], ["observed", "gone", "gone"])


if __name__ == "__main__":
    unittest.main()
