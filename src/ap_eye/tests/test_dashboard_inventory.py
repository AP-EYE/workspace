"""대시보드 인벤토리 API(#73): 목록·이력 조회와 운영자 입력 저장."""

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from ap_eye.dashboard.server import inventory_state, make_handler
from ap_eye.inventory.store import connect, upsert_api
from ap_eye.tests.test_inventory_store import DSN, database_up


def call(base: str, path: str, body: bytes | None = None, content_type: str = "application/json") -> tuple[int, dict]:
    request = urllib.request.Request(base + path, data=body, headers={"Content-Type": content_type} if body else {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


class NoStoreTests(unittest.TestCase):
    def test_no_store_is_reported_not_empty(self) -> None:
        self.assertEqual(inventory_state(None)["available"], False)
        self.assertEqual(inventory_state("postgresql://x:y@127.0.0.1:1/none")["available"], False)


@unittest.skipUnless(database_up(), f"PostgreSQL not reachable at {DSN}; run docker compose up -d --wait in src/")
class InventoryApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(lambda *_: {}, DSN))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        with connect(DSN) as conn:
            conn.execute("TRUNCATE apis, api_changes")
            upsert_api(conn, "GET", "/api/records", "openapi")

    def annotate(self, fields: dict, content_type: str = "application/json") -> tuple[int, dict]:
        return call(self.base, "/api/inventory/annotate", json.dumps(fields).encode(), content_type)

    def test_operator_input_survives_reload(self) -> None:
        status, row = self.annotate({"api_id": "GET /api/records", "owner": " 결제팀 ", "criticality": "high",
                                     "sensitive_data": ["인증정보", "개인정보", " "]})
        self.assertEqual(status, 200)
        _, state = call(self.base, "/api/inventory")  # 새로고침과 같은 요청
        saved = state["apis"][0]
        self.assertEqual((saved["owner"], saved["criticality"], saved["sensitive_data"]), ("결제팀", "high", ["개인정보", "인증정보"]))
        self.assertEqual(row["owner"], "결제팀")

    def test_empty_values_clear_the_input(self) -> None:
        self.annotate({"api_id": "GET /api/records", "owner": "결제팀", "criticality": "low"})
        _, row = self.annotate({"api_id": "GET /api/records", "owner": "", "criticality": ""})
        self.assertEqual((row["owner"], row["criticality"], row["sensitive_data"]), (None, None, []))

    def test_rejected_writes_change_nothing(self) -> None:
        self.assertEqual(self.annotate({"api_id": "GET /api/records", "owner": "x"}, "text/plain")[0], 415)
        self.assertEqual(self.annotate({"api_id": "GET /api/records", "criticality": "urgent"})[0], 400)
        self.assertEqual(self.annotate({"owner": "x"})[0], 400)
        self.assertEqual(self.annotate({"api_id": "GET /nope", "owner": "x"})[0], 404)
        _, state = call(self.base, "/api/inventory")
        self.assertEqual((state["apis"][0]["owner"], state["apis"][0]["criticality"]), (None, None))


if __name__ == "__main__":
    unittest.main()
