"""Real loopback HTTP checks for the local-only model transport; no live model."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from unittest.mock import patch

from ap_eye.model import analyze_anomaly, load_config
from ap_eye.model.backends.ollama import OllamaBackend
from ap_eye.model.connector import default_backend, validate_local_endpoint
from ap_eye.tests.test_model_connector import ANOMALY, CONFIG


@contextmanager
def local_server(*, redirect=False):
    receipts = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            receipts.append({'method': 'POST', 'path': self.path, 'body': body})
            if redirect:
                self.send_response(303)
                self.send_header('Location', '/unexpected')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            self.reply()

        def do_GET(self):
            receipts.append({'method': 'GET', 'path': self.path})
            self.reply()

        def reply(self):
            raw = json.dumps({'done': True, 'done_reason': 'stop',
                              'message': {'content': 'local fixture reply'}}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', receipts
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class LocalModelBoundaryTests(unittest.TestCase):
    def test_proxy_environment_cannot_receive_the_summary(self):
        with local_server() as (model, model_receipts), local_server() as (proxy, proxy_receipts):
            environment = {key: proxy for key in ('http_proxy', 'HTTP_PROXY', 'https_proxy',
                                                  'HTTPS_PROXY', 'all_proxy', 'ALL_PROXY')}
            environment.update(no_proxy='not-local.invalid', NO_PROXY='not-local.invalid')
            with patch.dict(os.environ, environment), patch('urllib.request._opener', None):
                result = analyze_anomaly(ANOMALY, config={**CONFIG, 'endpoint': model})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(proxy_receipts, [])
        self.assertEqual(len(model_receipts), 1)
        self.assertEqual(model_receipts[0]['path'], '/api/chat')
        self.assertIn('distinct_ids=20', model_receipts[0]['body']['messages'][1]['content'])

    def test_redirect_is_not_followed(self):
        with local_server(redirect=True) as (model, receipts):
            result = analyze_anomaly(ANOMALY, config={**CONFIG, 'endpoint': model})
        self.assertEqual(result['status'], 'unavailable')
        self.assertIsNone(result['explanation'])
        self.assertEqual([row['method'] for row in receipts], ['POST'])

    def test_direct_config_cannot_bypass_the_local_boundary(self):
        remote = {**CONFIG, 'endpoint': 'http://model.example.invalid:11434'}
        with patch('urllib.request.urlopen') as legacy, patch('urllib.request.build_opener') as transport:
            result = analyze_anomaly(ANOMALY, config=remote)
        # 파일 설정과 같이 분석 불가로 남긴다 (#121 리뷰). 외부로 나가는 요청이 0건인지는 그대로 본다.
        self.assertEqual((result['status'], result['error_code']), ('unavailable', 'config_invalid'))
        self.assertIsNone(result['explanation'])
        legacy.assert_not_called()
        transport.assert_not_called()
        with self.assertRaises(ValueError):
            default_backend(remote)
        with self.assertRaises(ValueError):
            OllamaBackend(model='test', endpoint=remote['endpoint'])

    def test_endpoint_mutation_cannot_bypass_the_network_boundary(self):
        backend = OllamaBackend(model='test')
        backend.endpoint = 'http://model.example.invalid:11434'
        with patch('urllib.request.build_opener') as transport, self.assertRaises(ValueError):
            backend.generate('system', 'summary')
        transport.assert_not_called()

    def test_localhost_is_pinned_and_local_origins_work(self):
        self.assertEqual(validate_local_endpoint('http://localhost:11434/'), 'http://127.0.0.1:11434')
        self.assertEqual(validate_local_endpoint('https://[::1]:11434'), 'https://[::1]:11434')
        with local_server() as (model, receipts):
            backend = OllamaBackend(model='test', endpoint=model.replace('127.0.0.1', 'localhost'))
            self.assertEqual(backend.endpoint, model)
            self.assertEqual(backend.generate('system', 'summary'), 'local fixture reply')
        self.assertEqual(len(receipts), 1)

    def test_config_file_and_backend_reject_ambiguous_origins(self):
        invalid = ('http://example.invalid:11434', 'ftp://127.0.0.1:11434',
                   'http://user:password@127.0.0.1:11434', 'http://127.0.0.1:11434/prefix',
                   'http://127.0.0.1:11434?target=remote', 'http://127.0.0.1:11434#fragment',
                   'http://127.0.0.1:0', 'http://127.0.0.1:65536', 'http://127.0.0.1:',
                   'http://127.0.0.1\n:11434')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            for endpoint in invalid:
                with self.subTest(endpoint=endpoint):
                    path.write_text(json.dumps({**CONFIG, 'endpoint': endpoint}), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        load_config(path)
                    with self.assertRaises(ValueError):
                        OllamaBackend(model='test', endpoint=endpoint)


if __name__ == '__main__':
    unittest.main()
