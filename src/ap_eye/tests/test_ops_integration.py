"""Ops integration uses reviewed modules and a separate PostgreSQL test database."""
import json
import os
import threading
import tempfile
from pathlib import Path
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests import test_ops
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_configured_scan import configuration


SPEC = {"openapi": "3.0.0", "info": {"title": "test", "version": "1"},
        "paths": {"/api/records/{recordId}": {"get": {"responses": {"200": {"description": "ok"}}}}}}


def real_gateway_body(text):
    # Synthetic input is confined to the separate test database to exercise the operator contract.
    return {"text": text, "source_name": "integration-test-fixture", "confirmed_real": True}


def gateway_log():
    batch = event_batch()
    return '\n'.join(json.dumps({"time": event["timestamp"], "method": "GET",
        "path": f"/api/records/{event['record_id']}", "status": event["status"],
        "request": {"headers": {"authorization": "source-fingerprint"},
                    "body": {"content": "private-body-never-store"}}}) for event in batch["events"])


@unittest.skipUnless(database_up(), "separate PostgreSQL test database required")
class OpsIntegrationTests(unittest.TestCase):
    setUp = test_ops.OpsServerTests.setUp
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def prepare(self):
        client = self.login('root')
        self.assertEqual(client.post('/api/inputs/spec', json={"text": json.dumps(SPEC)}).status_code, 200)
        self.assertEqual(client.post('/api/inputs/gateway', json=real_gateway_body(gateway_log())).status_code, 200)
        data = client.get('/api/operations').json()
        batch = event_batch()
        payload = {**{k: batch[k] for k in ('api_id','normal_starts','observed_start')},
                   "actor": data['groups'][0]['actor'], "config": data['rules']}
        return client, payload

    def test_input_to_inventory_rules_result_state_and_persistence(self):
        client, payload = self.prepare()
        overview = client.get('/api/operations').json()
        self.assertEqual(len(overview['groups']), 1)
        self.assertEqual(overview['groups'][0]['requests'], 60)
        self.assertNotIn('source-fingerprint', json.dumps(overview))
        inventory = client.get('/api/inventory').json()
        self.assertEqual(inventory['apis'][1 if inventory['apis'][0]['api_id']=='POST /b' else 0]['status'], 'both')
        result = client.post('/api/analyzers/replay', json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        result = result.json()
        self.assertTrue(result['result']['alert'])
        self.assertEqual(client.post('/api/analyzers/rules', json={'verification_id': result['verification_id']}).status_code, 200)
        self.assertEqual(client.post('/api/results/'+result['id']+'/state', json={'state':'reviewing'}).status_code, 200)
        # Reloading the application still reads persisted results/settings, not process-local state.
        from fastapi.testclient import TestClient
        fresh = TestClient(create_app(DSN), base_url='http://127.0.0.1'); fresh.cookies.update(client.cookies)
        data = fresh.get('/api/operations').json()
        self.assertEqual(data['analyses'][0]['payload']['state'], 'reviewing')
        self.assertEqual(len(data['rule_history']), 1)
        with connect(DSN) as conn:
            stored = json.dumps([row['payload'] for row in conn.execute('SELECT payload FROM ops_records')])
        self.assertNotIn('private-body-never-store', stored)
        self.assertNotIn('source-fingerprint', stored)

    def test_saved_normal_windows_drive_imported_rule_alert_without_duplicates(self):
        admin, replay = self.prepare()
        missing = admin.get('/api/operations').json()['analyses']
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]['payload']['result']['status'], 'insufficient_baseline')
        self.assertIsNone(missing[0]['payload']['result']['alert'])
        self.assertEqual(self.client().post('/api/analyzers/baseline', json={}).status_code, 401)
        self.assertEqual(self.login('view').post('/api/analyzers/baseline', json={}).status_code, 403)
        bad = {'api_id': replay['api_id'], 'actor': replay['actor'],
               'normal_starts': replay['normal_starts'][:1]}
        self.assertEqual(admin.post('/api/analyzers/baseline', json=bad).status_code, 400)
        self.assertEqual(admin.get('/api/operations').json()['analyses'][0]['payload']['result']['status'],
                         'insufficient_baseline')
        baseline = admin.post('/api/analyzers/baseline', json={
            'api_id': replay['api_id'], 'actor': replay['actor'],
            'normal_starts': replay['normal_starts']})
        self.assertEqual(baseline.status_code, 200, baseline.text)
        first = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
        self.assertEqual(first.status_code, 200, first.text)
        rows = admin.get('/api/operations').json()['analyses']
        automatic = [row for row in rows if row['payload'].get('origin') == 'import_window'
                     and row['payload']['result']['status'] == 'ok']
        self.assertEqual(len(automatic), 1)
        self.assertEqual((automatic[0]['payload']['result']['status'], automatic[0]['payload']['result']['alert']),
                         ('ok', True))
        key = automatic[0]['id']
        self.assertEqual(admin.post('/api/results/'+key+'/state', json={'state':'reviewing'}).status_code, 200)
        self.assertEqual(admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log())).status_code, 200)
        rows = admin.get('/api/operations').json()['analyses']
        automatic = [row for row in rows if row['payload'].get('origin') == 'import_window'
                     and row['payload']['result']['status'] == 'ok']
        self.assertEqual(len(automatic), 1)
        self.assertEqual((automatic[0]['id'], automatic[0]['payload']['state']), (key, 'reviewing'))
        late = json.loads(gateway_log().splitlines()[-1])
        late['path'] = '/api/records/late-arrival'
        updated = admin.post('/api/inputs/gateway', json=real_gateway_body(
            gateway_log() + '\n' + json.dumps(late)))
        self.assertEqual(updated.status_code, 200, updated.text)
        revised = [row for row in admin.get('/api/operations').json()['analyses']
                   if row['payload'].get('origin') == 'import_window']
        self.assertEqual(len(revised), 1)
        self.assertEqual((revised[0]['id'], revised[0]['payload']['state'],
                          revised[0]['payload']['revised']), (key, 'reviewing', True))
        self.assertNotIn('private-body-never-store', json.dumps(rows))
        self.assertNotIn('source-fingerprint', json.dumps(rows))

    def test_collected_events_are_scoped_by_both_api_and_actor(self):
        admin, replay = self.prepare()
        selected = admin.post('/api/analyzers/baseline', json={
            'api_id': replay['api_id'], 'actor': replay['actor'],
            'normal_starts': replay['normal_starts']})
        self.assertEqual(selected.status_code, 200, selected.text)
        last = json.loads(gateway_log().splitlines()[-1])
        other_actor = {**last, 'request': {'headers': {'authorization': 'other-actor'}}}
        other_api = {**last, 'path': '/api/other'}
        mixed = gateway_log() + '\n' + json.dumps(other_actor) + '\n' + json.dumps(other_api)
        imported = admin.post('/api/inputs/gateway', json=real_gateway_body(mixed))
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual((imported.json()['parsed'], imported.json()['analyzable']), (62, 62))
        self.assertEqual(sorted(group['requests'] for group in admin.get('/api/operations').json()['groups']),
                         [1, 1, 60])
        results = [row['payload'] for row in admin.get('/api/operations').json()['analyses']
                   if row['payload'].get('origin') == 'import_window']
        self.assertEqual(len(results), 3)
        self.assertEqual(len({(row['api_id'], row['actor'], row['start']) for row in results}), 3)
        observed = {row['result']['observed']['requests']: row['result'] for row in results}
        self.assertEqual((observed[20]['status'], observed[20]['alert']), ('ok', True))
        undecided = [row['result'] for row in results if row['result']['observed']['requests'] == 1]
        self.assertEqual(len(undecided), 2)
        self.assertTrue(all(result['status'] == 'insufficient_baseline' and result['alert'] is None
                            for result in undecided))

    def test_partial_import_never_claims_clear_without_window_coverage(self):
        admin, replay = self.prepare()
        selected = admin.post('/api/analyzers/baseline', json={
            'api_id': replay['api_id'], 'actor': replay['actor'],
            'normal_starts': replay['normal_starts']})
        self.assertEqual(selected.status_code, 200, selected.text)
        observed = [line for line in gateway_log().splitlines()
                    if json.loads(line)['time'] >= replay['observed_start']]
        self.assertGreater(len(observed), 1)
        partial = admin.post('/api/inputs/gateway', json=real_gateway_body(observed[0]))
        self.assertEqual(partial.status_code, 200, partial.text)
        automatic = [row for row in admin.get('/api/operations').json()['analyses']
                     if row['payload'].get('origin') == 'import_window']
        self.assertEqual(len(automatic), 1)
        self.assertEqual(automatic[0]['payload']['result']['status'], 'insufficient_data')
        self.assertIsNone(automatic[0]['payload']['result']['alert'])

    def test_role_boundaries_and_unconfirmed_scan_never_sends(self):
        for client, status in ((self.client(),401),(self.login('view'),403)):
            for url, body in (('/api/inputs/spec',{'text':json.dumps(SPEC)}),('/api/inputs/gateway',{'text':gateway_log()})):
                self.assertEqual(client.post(url,json=body).status_code,status)
        analyst = self.login('ana')
        config = configuration()
        with patch('ap_eye.ops.operations.scan_target') as scan:
            self.assertEqual(analyst.post('/api/scans/preview',json={'config':config}).status_code,403)
            admin = self.login('root')
            self.assertEqual(admin.post('/api/scans/run',json={'plan_id':'missing','approved':False}).status_code,400)
            self.assertEqual(admin.post('/api/scans/preview',json={'config':config}).status_code,400)
            scan.assert_not_called()
        self.assertEqual(self.login('view').get('/api/operations').status_code,200)

    def test_invalid_spec_is_atomic_and_failed_records_are_counted(self):
        admin,_ = self.prepare()
        before = admin.get('/api/inventory').json()['apis']
        self.assertEqual(admin.post('/api/inputs/spec',json={'text':'{"openapi":"3.0.0","paths":{}}'}).status_code,400)
        self.assertEqual(admin.get('/api/inventory').json()['apis'],before)
        result = admin.post('/api/inputs/gateway',json=real_gateway_body(gateway_log()+'\nnot-json')).json()
        self.assertEqual(result['failed'],1)
        self.assertEqual(result['parsed'],60)

    def test_insufficient_data_cannot_be_saved_as_verified_rules(self):
        admin,payload = self.prepare()
        payload['normal_starts'] = payload['normal_starts'][:1]
        result = admin.post('/api/analyzers/replay',json=payload).json()
        self.assertIsNone(result['result']['alert'])
        self.assertEqual(admin.post('/api/analyzers/rules',json={'verification_id':result['verification_id']}).status_code,409)

    def test_changed_spec_requires_gateway_remapping_before_analysis(self):
        admin, payload = self.prepare()
        spec = json.loads(json.dumps(SPEC))
        spec['paths']['/other/{id}'] = spec['paths'].pop('/api/records/{recordId}')
        self.assertEqual(admin.post('/api/inputs/spec',json={'text':json.dumps(spec)}).status_code,200)
        self.assertTrue(admin.get('/api/operations').json()['input']['traffic']['stale'])
        self.assertEqual(admin.post('/api/analyzers/replay',json=payload).status_code,409)

    def test_local_log_reader_uses_server_path_and_never_stores_raw_content(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_text(gateway_log(),encoding='utf-8')
            with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':str(path)}):
                local = TestClient(create_app(DSN),base_url='http://127.0.0.1')
            local.cookies.update(self.login('ana').cookies)
            result = local.post('/api/inputs/gateway-local',json={})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['parsed'],60)
            self.assertEqual(local.post('/api/inputs/gateway-local',json={'path':'other'}).status_code,422)

    def test_request_limit_and_fixed_asset_path(self):
        client=self.client()
        self.assertEqual(client.post('/api/inputs/gateway',content=b'x'*3_000_001).status_code,413)
        with tempfile.TemporaryDirectory() as directory:
            secret=Path(directory)/'secret.txt';secret.write_text('do-not-serve',encoding='utf-8')
            response=client.get('/app.js',params={'file':str(secret)})
            self.assertEqual(response.status_code,200)
            self.assertNotIn('do-not-serve',response.text)

    def test_imported_chart_counts_anonymous_requests_and_requires_login(self):
        self.assertEqual(self.client().get('/api/traffic/chart').status_code,401)
        admin, _ = self.prepare()
        anonymous = json.dumps({'time':'2026-10-01T00:40:00Z','method':'GET','path':'/anonymous','status':503})
        self.assertEqual(admin.post('/api/inputs/gateway',json=real_gateway_body(gateway_log()+'\n'+anonymous)).status_code,200)
        viewer = self.login('view')
        result = viewer.get('/api/traffic/chart?source=imported&minutes=0')
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['total'],61)
        self.assertEqual(result.json()['statuses']['5xx'],1)
        self.assertNotIn('source-fingerprint',result.text)
        self.assertNotIn('private-body-never-store',result.text)
        self.assertEqual(viewer.get('/api/traffic/chart?minutes=3').status_code,400)

    def test_local_chart_reads_are_read_only(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'access.log';path.write_text(gateway_log(),encoding='utf-8')
            with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':str(path)}):
                client=TestClient(create_app(DSN),base_url='http://127.0.0.1')
            client.cookies.update(self.login('view').cookies)
            with connect(DSN) as conn:
                before=conn.execute('SELECT count(*) AS n FROM ops_records').fetchone()['n']
            for _ in range(2):
                result=client.get('/api/traffic/chart?source=local&minutes=0')
                self.assertEqual(result.status_code,200)
                self.assertEqual(result.json()['total'],60)
            with connect(DSN) as conn:
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM ops_records').fetchone()['n'],before)

    def test_unverified_history_is_preserved_but_hidden_from_operations(self):
        from fastapi.testclient import TestClient
        from ap_eye.ops.operations import put
        with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':''}):
            client=TestClient(create_app(DSN),base_url='http://127.0.0.1')
        client.cookies.update(self.login('root').cookies)
        with connect(DSN) as conn:
            key=put(conn,'traffic',{'username':'root'},{'events':[], 'chart_events':[], 'parsed':10})
            put(conn,'analysis',{'username':'root'},{'batch_id':key,'result':{'status':'ok','alert':True}})
        chart=client.get('/api/traffic/chart').json()
        self.assertFalse(chart['available'])
        overview=client.get('/api/operations').json()
        self.assertIsNone(overview['input']['traffic'])
        self.assertEqual(overview['analyses'],[])
        self.assertEqual(overview['groups'],[])
        self.assertFalse(overview['local_gateway_available'])
        self.assertEqual(client.post('/api/inputs/gateway',json={'text':gateway_log()}).status_code,400)
        self.assertEqual(client.post('/api/inputs/gateway-local',json={}).status_code,409)
        with connect(DSN) as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM ops_records').fetchone()['n'],2)

    def test_builtin_demo_log_cannot_be_configured_as_actual_traffic(self):
        from fastapi.testclient import TestClient
        path=Path(__file__).resolve().parents[2]/'.runtime/gateway/access.log'
        with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':str(path)}):
            client=TestClient(create_app(DSN),base_url='http://127.0.0.1')
        client.cookies.update(self.login('root').cookies)
        self.assertFalse(client.get('/api/operations').json()['local_gateway_available'])
        self.assertFalse(client.get('/api/traffic/chart?source=local').json()['available'])

    def test_approved_scan_sends_exact_gets_and_does_not_repeat_on_refresh(self):
        calls = []
        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                body=json.dumps({'data':{'id':9,'creatorId':'42','content':'private-body-never-store'}}).encode()
                self.send_response(200); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self,*args): pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Target)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            config=configuration(server.server_port)
            for account in config['accounts']: account['auth']['env']='AP_EYE_TARGET_'+account['name'].upper()
            admin=self.login('root')
            with patch.dict(os.environ,{'AP_EYE_TARGET_WRITER':'owner-secret-123','AP_EYE_TARGET_READER':'reader-secret-456'}):
                plan=admin.post('/api/scans/preview',json={'config':config}).json()
                self.assertEqual(calls,[])
                run={'plan_id':plan['plan_id'],'approved':True}
                result=admin.post('/api/scans/run',json=run)
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(result.json()['result']['findings'][0]['verdict'],'BOLA')
                self.assertEqual(len(calls),2)
                self.assertEqual(admin.post('/api/scans/run',json=run).status_code,409)
                data=admin.get('/api/operations').json()
                self.assertEqual(len(calls),2)
                self.assertEqual(data['scans'][0]['payload']['status'],'completed')
                self.assertNotIn('owner-secret-123',json.dumps(data))
                self.assertNotIn('private-body-never-store',json.dumps(data))
        finally:
            server.shutdown();server.server_close();worker.join()


if __name__ == '__main__': unittest.main()
