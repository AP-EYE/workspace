"""Deliberately vulnerable loopback test API used only by the local demo."""

from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler


class LocalTarget(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        match = re.fullmatch(r"/api/records/(\d+)", self.path)
        if not match:
            self.send_error(404)
            return
        token = self.headers.get("Authorization", "")
        if token not in {"Bearer demo-alice", "Bearer demo-bob"}:
            self.send_error(401)
            return
        record_id = int(match.group(1))
        if record_id not in {2, 3, 4}:
            self.send_error(404)
            return
        if record_id == 3 and token != "Bearer demo-bob":
            self.send_error(403)
            return
        # 2 deliberately omits the owner check; 4 has no known visibility policy.
        owner = "bob" if record_id != 4 else None
        body = json.dumps({"id": record_id, "owner": owner, "value": "synthetic-only"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass
