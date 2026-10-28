"""Inventory store: one row per API, merged sources, first/last seen."""

import os
import tempfile
import unittest

from ap_eye.inventory.store import connect, get_api, list_apis, upsert_api


class InventoryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = connect()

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

    def test_rows_survive_reopen(self) -> None:
        handle, path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            conn = connect(path)
            upsert_api(conn, "GET", "/a", "openapi")
            conn.close()
            conn = connect(path)
            self.assertEqual(get_api(conn, "GET /a")["sources"], ["openapi"])
            conn.close()
        finally:
            os.remove(path)

    def test_unknown_source_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            upsert_api(self.conn, "GET", "/a", "guess")


if __name__ == "__main__":
    unittest.main()
