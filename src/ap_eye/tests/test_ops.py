"""운영 화면(#80) 로그인·역할·감사 이력. 권한은 서버가 요청마다 확인해야 한다."""

import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from ap_eye.inventory.store import connect, upsert_api
from ap_eye.ops import auth
from ap_eye.ops.server import make_handler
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
        # 로그인 실패 횟수가 서버 메모리에 남으므로 테스트마다 서버를 새로 띄운다
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(DSN))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        with connect(DSN) as conn:
            auth.ensure_schema(conn)
            conn.execute("TRUNCATE apis, users, sessions, audit_log")
            for name, role in (("root", "admin"), ("ana", "analyst"), ("view", "viewer")):
                auth.create_user(conn, name, PASSWORD, role)
            upsert_api(conn, "GET", "/a", "openapi")
            upsert_api(conn, "POST", "/b", "traffic", seen_at="2026-10-30T04:00:00Z")
            conn.execute("UPDATE apis SET status = CASE WHEN api_id = 'GET /a' THEN 'spec_only' ELSE 'traffic_only' END")

    def request(self, method: str, path: str, body=None, cookie: str = "", content_type: str = "application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Cookie": cookie} if cookie else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = content_type
        conn.request(method, path, data, headers)
        response = conn.getresponse()
        raw = response.read()
        return response.status, response.getheader("Set-Cookie"), response.getheader("Location"), raw

    def login(self, username: str, password: str = PASSWORD) -> str:
        status, cookie, _, _ = self.request("POST", "/api/login", {"username": username, "password": password})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";")[0]

    def audit_rows(self) -> list[tuple]:
        with connect(DSN) as conn:
            return [(row["username"], row["action"], row["result"]) for row in reversed(auth.list_audit(conn))]

    def test_pages_and_apis_need_login(self) -> None:
        status, _, location, _ = self.request("GET", "/")
        self.assertEqual((status, location), (302, "/login"))
        self.assertEqual(self.request("GET", "/api/me")[0], 401)
        self.assertEqual(self.request("GET", "/login")[0], 200)

    def test_login_logout_and_audit(self) -> None:
        self.assertEqual(self.request("POST", "/api/login", {"username": "root", "password": "wrong-password"})[0], 401)
        self.assertEqual(self.request("POST", "/api/login", {"username": "nobody", "password": PASSWORD})[0], 401)
        cookie = self.login("root")
        status, _, _, raw = self.request("GET", "/api/me", cookie=cookie)
        self.assertEqual((status, json.loads(raw)), (200, {"username": "root", "role": "admin"}))
        self.request("POST", "/api/logout", cookie=cookie)
        self.assertEqual(self.request("GET", "/api/me", cookie=cookie)[0], 401)  # 서버에서 세션을 지웠다
        self.assertEqual(self.audit_rows(), [("root", "login", "failed"), ("nobody", "login", "failed"),
                                             ("root", "login", "ok"), ("root", "logout", "ok")])

    def test_role_is_checked_on_the_server(self) -> None:
        for name in ("view", "ana"):
            self.assertEqual(self.request("GET", "/api/audit", cookie=self.login(name))[0], 403)
        status, _, _, raw = self.request("GET", "/api/audit", cookie=self.login("root"))
        self.assertEqual(status, 200)
        self.assertIn(("ana", "access", "denied"), [(r["username"], r["action"], r["result"]) for r in json.loads(raw)])

    def test_summary_counts_inventory(self) -> None:
        status, _, _, raw = self.request("GET", "/api/summary", cookie=self.login("view"))
        self.assertEqual((status, json.loads(raw)), (200, {"apis": 2, "spec_only": 1, "traffic_only": 1, "both": 0,
                                                           "last_seen": "2026-10-30T04:00:00Z"}))

    def test_lockout_after_repeated_failures(self) -> None:
        for _ in range(5):
            self.request("POST", "/api/login", {"username": "ana", "password": "wrong-password"})
        status = self.request("POST", "/api/login", {"username": "ana", "password": PASSWORD})[0]
        self.assertEqual(status, 429)  # 맞는 비밀번호여도 잠긴 동안은 막는다
        self.assertEqual(self.audit_rows()[-1], ("ana", "login", "locked"))

    def test_login_accepts_json_only(self) -> None:
        status = self.request("POST", "/api/login", {"username": "root", "password": PASSWORD}, content_type="text/plain")[0]
        self.assertEqual(status, 415)

    def test_expired_session_and_disabled_user_are_rejected(self) -> None:
        cookie = self.login("view")
        with connect(DSN) as conn:
            conn.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
        self.assertEqual(self.request("GET", "/api/me", cookie=cookie)[0], 401)
        cookie = self.login("ana")
        with connect(DSN) as conn:
            conn.execute("UPDATE users SET disabled = true WHERE username = 'ana'")
        self.assertEqual(self.request("GET", "/api/me", cookie=cookie)[0], 401)
        self.assertEqual(self.request("POST", "/api/login", {"username": "ana", "password": PASSWORD})[0], 401)

    def test_weak_password_and_unknown_role_are_refused(self) -> None:
        with connect(DSN) as conn:
            with self.assertRaises(ValueError):
                auth.create_user(conn, "x", "short", "viewer")
            with self.assertRaises(ValueError):
                auth.create_user(conn, "x", PASSWORD, "owner")


if __name__ == "__main__":
    unittest.main()
