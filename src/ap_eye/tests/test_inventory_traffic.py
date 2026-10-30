"""경로 정규화와 명세·트래픽 대조(#71)."""

import json
import os
import unittest

from ap_eye.collector.gateway import read_gateway_log
from ap_eye.inventory.openapi import import_spec, read_spec
from ap_eye.inventory.store import connect, get_api, upsert_api
from ap_eye.inventory.traffic import compare, normalize_path, record_traffic, spec_templates
from ap_eye.tests.test_inventory_store import DSN, database_up

DATA = os.path.join(os.path.dirname(__file__), "data")
DEMO = os.path.join(os.path.dirname(__file__), "..", "..", "platform_demo", "fixtures")


def demo_spec() -> dict:
    with open(os.path.join(DEMO, "openapi.json"), encoding="utf-8") as handle:
        return json.load(handle)


def sample_events() -> list[dict]:
    """#70 샘플: 데모 테스트 API 앞 게이트웨이를 거친 요청 10건."""
    with open(os.path.join(DATA, "gateway_access.jsonl"), encoding="utf-8") as handle:
        return read_gateway_log(handle)[0]


def event(method: str, path: str, time: str = "2026-10-30T04:00:00Z", status: int = 200) -> dict:
    return {"method": method, "path": path, "time": time, "status": status}


class NormalizeTests(unittest.TestCase):
    def test_identifier_segments_become_id(self) -> None:
        cases = {
            "/users/123": "/users/{id}",
            "/users/550e8400-e29b-41d4-a716-446655440000/orders/7": "/users/{id}/orders/{id}",
            "/objects/507f1f77bcf86cd799439011": "/objects/{id}",  # 24자리 16진수 (ObjectId)
            "/v2/users/me": "/v2/users/me",
            "/reports/2026-10-30": "/reports/2026-10-30",  # 날짜는 식별자로 보지 않는다
            "/files/abc123": "/files/abc123",
            "/": "/",
        }
        for path, expected in cases.items():
            self.assertEqual(normalize_path(path), expected, path)

    def test_spec_template_wins_and_concrete_path_first(self) -> None:
        paths = ["/users/{userId}", "/users/me", "/users/{userId}/avatar.png"]
        templates = spec_templates([{"method": "GET", "path": path} for path in paths])
        self.assertEqual(normalize_path("/users/42", templates, "GET"), "/users/{userId}")  # 명세 이름을 쓴다
        self.assertEqual(normalize_path("/users/me", templates, "GET"), "/users/me")
        self.assertEqual(normalize_path("/users/42/avatar.png", templates, "GET"), "/users/{userId}/avatar.png")
        self.assertEqual(normalize_path("/users/42/orders/9", templates, "GET"), "/users/{id}/orders/{id}")

    def test_template_of_same_method_wins(self) -> None:
        """#84 리뷰: 같은 경로에 메서드마다 다른 템플릿 이름."""
        operations = [{"method": "GET", "path": "/items/{itemId}"}, {"method": "POST", "path": "/items/{id}"}]
        result = compare(operations, [event("GET", "/items/7"), event("POST", "/items/8"), event("DELETE", "/items/9")])
        self.assertEqual([item["api_id"] for item in result["both"]], ["GET /items/{itemId}", "POST /items/{id}"])
        self.assertEqual(result["spec_only"], [])
        # 명세에 없는 메서드는 다른 메서드의 템플릿을 빌려 쓴다
        self.assertEqual([item["api_id"] for item in result["traffic_only"]], ["DELETE /items/{id}"])


class CompareTests(unittest.TestCase):
    def test_demo_data_three_classes(self) -> None:
        operations, _failures = read_spec(demo_spec())
        result = compare(operations, sample_events())
        self.assertEqual([item["api_id"] for item in result["both"]], ["GET /api/records/{recordId}"])
        self.assertEqual([item["api_id"] for item in result["traffic_only"]], ["POST /api/login"])
        self.assertEqual(result["spec_only"], [])  # 데모 명세의 API 하나가 실제로 호출됐다
        records = result["both"][0]
        self.assertEqual(records["requests"], 8)
        self.assertEqual(records["statuses"], {"200": 4, "401": 1, "403": 1, "404": 2})
        self.assertLessEqual(records["first_seen"], records["last_seen"])
        self.assertEqual(result["traffic_only"][0]["statuses"], {"501": 2})

    def test_spec_only_and_method_not_in_spec(self) -> None:
        operations = [{"method": "GET", "path": "/a/{aId}"}, {"method": "DELETE", "path": "/a/{aId}"}]
        result = compare(operations, [event("GET", "/a/1"), event("PUT", "/a/2")])
        self.assertEqual([item["api_id"] for item in result["both"]], ["GET /a/{aId}"])
        self.assertEqual([item["api_id"] for item in result["spec_only"]], ["DELETE /a/{aId}"])
        self.assertEqual([item["api_id"] for item in result["traffic_only"]], ["PUT /a/{aId}"])

    def test_seen_range_uses_time_not_text_order(self) -> None:
        events = [event("GET", "/a/1", "2026-10-30T04:00:00.500000Z"), event("GET", "/a/2", "2026-10-30T13:00:00+09:00")]
        item = compare([], events)["traffic_only"][0]
        self.assertEqual((item["first_seen"], item["last_seen"]), ("2026-10-30T04:00:00Z", "2026-10-30T04:00:00.500000Z"))


@unittest.skipUnless(database_up(), f"PostgreSQL not reachable at {DSN}; run docker compose up -d --wait in src/")
class RecordTrafficTests(unittest.TestCase):
    def test_store_gets_seen_range_and_status(self) -> None:
        with connect(DSN) as conn:
            conn.execute("TRUNCATE apis")
            import_spec(conn, demo_spec())
            upsert_api(conn, "DELETE", "/api/records/{recordId}", "openapi")  # 호출되지 않는 API
            events = sample_events()
            result = record_traffic(conn, events)
            records = get_api(conn, "GET /api/records/{recordId}")
            login = get_api(conn, "POST /api/login")
            unused = get_api(conn, "DELETE /api/records/{recordId}")
        times = sorted(event["time"] for event in events[:8])
        self.assertEqual((records["status"], records["first_seen"], records["last_seen"]), ("both", times[0], times[-1]))
        self.assertEqual((login["status"], login["sources"]), ("traffic_only", ["traffic"]))
        self.assertEqual((unused["status"], unused["first_seen"]), ("spec_only", None))
        self.assertEqual(result["spec_only"], ["DELETE /api/records/{recordId}"])  # 저장소 누적 상태

    def test_result_is_stored_state_not_this_batch(self) -> None:
        """#84 리뷰: 빈 배치를 넣어도 이미 관측한 API는 both로 돌려준다."""
        with connect(DSN) as conn:
            conn.execute("TRUNCATE apis")
            import_spec(conn, demo_spec())
            record_traffic(conn, sample_events())
            self.assertEqual(record_traffic(conn, [])["both"], ["GET /api/records/{recordId}"])

    def test_traffic_before_spec_is_merged_into_spec_row(self) -> None:
        """#84 리뷰: 트래픽이 먼저 /items/{id}로 들어오고 명세(/items/{itemId})를 나중에 가져온 경우."""
        spec = {"openapi": "3.0.3", "info": {"title": "t", "version": "1"},
                "paths": {"/items/{itemId}": {"get": {"responses": {"200": {"description": "ok"}}}}}}
        with connect(DSN) as conn:
            conn.execute("TRUNCATE apis")
            record_traffic(conn, [event("GET", "/items/7", "2026-10-01T00:00:00Z"), event("GET", "/items/8", "2026-10-02T00:00:00Z")])
            import_spec(conn, spec)
            self.assertIsNone(get_api(conn, "GET /items/{id}"))
            merged = get_api(conn, "GET /items/{itemId}")
        self.assertEqual((merged["status"], merged["first_seen"], merged["last_seen"]),
                         ("both", "2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z"))


if __name__ == "__main__":
    unittest.main()
