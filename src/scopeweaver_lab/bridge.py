"""Fixed TCP/Unix stream links. Bytes never select the upstream destination."""

import os
import select
import socket
import socketserver
import threading
from pathlib import Path

from .policy import CHANNELS


def relay(left, right, timeout=65):
    sockets = [left, right]
    while sockets:
        readable, _, _ = select.select(sockets, [], [], timeout)
        if not readable:
            return
        for source in readable:
            target = right if source is left else left
            data = source.recv(65536)
            if data:
                target.sendall(data)
            else:
                sockets.remove(source)
                target.shutdown(socket.SHUT_WR)


class TCP(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class Unix(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def start_link(channel: str, *, frontend: bool):
    if channel not in CHANNELS:
        raise ValueError("Unknown fixed channel")
    return fixed_link(channel, CHANNELS[channel], frontend=frontend, idle_timeout=600 if channel == "model" else 65)


def fixed_link(channel: str, port: int, *, frontend: bool, idle_timeout=65):
    """Trusted lab wiring only; never accept channel/port from model input."""
    path = f"/channels/{channel}/service.sock"

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            upstream = socket.socket(socket.AF_UNIX if frontend else socket.AF_INET, socket.SOCK_STREAM)
            try:
                upstream.settimeout(5)
                upstream.connect(path if frontend else ("127.0.0.1", port))
                upstream.settimeout(idle_timeout)
                self.request.settimeout(idle_timeout)
                relay(self.request, upstream, idle_timeout)
            except OSError:
                pass  # No payloads/headers/credentials are logged.
            finally:
                upstream.close()

    if frontend:
        server = TCP(("127.0.0.1", port), Handler)
    else:
        if Path(path).exists():
            raise ValueError("Use a fresh channel volume; existing sockets are not overwritten")
        server = Unix(path, Handler)
        os.chmod(path, 0o600)
    thread = threading.Thread(target=server.serve_forever, name=f"channel-{channel}", daemon=True)
    thread.start()
    return server
