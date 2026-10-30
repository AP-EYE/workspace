"""Local-only dashboard for the AP-EYE five-stage run.

``serve(run)`` takes the function that performs one run (``run(on_stage=None) -> dict``), runs it
once at start-up, and re-runs it from the dashboard's run button.

With ``dsn`` the inventory page reads the inventory store (#73): API list, change history, and operator input.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

import psycopg

from ap_eye.inventory.store import annotate_api, connect, list_apis, list_changes

WEB = Path(__file__).resolve().parent / "web"
ASSETS = {"/": ("index.html", "text/html"),
          **{f"/{page}": ("index.html", "text/html") for page in ("overview", "inventory", "behavior", "scan", "evidence")},
          "/app.css": ("app.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"),
          "/logo.png": ("logo.png", "image/png"),
          **{f"/fonts/Paperlogy-{number}{name}.ttf": (f"fonts/Paperlogy-{number}{name}.ttf", "font/ttf")
             for number, name in ((5, "Medium"), (6, "SemiBold"), (7, "Bold"), (8, "ExtraBold"), (9, "Black"))}}

Run = Callable[..., dict]
MAX_BODY = 10_000
RECENT_CHANGES = 50


def inventory_state(dsn: str | None) -> dict:
    """저장소의 API 목록과 최근 이력. 저장소가 없으면 available: false로 알린다(빈 목록과 구분)."""
    if not dsn:
        return {"available": False, "error": "인벤토리 저장소가 설정되지 않았습니다 (AP_EYE_DATABASE_URL)"}
    try:
        with connect(dsn) as conn:
            return {"available": True, "apis": list_apis(conn), "changes": list_changes(conn)[-RECENT_CHANGES:][::-1]}
    except psycopg.Error:
        return {"available": False, "error": "인벤토리 저장소에 연결하지 못했습니다"}


def make_handler(run: Run | None, dsn: str | None = None, *, initial_state: dict | None = None) -> type[BaseHTTPRequestHandler]:
    run_lock = threading.Lock()
    if initial_state is None and run is None:
        raise ValueError("A runner or a completed report is required")
    state = {"current": initial_state if initial_state is not None else run()}

    class Dashboard(BaseHTTPRequestHandler):
        def send_data(self, data: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/state":
                with run_lock:
                    payload = json.dumps(state["current"], ensure_ascii=False).encode("utf-8")
                self.send_data(payload, "application/json; charset=utf-8")
                return
            if self.path == "/api/inventory":
                self.send_json(inventory_state(dsn))
                return
            asset = ASSETS.get(self.path)
            if asset is None:
                self.send_error(404)
                return
            filename, content_type = asset
            suffix = "; charset=utf-8" if content_type.startswith("text/") else ""
            self.send_data((WEB / filename).read_bytes(), content_type + suffix)

        def send_json(self, value: dict, status: int = 200) -> None:
            self.send_data(json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

        def annotate(self) -> None:
            # JSON만 받는다. 다른 사이트의 페이지가 브라우저를 통해 JSON을 보내려면 CORS 사전 요청이 필요하고,
            # 이 서버는 그 요청에 답하지 않으므로 막힌다
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                self.send_json({"error": "Content-Type must be application/json"}, 415)
                return
            if not dsn:
                self.send_json({"error": "인벤토리 저장소가 설정되지 않았습니다"}, 503)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_BODY:
                    raise ValueError(f"body must be 1..{MAX_BODY} bytes")
                body = json.loads(self.rfile.read(length))
                fields = {"owner": str(body.get("owner") or ""), "criticality": str(body.get("criticality") or ""),
                          "sensitive_data": [str(kind) for kind in body.get("sensitive_data") or []]}
                with connect(dsn) as conn:
                    row = annotate_api(conn, str(body["api_id"]), **fields)
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                self.send_json({"error": str(error)}, 400)
                return
            except psycopg.Error:
                self.send_json({"error": "인벤토리 저장소에 연결하지 못했습니다"}, 503)
                return
            if row is None:
                self.send_json({"error": "없는 API입니다"}, 404)
                return
            self.send_json(row)

        def do_POST(self) -> None:  # noqa: N802
            if run is None:
                self.send_data(b'{"error":"read_only_report"}', "application/json", 405)
                return
            if self.path == "/api/inventory/annotate":
                self.annotate()
                return
            if self.path not in {"/api/run", "/api/run-stream"}:
                self.send_error(404)
                return
            if self.path == "/api/run-stream":
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

                def emit(message: dict) -> None:
                    self.wfile.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()

                try:
                    with run_lock:
                        state["current"] = run(lambda stage: emit({"type": "stage", "stage": stage}))
                        emit({"type": "result", "result": state["current"]})
                except Exception as error:
                    emit({"type": "error", "error": str(error)})
                return
            try:
                with run_lock:
                    state["current"] = run()
                    payload = json.dumps(state["current"], ensure_ascii=False).encode("utf-8")
                self.send_data(payload, "application/json; charset=utf-8")
            except Exception as error:
                self.send_data(json.dumps({"error": str(error)}).encode("utf-8"),
                               "application/json; charset=utf-8", 500)

        def log_message(self, *_args: object) -> None:
            pass

    return Dashboard


def serve(run: Run | None, port: int = 52173, dsn: str | None = None, *, initial_state: dict | None = None) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(run, dsn, initial_state=initial_state))
    print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
