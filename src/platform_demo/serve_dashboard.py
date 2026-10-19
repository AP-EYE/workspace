"""Local-only dashboard for the AP-EYE five-stage demonstration."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from run_demo import main


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
RUN_LOCK = threading.Lock()
CURRENT = main()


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
            with RUN_LOCK:
                payload = json.dumps(CURRENT, ensure_ascii=False).encode("utf-8")
            self.send_data(payload, "application/json; charset=utf-8")
            return
        assets = {"/": ("index.html", "text/html"),
                  **{f"/{page}": ("index.html", "text/html") for page in ("overview", "inventory", "behavior", "scan", "evidence")},
                  "/app.css": ("app.css", "text/css"),
                  "/app.js": ("app.js", "text/javascript"),
                  "/logo.png": ("logo.png", "image/png"),
                  **{f"/fonts/Paperlogy-{number}{name}.ttf": (f"fonts/Paperlogy-{number}{name}.ttf", "font/ttf")
                     for number, name in ((5, "Medium"), (6, "SemiBold"), (7, "Bold"), (8, "ExtraBold"), (9, "Black"))}}
        asset = assets.get(self.path)
        if asset is None:
            self.send_error(404)
            return
        filename, content_type = asset
        suffix = "; charset=utf-8" if content_type.startswith("text/") else ""
        self.send_data((WEB / filename).read_bytes(), content_type + suffix)

    def do_POST(self) -> None:  # noqa: N802
        global CURRENT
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
                with RUN_LOCK:
                    CURRENT = main(lambda stage: emit({"type": "stage", "stage": stage}))
                    emit({"type": "result", "result": CURRENT})
            except Exception as error:
                emit({"type": "error", "error": str(error)})
            return
        try:
            with RUN_LOCK:
                CURRENT = main()
                payload = json.dumps(CURRENT, ensure_ascii=False).encode("utf-8")
            self.send_data(payload, "application/json; charset=utf-8")
        except Exception as error:
            self.send_data(json.dumps({"error": str(error)}).encode("utf-8"),
                           "application/json; charset=utf-8", 500)

    def log_message(self, *_args: object) -> None:
        pass


if __name__ == "__main__":
    port = int(os.environ.get("AP_EYE_PORT", "52173"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Dashboard)
    print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
