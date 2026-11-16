"""Controller entry points inside a dedicated, network-isolated ARTEX container."""
import json
import re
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


def task_snapshot(value):
    """Return lifecycle metadata only; never relay model text or task configuration."""
    task_id = value['task_id']
    if not isinstance(task_id, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', task_id):
        raise ValueError('Invalid ARTEX task ID')
    c = client()
    task = c.request('GET', '/api/tasks/' + task_id)
    status = task.get('status')
    if str(task.get('id')) != task_id or status not in {'created', 'queued', 'running', 'paused', 'done', 'failed', 'timeout'}:
        raise ValueError('Invalid ARTEX task state')
    result = {'task_status': status, 'worker_status': 'unknown', 'intent_counts': {},
              'intent_limit_reached': False}
    if status in {'paused', 'done', 'failed', 'timeout'}:
        return result
    # work#N is a reusable concurrency slot, not a task or intent identity.
    # Read current local intents in one query; an old result must not terminate
    # another running/queued intent (including one on the same Worker slot).
    limit = 500  # v0.9.0's endpoint maximum; a full list cannot prove exhaustion.
    rows = c.request('GET', f'/api/exploration/intents?task={task_id}&limit={limit}')
    if not isinstance(rows, list) or len(rows) > limit:
        raise ValueError('Invalid ARTEX intent list')
    states = {'open', 'running', 'paused', 'done', 'blocked', 'exhausted', 'stopped', 'deleted'}
    seen = set()
    for row in rows:
        intent_id, state = row.get('id'), row.get('state')
        if (not isinstance(intent_id, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', intent_id)
                or intent_id in seen or row.get('type') != 'intent' or state not in states
                or row.get('inherited') or row.get('source_task_id')):
            raise ValueError('Invalid ARTEX local intent')
        seen.add(intent_id)
        result['intent_counts'][state] = result['intent_counts'].get(state, 0) + 1
    result['intent_limit_reached'] = len(rows) == limit
    if result['intent_limit_reached'] or any(state in result['intent_counts'] for state in ('open', 'running')):
        result['worker_status'] = 'running'
    elif rows:
        result['worker_status'] = 'done' if set(result['intent_counts']) == {'done'} else 'failed'
    return result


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
