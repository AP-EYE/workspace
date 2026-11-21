"""Real pinned ARTEX + synthetic model responses; no LLM inference or Akto.

Run only with an explicit separate AP_EYE_TEST_DATABASE_URL. The HTTP target is
created by this script. The model is a test fixture, never selectable by ops users.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient
from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.scanner.artex_runtime import DockerArtex, OpsLab
from ap_eye.tests.test_configured_scan import configuration


MODEL_FIXTURE = r'''
import json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
class Model(BaseHTTPRequestHandler):
    calls=0
    def reply(self,value):
        body=json.dumps(value).encode(); self.send_response(200)
        self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)))
        self.end_headers();self.wfile.write(body)
    def do_GET(self):
        self.reply({'status':'ok','data':[{'id':'ap-eye-qwen3-4b-instruct-2507'}]})
    def do_POST(self):
        value=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        tools=[t.get('function',{}).get('name') for t in value.get('tools',[])]
        if 'ap_eye_get_read' in tools and Model.calls>=1:
            pass # AFTER_PARTIAL
        message={'role':'assistant','content':'DONE'}; finish='stop'
        if 'ap_eye_get_read' in tools and Model.calls<2:
            account=('writer','reader')[Model.calls]; Model.calls+=1
            message={'role':'assistant','content':None,'tool_calls':[{'id':'call_'+str(Model.calls),'type':'function',
                'function':{'name':'ap_eye_get_read','arguments':json.dumps({'api_key':'notes','object_id':'9','account':account})}}]}
            finish='tool_calls'
        self.reply({'id':'fixture','object':'chat.completion','model':'synthetic-not-inference',
            'choices':[{'index':0,'message':message,'finish_reason':finish}],
            'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2}})
    def log_message(self,*args):pass
ThreadingHTTPServer(('127.0.0.1',11434),Model).serve_forever()
'''


class SmokeLab(OpsLab):
    partial = False
    short_query = False
    after_partial = 'pass'

    def start_model(self):
        self.python_role('model-link', channels=['model'], settings=self.model_link_settings())
        self.run_container('model', self.lock['images']['python'],
                           network='container:' + self.name('model-link'),
                           command=['python', '-c', MODEL_FIXTURE.replace('Model.calls<2',
                                    'Model.calls<1' if self.partial else 'Model.calls<2').replace(
                                    "'object_id':'9'", "'object_id':'10'" if self.short_query else "'object_id':'9'").replace(
                                    'pass # AFTER_PARTIAL', self.after_partial)])
        self.wait_model()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--approve-local', action='store_true')
    parser.add_argument('--scenario', choices=['complete', 'cancel', 'deadline', 'recovery', 'orphan',
                                              'partial_done', 'worker_fail'], default='complete')
    parser.add_argument('--short-query', action='store_true', help='Exercise protected page=1 with ID/owner 10')
    args = parser.parse_args()
    dsn = os.environ.get('AP_EYE_TEST_DATABASE_URL')
    if not args.approve_local or not dsn or not dsn.endswith('/ap_eye_test'):
        parser.error('Explicit local approval and dedicated test database required')
    if args.scenario == 'recovery':
        # Abruptly exit a separate controller after its first durable observation.
        child = subprocess.run([sys.executable, '-B', '-m', __name__ if __name__ != '__main__' else
            'ap_eye.tests.run_artex_ops_smoke', '--output', str(args.output), '--approve-local', '--scenario', 'orphan']
            + (['--short-query'] if args.short_query else []),
            timeout=210)
        assert child.returncode == 0
    else:
        args.output.mkdir(parents=True, exist_ok=False)
    class Runtime(DockerArtex):
        def __init__(self, *values):
            super().__init__(*values, state_root=args.output / 'runtime')
            self.lab = SmokeLab(self.docker, self.root / self.run_id)
            self.lab.partial = args.scenario != 'complete'
            self.lab.short_query = args.short_query
            if args.scenario == 'worker_fail':
                self.lab.after_partial = 'self.send_error(400); return'
            elif args.scenario in {'cancel', 'deadline', 'recovery', 'orphan'}:
                # Keep the Worker alive for cancellation/deadline/recovery tests.
                # A successful early DONE is now finalized immediately by the controller.
                self.lab.after_partial = "__import__('time').sleep(240)"
    if args.scenario == 'recovery':
        before = json.loads((args.output / 'before-crash.json').read_text())
        app = create_app(dsn)
        app.state.artex_runs.runtime_factory = Runtime
        with TestClient(app, base_url='http://127.0.0.1') as client:
            assert client.post('/api/login', json={'username': 'artex-smoke', 'password': 'synthetic-smoke-password'}).status_code == 200
            result = client.get('/api/scans/' + before['id']).json()
            assert result['payload']['status'] == 'interrupted'
            assert result['payload']['termination_confirmed']
            assert result['payload']['result']['requests_sent'] == 1
            assert len(result['payload']['result']['findings'][0]['evidence']) == 1
            assert result['payload']['usage']['admitted_calls'] >= before['payload']['usage']['admitted_calls']
            assert result['payload']['result']['findings'][0]['evidence'] == before['payload']['result']['findings'][0]['evidence']
            (args.output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print('PASS: abrupt controller exit -> native recovery cleanup -> immutable partial evidence; no resume')
        return
    calls = []
    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append({'path': self.path, 'method': self.command,
                          'correlation_id': self.headers.get('X-Request-ID')})
            body = json.dumps({'data': {'id': 10 if args.short_query else 9,
                                       'creatorId': 10 if args.short_query else '42', 'visibility': 'PRIVATE'}}).encode()
            self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *_):
            pass
    target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
    thread = threading.Thread(target=target.serve_forever, daemon=True); thread.start()
    with connect(dsn) as conn:
        auth.ensure_schema(conn)
        conn.execute("DELETE FROM sessions WHERE username='artex-smoke'")
        conn.execute("DELETE FROM users WHERE username='artex-smoke'")
        auth.create_user(conn, 'artex-smoke', 'synthetic-smoke-password', 'admin')
    app = create_app(dsn)
    app.state.artex_runs.runtime_factory = Runtime
    config = configuration(target.server_port)
    config['target_revision'] = 'synthetic-smoke'
    config['max_duration_seconds'] = 30 if args.scenario == 'deadline' else 180
    config['apis'][0]['response']['visibility'] = '/visibility'
    if args.short_query:
        config['apis'][0]['query'] = {'page':'1'}
        config['apis'][0]['objects'][0].update(id=10, policy={'owner':'10','visibility':'private','allowed_readers':['10']})
        config['accounts'][0]['principal'] = '10'
    for index, account in enumerate(config['accounts']):
        account['auth']['env'] = f'AP_EYE_TARGET_SMOKE_{index}'
        os.environ[account['auth']['env']] = f'synthetic-smoke-token-{index}'
    result = None
    try:
        with TestClient(app, base_url='http://127.0.0.1') as client:
            assert client.post('/api/login', json={'username': 'artex-smoke', 'password': 'synthetic-smoke-password'}).status_code == 200
            preview = client.post('/api/scans/preview', json={'engine': 'artex', 'config': config, 'max_llm_calls': 20})
            assert preview.status_code == 200, preview.text
            assert not calls
            started_at = time.monotonic()
            started = client.post('/api/scans/run', json={'plan_id': preview.json()['plan_id'], 'approved': True})
            assert started.status_code == 202, started.text
            run_id = started.json()['id']
            cancel_sent = False
            for _ in range(210):
                result = client.get('/api/scans/' + run_id).json()
                if calls and result['payload'].get('task_id'):
                    if args.scenario == 'cancel' and not cancel_sent:
                        assert client.post('/api/scans/' + run_id + '/cancel', json={}).status_code == 200
                        cancel_sent = True
                    if args.scenario == 'orphan' and result['payload']['usage']['admitted_calls']:
                        (args.output / 'before-crash.json').write_text(json.dumps(result), encoding='utf-8')
                        (args.output / 'target-receipts.json').write_text(json.dumps(calls), encoding='utf-8')
                        os._exit(0)  # Intentionally bypass lifespan/finally in this child only.
                if result['payload'].get('termination_checked_at'):
                    break
                time.sleep(1)
            (args.output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            (args.output / 'target-receipts.json').write_text(json.dumps(calls, indent=2), encoding='utf-8')
            expected = {'complete': 'completed', 'cancel': 'cancelled', 'deadline': 'timed_out',
                        'partial_done': 'failed', 'worker_fail': 'failed'}[args.scenario]
            assert result['payload']['status'] == expected, result['payload']['status']
            if args.scenario in {'partial_done', 'worker_fail'}:
                reason = 'artex_ended_before_required_observations' if args.scenario == 'partial_done' else 'artex_worker_failed'
                assert result['payload']['stop_reason'] == reason, result['payload']
                assert result['payload']['worker_status'] == ('done' if args.scenario == 'partial_done' else 'failed')
                assert time.monotonic() - started_at < config['max_duration_seconds'] - 20
            assert result['payload']['termination_confirmed']
            assert len(calls) == (2 if args.scenario == 'complete' else 1), calls
            ledger = client.get('/api/scans/' + run_id + '/requests')
            assert ledger.status_code == 200, ledger.text
            events = ledger.json()['events']
            assert len(events) == 2 * len(calls), events
            assert {row['correlation_id'] for row in calls} == {row['correlation_id'] for row in events}
            assert all(row['correlation_id'] for row in calls)
            (args.output / 'request-events.json').write_text(
                json.dumps(events, ensure_ascii=False, indent=2), encoding='utf-8')
            assert result['payload']['result']['findings'][0]['verdict'] == ('BOLA' if args.scenario == 'complete' else '보류')
            assert result['payload']['result']['execution']['evidence_version'] == 3
            if args.short_query:
                saved = result['payload']['result']
                assert saved['execution']['runtime_version'] == 'artex/2'
                assert saved['context']['target']['origin'] == config['base_url']
                assert all(c['path'] == '/notes/10?page=1' for c in calls)
                assert all((r['record_id'],r['owner']) == (10,10) for r in saved['findings'][0]['evidence'])
                assert 'page=1' not in json.dumps(saved)
            assert result['payload']['usage']['admitted_calls'] > 0
            print(f'PASS: actual ARTEX Worker {args.scenario} -> {len(calls)} local GETs -> v3 storage/termination; synthetic model only')
    finally:
        app.state.artex_runs.close()
        app.state.clear_query_plans()
        target.shutdown(); target.server_close(); thread.join()
        for account in config['accounts']:
            os.environ.pop(account['auth']['env'], None)


if __name__ == '__main__':
    main()
