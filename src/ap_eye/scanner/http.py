"""Fixed loopback HTTP entry point for one ApprovedReadRun; no management API."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .run import ApprovedReadRun


READ_PATH = "/v1/read"
MAX_INPUT_BYTES = 4096


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("Non-finite JSON number")


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = False

    def __init__(self, *args, **kwargs):
        self._clients = set()
        self._clients_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        request, address = super().get_request()
        with self._clients_lock:
            self._clients.add(request)
        return request, address

    def shutdown_request(self, request):
        try:
            try:
                request.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            # An early rejection can leave request bytes unread. Closing immediately
            # after sending the response can reset the connection on Windows before
            # the caller reads the status. Bound the graceful drain so a slow client
            # cannot delay handler cleanup indefinitely.
            deadline = time.monotonic() + 0.02
            while time.monotonic() < deadline:
                try:
                    request.settimeout(max(0.001, deadline - time.monotonic()))
                    if not request.recv(4096):
                        break
                except OSError:
                    break
        finally:
            try:
                self.close_request(request)
            finally:
                with self._clients_lock:
                    self._clients.discard(request)

    def close_clients(self):
        # Stop accepting first; then interrupt input reads before joining handlers.
        with self._clients_lock:
            clients = tuple(self._clients)
        for request in clients:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            request.close()

    def handle_error(self, request, client_address):
        # Base implementation prints exception text; target/credential data is private.
        pass


def _handler(run: ApprovedReadRun):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"  # One request per connection; no pipelined replays.

        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *_args):
            pass  # No paths, headers, body, credentials or exception messages in logs.

        def _send(self, status, value):
            raw = json.dumps(value, ensure_ascii=True, allow_nan=False).encode("utf-8")
            self.close_connection = True
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)
            except OSError:
                pass  # A disconnected caller never refunds a target request.

        def send_error(self, code, message=None, explain=None):
            self._send(code, {"error": "invalid_http_request"})

        def _dispatch(self):
            if self.path != READ_PATH:
                self._send(404, {"error": "route_not_found"})
                return
            if self.command != "POST":
                self._send(405, {"error": "method_not_allowed"})
                return
            authority = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get_all("Host") != [authority] or self.headers.get_all("Origin"):
                self._send(403, {"error": "invalid_origin"})
                return
            auth = self.headers.get_all("Authorization") or []
            if (len(auth) != 1 or not auth[0].startswith("Bearer ")
                    or not run.authorized(auth[0][7:])):
                self._send(401, {"error": "unauthorized"})
                return
            length = self.headers.get_all("Content-Length") or []
            content_type = self.headers.get_all("Content-Type") or []
            if (len(length) != 1 or len(length[0]) > 4 or not length[0].isascii() or not length[0].isdigit()
                    or not 1 <= int(length[0]) <= MAX_INPUT_BYTES
                    or len(content_type) != 1 or content_type[0].lower() not in {
                        "application/json", "application/json; charset=utf-8"}
                    or any(self.headers.get_all(key) for key in ("Transfer-Encoding", "Content-Encoding", "Expect"))):
                self._send(400, {"error": "invalid_request"})
                return
            try:
                raw = self.rfile.read(int(length[0]))
                if len(raw) != int(length[0]):
                    raise ValueError("Incomplete request")
                selection = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                                       parse_constant=_invalid_constant)
            except (ValueError, OSError, RecursionError):
                self._send(400, {"error": "invalid_request"})
                return
            self._send(*run.execute(selection))

        do_POST = do_GET = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _dispatch

    return Handler


class LocalReadAdapter:
    """Listen on IPv4 loopback only; the owner must close this context/service."""

    def __init__(self, run: ApprovedReadRun, *, port: int = 0):
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid local adapter port")
        if run.snapshot()["status"] != "running":
            raise ValueError("Adapter requires an active approved run")
        self.run = run
        self._server = _Server(("127.0.0.1", port), _handler(run))
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, name="ap-eye-get-adapter")
        self._closed = False

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}{READ_PATH}"

    def __enter__(self):
        self._thread.start()
        return self

    def close(self):
        if self._closed:
            return
        self.run.cancel()
        if self._thread.is_alive():
            self._server.shutdown()
        self._server.close_clients()
        self._server.server_close()
        if self._thread.ident is not None:
            self._thread.join()
        self._closed = True

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is not None:
            self.run.fail()
        self.close()
