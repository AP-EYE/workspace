"""인벤토리 저장소: API당 한 행, 출처 병합, 처음·마지막 관측 시각.

PostgreSQL이 필요하다. ``src/``에서 ``docker compose up -d --wait``를 실행한다. DB가 없으면 통과가 아니라 건너뜀으로 표시된다.
"""

import os
import threading
import unittest

import psycopg

from ap_eye.inventory.store import connect, get_api, list_apis, upsert_api

# 테스트는 표를 비우므로(TRUNCATE) 개발 DB(ap_eye)가 아닌 별도 DB(ap_eye_test)를 쓴다
ADMIN_DSN = os.environ.get("AP_EYE_TEST_DATABASE_URL", "postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye")
DSN = os.environ.get("AP_EYE_TEST_DATABASE_URL", "postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye_test")


def database_up() -> bool:
    try:
        if "AP_EYE_TEST_DATABASE_URL" not in os.environ:
            with psycopg.connect(ADMIN_DSN, connect_timeout=2, autocommit=True) as admin:
                if not admin.execute("SELECT 1 FROM pg_database WHERE datname = 'ap_eye_test'").fetchone():
                    admin.execute("CREATE DATABASE ap_eye_test")
        psycopg.connect(DSN, connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


@unittest.skipUnless(database_up(), f"PostgreSQL not reachable at {DSN}; run docker compose up -d --wait in src/")
class InventoryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = connect(DSN)
        self.conn.execute("TRUNCATE apis")

    def tearDown(self) -> None:
        self.conn.close()

    def test_same_api_twice_keeps_one_row_and_updates_last_seen(self) -> None:
        upsert_api(self.conn, "get", "/records/{id}", "traffic", seen_at="2026-10-28T01:00:00Z")
        upsert_api(self.conn, "GET", "/records/{id}", "traffic", seen_at="2026-10-28T02:00:00Z")
        rows = list_apis(self.conn)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_seen"], "2026-10-28T01:00:00Z")
        self.assertEqual(rows[0]["last_seen"], "2026-10-28T02:00:00Z")

    def test_older_observation_does_not_move_last_seen_back(self) -> None:
        upsert_api(self.conn, "GET", "/a", "traffic", seen_at="2026-10-28T02:00:00Z")
        upsert_api(self.conn, "GET", "/a", "traffic", seen_at="2026-10-28T01:00:00Z")
        api = get_api(self.conn, "GET /a")
        self.assertEqual((api["first_seen"], api["last_seen"]), ("2026-10-28T01:00:00Z", "2026-10-28T02:00:00Z"))

    def test_offset_timestamps_are_stored_as_utc_and_ordered_by_time(self) -> None:
        upsert_api(self.conn, "GET", "/a", "traffic", seen_at="2026-10-28T10:00:00+09:00")
        upsert_api(self.conn, "GET", "/a", "traffic", seen_at="2026-10-28T02:00:00Z")
        api = get_api(self.conn, "GET /a")
        self.assertEqual((api["first_seen"], api["last_seen"]), ("2026-10-28T01:00:00Z", "2026-10-28T02:00:00Z"))

    def test_timestamp_without_timezone_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            upsert_api(self.conn, "GET", "/a", "traffic", seen_at="2026-10-28T10:00:00")

    def test_spec_then_traffic_merges_sources_and_keeps_schema(self) -> None:
        schema = {"parameters": [{"name": "id", "in": "path"}]}
        upsert_api(self.conn, "GET", "/records/{id}", "openapi", schema=schema)
        self.assertIsNone(get_api(self.conn, "GET /records/{id}")["last_seen"])
        upsert_api(self.conn, "GET", "/records/{id}", "traffic", seen_at="2026-10-28T01:00:00Z")
        api = get_api(self.conn, "GET /records/{id}")
        self.assertEqual(api["sources"], ["openapi", "traffic"])
        self.assertEqual(api["schema"], schema)

    def test_host_is_part_of_identity(self) -> None:
        upsert_api(self.conn, "GET", "/a", "traffic", host="api.example.test")
        upsert_api(self.conn, "GET", "/a", "traffic")
        self.assertEqual({row["api_id"] for row in list_apis(self.conn)}, {"GET /a", "GET api.example.test/a"})

    def test_rows_survive_reconnect(self) -> None:
        upsert_api(self.conn, "GET", "/a", "openapi")
        with connect(DSN) as other:
            self.assertEqual(get_api(other, "GET /a")["sources"], ["openapi"])

    def test_concurrent_collectors_lose_nothing(self) -> None:
        def collect(source: str, hours: range) -> None:
            with connect(DSN) as conn:
                for hour in hours:
                    upsert_api(conn, "GET", "/a", source, seen_at=f"2026-10-28T{hour:02d}:00:00Z")

        workers = [threading.Thread(target=collect, args=("openapi", range(0, 12))),
                   threading.Thread(target=collect, args=("traffic", range(12, 24)))]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        api = get_api(self.conn, "GET /a")
        self.assertEqual(api["sources"], ["openapi", "traffic"])
        self.assertEqual((api["first_seen"], api["last_seen"]), ("2026-10-28T00:00:00Z", "2026-10-28T23:00:00Z"))

    def test_unknown_source_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            upsert_api(self.conn, "GET", "/a", "guess")


if __name__ == "__main__":
    unittest.main()
