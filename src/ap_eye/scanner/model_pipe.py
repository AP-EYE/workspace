"""Credential-free loopback endpoint inside the isolated model-link container."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def serve():
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.reply(200, {'status': 'ok', 'data': []}) if self.path in ('/health', '/v1/models') else self.reply(404, {})

        def do_POST(self):
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (self.path != '/v1/chat/completions' or not 0 < size <= 4_000_000
                        or self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1):
                    raise ValueError()
                value = json.loads(self.rfile.read(size))
                with lock:
                    print(json.dumps(value), flush=True)
                    line = sys.stdin.readline(8_000_001)
                    if not line or len(line) > 8_000_000:
                        raise ValueError()
                    answer = json.loads(line)
                self.reply(answer['status'], answer['body'])
            except (ValueError, KeyError, OSError):
                self.reply(502, {'error': {'message': 'model_controller_unavailable'}})

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 11434), Handler)
    print('{"ready":true}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    serve()
