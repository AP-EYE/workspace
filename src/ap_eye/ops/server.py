"""운영 화면(#80) 서버. 합성 데모 대시보드(ap_eye.dashboard)와 별개로, 로그인한 사용자에게 실제 저장소를 보여준다.

경로마다 필요한 역할을 ROUTES에 적고 서버가 요청마다 확인한다. 화면에서 버튼을 숨기는 것만으로 막지 않는다.
"""

from __future__ import annotations

import json
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg

from ap_eye.inventory.store import connect, list_apis

from . import auth

WEB = Path(__file__).resolve().parent / "web"
LOGO = Path(__file__).resolve().parent.parent / "dashboard" / "web" / "logo.png"
COOKIE = "ap_eye_session"
MAX_BODY = 10_000
PAGES = ("/", "/inventory", "/traffic", "/scan", "/analyzers", "/audit")
ASSETS = {"/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript"),
          "/login.js": ("login.js", "text/javascript")}
# (메서드, 경로) → 필요한 역할
ROUTES = {
    ("GET", "/api/me"): "viewer",
    ("GET", "/api/summary"): "viewer",
    ("GET", "/api/audit"): "admin",
}
# 로그인 실패 제한: 같은 계정으로 15분 안에 5번 틀리면 15분 동안 막는다
FAIL_LIMIT, FAIL_WINDOW = 5, 15 * 60


def summary(conn) -> dict:
    apis = list_apis(conn)
    counts = {status: sum(api["status"] == status for api in apis) for status in ("spec_only", "traffic_only", "both")}
    seen = [api["last_seen"] for api in apis if api["last_seen"]]
    return {"apis": len(apis), **counts, "last_seen": max(seen) if seen else None}


def make_handler(dsn: str) -> type[BaseHTTPRequestHandler]:
    failures: dict[str, list[float]] = {}
    lock = threading.Lock()

    def locked_out(username: str) -> bool:
        now = time.monotonic()
        with lock:
            recent = [t for t in failures.get(username, []) if now - t < FAIL_WINDOW]
            failures[username] = recent
            return len(recent) >= FAIL_LIMIT

    def record_failure(username: str) -> None:
        with lock:
            failures.setdefault(username, []).append(time.monotonic())

    class Ops(BaseHTTPRequestHandler):
        def send(self, status: int, body: bytes, content_type: str, headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, value, status: int = 200, headers: dict | None = None) -> None:
            self.send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", headers)

        def token(self) -> str | None:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            return cookie[COOKIE].value if COOKIE in cookie else None

        def path_only(self) -> str:
            return self.path.split("?", 1)[0]

        def do_GET(self) -> None:  # noqa: N802
            path = self.path_only()
            if path == "/login":
                self.send(200, (WEB / "login.html").read_bytes(), "text/html; charset=utf-8")
                return
            if path in ASSETS:
                name, kind = ASSETS[path]
                self.send(200, (WEB / name).read_bytes(), kind + "; charset=utf-8")
                return
            if path == "/logo.png":
                self.send(200, LOGO.read_bytes(), "image/png")
                return
            with connect(dsn) as conn:
                user = auth.session_user(conn, self.token())
                if path in PAGES:
                    if not user:
                        self.send(302, b"", "text/plain", {"Location": "/login"})
                        return
                    self.send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
                    return
                role = ROUTES.get(("GET", path))
                if role is None:
                    self.send_json({"error": "없는 경로입니다"}, 404)
                elif not self.permit(conn, user, role, path):
                    return
                elif path == "/api/me":
                    self.send_json(user)
                elif path == "/api/summary":
                    self.send_json(summary(conn))
                elif path == "/api/audit":
                    self.send_json(auth.list_audit(conn))

        def permit(self, conn, user: dict | None, role: str, target: str) -> bool:
            if not user:
                self.send_json({"error": "로그인이 필요합니다"}, 401)
                return False
            if not auth.allowed(user, role):
                auth.audit(conn, user["username"], "access", "denied", target, {"required": role})
                self.send_json({"error": "권한이 없습니다"}, 403)
                return False
            return True

        def read_json(self) -> dict:
            # JSON만 받는다. 다른 사이트가 브라우저로 JSON을 보내려면 CORS 사전 요청이 필요하고, 이 서버는 답하지 않는다
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                raise ValueError("Content-Type must be application/json")
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                raise ValueError("bad body size")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            return body

        def do_POST(self) -> None:  # noqa: N802
            path = self.path_only()
            if path not in {"/api/login", "/api/logout"}:
                self.send_json({"error": "없는 경로입니다"}, 404)
                return
            try:
                body = self.read_json() if path == "/api/login" else {}
            except ValueError as error:
                self.send_json({"error": str(error)}, 400 if "Content-Type" not in str(error) else 415)
                return
            with connect(dsn) as conn:
                if path == "/api/logout":
                    user = auth.session_user(conn, self.token())
                    auth.end_session(conn, self.token())
                    if user:
                        auth.audit(conn, user["username"], "logout", "ok")
                    self.send_json({"ok": True}, headers={"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"})
                    return
                username, password = str(body.get("username") or ""), str(body.get("password") or "")
                if locked_out(username):
                    auth.audit(conn, username, "login", "locked")
                    self.send_json({"error": "로그인 시도가 너무 많습니다. 15분 뒤에 다시 시도하세요"}, 429)
                    return
                user = auth.authenticate(conn, username, password)
                if not user:
                    record_failure(username)
                    auth.audit(conn, username or None, "login", "failed")
                    self.send_json({"error": "아이디 또는 비밀번호가 맞지 않습니다"}, 401)
                    return
                token = auth.create_session(conn, user["username"])
                auth.audit(conn, user["username"], "login", "ok")
                cookie = f"{COOKIE}={token}; Path=/; Max-Age={auth.SESSION_HOURS * 3600}; HttpOnly; SameSite=Strict"
                self.send_json(user, headers={"Set-Cookie": cookie})

        def log_message(self, *_args: object) -> None:
            pass

    return Ops


def serve(dsn: str, port: int = 52180) -> None:
    with connect(dsn) as conn:  # 표가 없으면 만든다
        auth.ensure_schema(conn)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(dsn))
    print(f"AP-EYE ops: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
