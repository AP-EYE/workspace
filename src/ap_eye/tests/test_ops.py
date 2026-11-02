"""운영 화면(#80) 로그인·역할·감사 이력. 권한은 서버가 요청마다 확인해야 한다."""

import unittest

from fastapi.testclient import TestClient

from ap_eye.inventory.store import connect, upsert_api
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN, database_up

PASSWORD = "correct-horse-1"


class PasswordTests(unittest.TestCase):
    def test_hash_verifies_only_the_same_password(self) -> None:
        stored = auth.hash_password(PASSWORD)
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(auth.verify_password(PASSWORD, stored))
        self.assertFalse(auth.verify_password(PASSWORD + "x", stored))
        self.assertFalse(auth.verify_password(PASSWORD, "garbage"))
        self.assertNotEqual(stored, auth.hash_password(PASSWORD))  # 소금이 다르다


@unittest.skipUnless(database_up(), f"PostgreSQL not reachable at {DSN}; run docker compose up -d --wait in src/")
class OpsServerTests(unittest.TestCase):
    def setUp(self) -> None:
        # 로그인 실패 횟수가 앱 메모리에 남으므로 테스트마다 앱을 새로 만든다
        self.app = create_app(DSN)
        with connect(DSN) as conn:
            auth.ensure_schema(conn)
            conn.execute("TRUNCATE apis, api_changes, users, sessions, audit_log, ops_records")
            for name, role in (("root", "admin"), ("ana", "analyst"), ("view", "viewer")):
                auth.create_user(conn, name, PASSWORD, role)
            upsert_api(conn, "GET", "/a", "openapi")
            upsert_api(conn, "POST", "/b", "traffic", seen_at="2026-10-30T04:00:00Z")
            conn.execute("UPDATE apis SET status = CASE WHEN api_id = 'GET /a' THEN 'spec_only' ELSE 'traffic_only' END")

    def client(self) -> TestClient:
        return TestClient(self.app, base_url="http://127.0.0.1", follow_redirects=False)

    def login(self, username: str, password: str = PASSWORD) -> TestClient:
        """로그인한 클라이언트(쿠키를 들고 있다)."""
        client = self.client()
        response = client.post("/api/login", json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        return client

    def audit_rows(self) -> list[tuple]:
        with connect(DSN) as conn:
            return [(row["username"], row["action"], row["result"]) for row in reversed(auth.list_audit(conn))]

    def test_pages_and_apis_need_login(self) -> None:
        client = self.client()
        response = client.get("/")
        self.assertEqual((response.status_code, response.headers["location"]), (302, "/login"))
        self.assertEqual(client.get("/api/me").status_code, 401)
        self.assertEqual(client.get("/login").status_code, 200)

    def test_login_logout_and_audit(self) -> None:
        client = self.client()
        self.assertEqual(client.post("/api/login", json={"username": "root", "password": "wrong-password"}).status_code, 401)
        self.assertEqual(client.post("/api/login", json={"username": "nobody", "password": PASSWORD}).status_code, 401)
        admin = self.login("root")
        self.assertEqual(admin.get("/api/me").json(), {"username": "root", "role": "admin"})
        stale = admin.cookies.get("ap_eye_session")
        admin.post("/api/logout")
        other = self.client()
        other.cookies.set("ap_eye_session", stale)
        self.assertEqual(other.get("/api/me").status_code, 401)  # 서버에서 세션을 지웠다
        self.assertEqual(self.audit_rows(), [("root", "login", "failed"), ("nobody", "login", "failed"),
                                             ("root", "login", "ok"), ("root", "logout", "ok")])

    def test_role_is_checked_on_the_server(self) -> None:
        for name in ("view", "ana"):
            self.assertEqual(self.login(name).get("/api/audit").status_code, 403)
        response = self.login("root").get("/api/audit")
        self.assertEqual(response.status_code, 200)
        self.assertIn(("ana", "access", "denied"), [(r["username"], r["action"], r["result"]) for r in response.json()])

    def test_summary_counts_inventory(self) -> None:
        response = self.login("view").get("/api/summary")
        self.assertEqual((response.status_code, response.json()), (200, {
            "apis": 2, "spec_only": 1, "traffic_only": 1, "both": 0, "last_seen": "2026-10-30T04:00:00Z"}))

    def test_inventory_requires_login_and_viewer_cannot_write(self) -> None:
        body = {"api_id": "GET /a", "owner": "security", "criticality": "high", "sensitive_data": ["PII"]}
        self.assertEqual(self.client().get("/api/inventory").status_code, 401)
        self.assertEqual(self.client().post("/api/inventory/annotate", json=body).status_code, 401)
        client = self.login("view")
        self.assertEqual(len(client.get("/api/inventory").json()["apis"]), 2)
        self.assertEqual(client.post("/api/inventory/annotate", json=body).status_code, 403)
        self.assertIsNone(client.get("/api/inventory").json()["apis"][0]["owner"])
        self.assertIn(("view", "access", "denied"), self.audit_rows())

    def test_inventory_editor_changes_persist_and_are_audited(self) -> None:
        for name in ("ana", "root"):
            client = self.login(name)
            body = {"api_id": "GET /a", "owner": name, "criticality": "high", "sensitive_data": ["PII"]}
            self.assertEqual(client.post("/api/inventory/annotate", json=body).status_code, 200)
            row = client.get("/api/inventory").json()["apis"][0]
            self.assertEqual((row["owner"], row["criticality"], row["sensitive_data"]), (name, "high", ["PII"]))
            self.assertIn((name, "inventory.annotate", "ok"), self.audit_rows())

    def test_invalid_inventory_update_does_not_change_data(self) -> None:
        client = self.login("ana")
        self.assertEqual(client.post("/api/inventory/annotate", json={"api_id": "GET /a", "criticality": "urgent"}).status_code, 400)
        self.assertEqual(client.post("/api/inventory/annotate", json={"api_id": "missing"}).status_code, 404)
        self.assertEqual(client.post("/api/inventory/annotate", json={"api_id": "GET /a", "sources": ["traffic"]}).status_code, 422)
        self.assertEqual(client.post("/api/inventory/annotate", content='{"api_id":"GET /a"}', headers={"Content-Type": "text/plain"}).status_code, 422)
        self.assertIsNone(client.get("/api/inventory").json()["apis"][0]["owner"])

    def test_lockout_after_repeated_failures(self) -> None:
        client = self.client()
        for _ in range(5):
            client.post("/api/login", json={"username": "ana", "password": "wrong-password"})
        response = client.post("/api/login", json={"username": "ana", "password": PASSWORD})
        self.assertEqual(response.status_code, 429)  # 맞는 비밀번호여도 잠긴 동안은 막는다
        self.assertEqual(self.audit_rows()[-1], ("ana", "login", "locked"))

    def test_login_accepts_json_only_and_does_not_echo_input(self) -> None:
        response = self.client().post("/api/login", content=b"username=root&password=" + PASSWORD.encode(),
                                      headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(PASSWORD, response.text)  # 검증 오류가 보낸 비밀번호를 되돌려주지 않는다
        self.assertEqual(self.audit_rows(), [])

    def test_expired_session_and_disabled_user_are_rejected(self) -> None:
        client = self.login("view")
        with connect(DSN) as conn:
            conn.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
        self.assertEqual(client.get("/api/me").status_code, 401)
        client = self.login("ana")
        with connect(DSN) as conn:
            conn.execute("UPDATE users SET disabled = true WHERE username = 'ana'")
        self.assertEqual(client.get("/api/me").status_code, 401)
        self.assertEqual(self.client().post("/api/login", json={"username": "ana", "password": PASSWORD}).status_code, 401)

    def test_api_docs_are_off_and_security_headers_are_set(self) -> None:
        client = self.client()
        for url in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(client.get(url).status_code, 404, url)  # 로그인 없이 API 목록을 보여주지 않는다
        headers = client.get("/login").headers
        self.assertEqual((headers["x-frame-options"], headers["x-content-type-options"], headers["cache-control"]),
                         ("DENY", "nosniff", "no-store"))

    def test_weak_password_and_unknown_role_are_refused(self) -> None:
        with connect(DSN) as conn:
            with self.assertRaises(ValueError):
                auth.create_user(conn, "x", "short", "viewer")
            with self.assertRaises(ValueError):
                auth.create_user(conn, "x", PASSWORD, "owner")


if __name__ == "__main__":
    unittest.main()
