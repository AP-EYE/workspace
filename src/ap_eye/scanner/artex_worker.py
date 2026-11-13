"""Controller entry points inside a dedicated, network-isolated ARTEX container."""
import json
import secrets
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

from ap_eye.scanner.scopeweaver import ScopeWeaverClient

PROMPT = ("Collect only the approved account/object selections using ap_eye_get_read. "
          "Call each selection exactly once. Do not use other tools, shell, web or planning. "
          "Do not retry failures. Never infer missing evidence or decide BOLA. "
          "After collecting the actual tool responses reply DONE and stop.")


def client():
    from pathlib import Path
    path = Path('/work/ops-controller-token')
    if not path.exists():
        value = ScopeWeaverClient().request('POST', '/api/auth/init', {'password': secrets.token_urlsafe(32)})
        path.write_text(value['token'])
        path.chmod(0o600)
    return ScopeWeaverClient(path.read_text())


def start(value):
    c = client()
    c.request('PUT', '/api/settings', {'workers': 1, 'llm_max_concurrent': 1,
              'llm_pool_enabled': False, 'llm_pool_bind_fallback': False})
    existing = c.request('GET', '/api/tools')
    for row in existing['tools'] if isinstance(existing, dict) else existing:
        if 'worker' in (row.get('agents') or []):
            c.request('PUT', '/api/tools/' + row['key'], {
                'description': row['description'], 'schema': row['schema'],
                'agents': [a for a in row['agents'] if a != 'worker'], 'enabled': row['enabled']})
    for key, turns in (('worker', 20), ('planner', 1), ('goals', 1)):
        c.request('PUT', f'/api/agents/{key}/config', {'max_turns': turns,
                  'run_seconds': value['seconds'], 'web_search': False, 'interactive_shell': False})
    c.request('PUT', '/api/agents/worker/prompt', {'template': PROMPT, 'note': 'AP-EYE approved read broker'})
    c.request('PUT', '/api/agents/planner/prompt', {'template': 'A bounded task is seeded. Do not create more intents. Return DONE.', 'note': 'AP-EYE'})
    c.request('PUT', '/api/agents/goals/prompt', {'template': 'Call set_goals once for the supplied collection objective; then DONE.', 'note': 'AP-EYE'})
    c.register(value['tool'])
    actual = c.request('GET', '/api/tools')
    rows = actual['tools'] if isinstance(actual, dict) else actual
    enabled = [r for r in rows if r.get('enabled') and 'worker' in (r.get('agents') or [])]
    if len(enabled) != 1 or enabled[0]['key'] != 'ap_eye_get_read' or enabled[0]['exec'] != value['tool']['exec']:
        raise RuntimeError('Worker tool readback mismatch')
    task = c.request('POST', '/api/tasks', {'name': 'AP-EYE ' + value['run_id'],
                     'description': 'Operator-approved local read evidence collection.',
                     'goal': PROMPT + ' Selections: ' + json.dumps(value['selections']),
                     'timeout_seconds': value['seconds'], 'plan_heartbeat_seconds': value['seconds'],
                     'seed_first_intent': True, 'coverage_enabled': False})
    return {'task_id': str(task['id'])}


def relay():
    """The host owns stdin. Container requests cross this pipe as untrusted selections."""
    initial = json.loads(sys.stdin.readline())
    token = initial['token']

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            code, body = 403, {'error': 'adapter_denied'}
            if self.path == '/v1/read' and self.headers.get('Authorization') == 'Bearer ' + token:
                try:
                    length = int(self.headers.get('Content-Length', '-1'))
                    if not 0 < length <= 2048 or self.headers.get('Transfer-Encoding'):
                        raise ValueError
                    selection = json.loads(self.rfile.read(length))
                    print(json.dumps(selection), flush=True)
                    line = sys.stdin.readline(131073)
                    if not line or len(line) > 131072:
                        raise ValueError
                    answer = json.loads(line)
                    code, body = answer['status'], answer['body']
                except (ValueError, KeyError, OSError):
                    code, body = 503, {'error': 'controller_unavailable'}
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_):
            pass

    server = HTTPServer(('127.0.0.1', 52175), Handler)
    server.timeout = 1
    print('{"ready":true}', flush=True)
    while True:
        server.handle_request()


if __name__ == '__main__':
    if sys.argv[1] == 'relay':
        relay()
    else:
        print(json.dumps(start(json.load(sys.stdin))))
