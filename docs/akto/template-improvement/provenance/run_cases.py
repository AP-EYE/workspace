#!/usr/bin/env python3
"""#383 small preliminary experiment runner (Akto 1.78.5_local at localhost:9090).

usage: python run_cases.py import        # save APEYE383_* templates (stock is read-only, hash asserted)
       python run_cases.py run [CASE..]  # one collection per case, stock 3 + 6 variants

Per case: create a collection, upload a one-entry HAR, set ATTACKER_TOKEN_ALL to the app's attacker
Authorization header, start the test, read results from Mongo (read-only) and record per template
stage: ALERT / NO_ALERT / SKIP(reason). Secrets stay in private/.

The shared ATTACKER_TOKEN_ALL role is read before the run and written back on normal exit and on
any exception (the saved value goes to private/role-backup.json first). Do not run other scans that
use this role on the same Akto while this script runs; use a dedicated Akto instance if that is not possible.
"""
import hashlib
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RUN = Path(__file__).resolve().parent
PRIVATE = RUN / 'private'
STOCK = ['ADD_USER_ID', 'FUZZ_USER_ID', 'REPLACE_AUTH_TOKEN']
VARIANTS = ['APEYE383_MID_NO_PRIVATE_GATE', 'APEYE383_OWNER_RESP', 'APEYE383_OWNER_REQ', 'APEYE383_OWNER_RESP_POLICY',
            'APEYE383_OWNER_RESP2', 'APEYE383_OWNER_RESP2_POLICY']
TEMPLATES = STOCK + VARIANTS
STOCK_REPLACE_SHA = '87358aae387b9f36d3e6556bb758dcdc0b41e8ab2123dd65cf7c1613b321d359'
ROLE = 'ATTACKER_TOKEN_ALL'
CFG = json.loads((PRIVATE / 'akto.json').read_text(encoding='utf-8'))
LABEL = __import__('os').environ.get('RUN_LABEL', 'p1')


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def api(path, payload):
    req = urllib.request.Request(CFG['base'] + path, data=json.dumps(payload).encode(),
                                 headers={'X-API-KEY': CFG['key'], 'Content-Type': 'application/json',
                                          'Accept': 'application/json'})
    for attempt in range(4):  # Akto 1.78.5 local sometimes resets the first connection after idle
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
            return json.loads(raw) if raw else {}
        except ConnectionResetError:
            if attempt == 3:
                raise
            time.sleep(3)


def mongo(js):
    out = subprocess.run(['docker', 'exec', CFG['mongo'], 'mongosh', '--quiet', '--eval',
                          "var d=db.getSiblingDB('%d');" % CFG['account_id'] + js],
                         capture_output=True, text=True, check=True, encoding='utf-8').stdout
    return json.loads(out.strip().splitlines()[-1])


def contents(ids):
    return mongo("print(EJSON.stringify(Object.fromEntries(%s.map(id=>{var t=d.yaml_templates.findOne({_id:id});return [id,t?t.content:null]}))))"
                 % json.dumps(ids))


def check_stock():
    c = contents(['REPLACE_AUTH_TOKEN'])['REPLACE_AUTH_TOKEN']
    assert sha(c.encode()) == STOCK_REPLACE_SHA, 'stock REPLACE_AUTH_TOKEN changed'


def import_templates():
    check_stock()
    for tid in VARIANTS:
        text = (RUN / 'templates' / f'{tid}.yaml').read_text(encoding='utf-8')
        r = api('/api/saveTestEditorFile', {'content': text})
        print(json.dumps({'saved': tid, 'keys': sorted(r)[:6]}), flush=True)
    have = contents(VARIANTS)
    for tid in VARIANTS:
        assert have[tid], (tid, 'not stored')
    check_stock()
    print(json.dumps({'loaded': VARIANTS, 'stock_unchanged': True}))


def get_role_params():
    roles = api('/api/fetchTestRoles', {}).get('testRoles', [])
    role = [x for x in roles if x.get('name') == ROLE]
    assert len(role) == 1 and role[0].get('authWithCondList'), (ROLE, 'missing')
    params = role[0]['authWithCondList'][0]['authMechanism']['authParams']
    return [{'where': p.get('where', 'HEADER'), 'key': p['key'], 'value': p['value']} for p in params]


def put_role_params(params):
    r = api('/api/updateAuthInRole', {'roleName': ROLE, 'index': 0, 'authAutomationType': 'HARDCODED',
                                      'authParamData': params, 'reqData': None, 'apiCond': {},
                                      'recordedLoginFlowInput': None})
    got = r['selectedRole']['authWithCondList'][0]['authMechanism']['authParams']
    assert [(p['key'], p['value']) for p in got] == [(p['key'], p['value']) for p in params], 'role not updated'


def set_role(auth_value):
    put_role_params([{'where': 'HEADER', 'key': 'Authorization', 'value': auth_value}])


def start(case):
    folder = PRIVATE / LABEL / case['case_id']
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / 'started.json').exists():
        return json.loads((folder / 'started.json').read_text())
    label = f'AP-EYE 383 {LABEL} {case["case_id"]} {int(time.time())}'
    for attempt in range(5):
        time.sleep(1.2)
        try:
            c = api('/api/createCollection', {'collectionName': label})['apiCollections'][0]['id']
            break
        except Exception:
            if attempt == 4:
                raise
    har = {'log': {'version': '1.2', 'creator': {'name': 'ap-eye-383', 'version': '1'}, 'entries': [case['entry']]}}
    r = api('/api/uploadHar', {'apiCollectionId': c, 'harString': json.dumps(har)})
    assert not r.get('harErrors'), r.get('harErrors')
    for _ in range(30):
        inv = api('/api/fetchApiInfosForCollection', {'apiCollectionId': c})
        if inv.get('apiInfoList'):
            break
        time.sleep(2)
    assert len(inv.get('apiInfoList', [])) == 1, (case['case_id'], 'inventory')
    config = {'apiCollectionId': c, 'type': 'COLLECTION_WISE', 'startTimestamp': 0, 'recurringDaily': False,
              'recurringWeekly': False, 'recurringMonthly': False, 'selectedTests': TEMPLATES, 'testName': label,
              'testRunTime': -1, 'maxConcurrentRequests': -1, 'overriddenTestAppUrl': '', 'testRoleId': '',
              'continuousTesting': False, 'sendSlackAlert': False, 'sendMsTeamsAlert': False,
              'testConfigsAdvancedSettings': [], 'cleanUpTestingResources': False, 'testSuiteIds': []}
    rid = api('/api/startTest', config)['testingRunHexId']
    s = {'run_id': rid, 'collection_id': c, 'label': label, 'at_utc': utc()}
    (folder / 'started.json').write_text(json.dumps(s, indent=2))
    return s


def capture(case, started):
    raw = mongo("var r=d.testing_run.findOne({_id:ObjectId('" + started['run_id'] + "')});"
                "var s=d.testing_run_result_summaries.findOne({testingRunId:r._id});"
                "print(EJSON.stringify({summary:s,results:s?d.testing_run_result.find({testRunResultSummaryId:s._id}).toArray():[]}))")
    if not raw['summary'] or raw['summary']['state'] != 'COMPLETED' or len(raw['results']) < len(TEMPLATES):
        return None
    folder = PRIVATE / LABEL / case['case_id']
    (folder / 'mongo-evidence-private.json').write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding='utf-8')
    stages = {}
    for r in raw['results']:
        children = r.get('testResults') or []
        msgs = [c for c in children if c.get('message')]
        errs = [str(e)[:160] for c in children for e in (c.get('errors') or [])]
        if msgs:
            st = []
            for c in msgs:
                m = json.loads(c['message']) if isinstance(c['message'], str) else c['message']
                st.append(int(m['response']['statusCode']))
            stages[r['testSubType']] = {'stage': 'ALERT' if r.get('vulnerable') else 'NO_ALERT', 'test_status': st,
                                        'percentage_match': [c.get('percentageMatch') for c in msgs], 'errors': errs}
        else:
            stages[r['testSubType']] = {'stage': 'SKIP', 'reason': errs}
    return stages


def main():
    if sys.argv[1] == 'import':
        return import_templates()
    assert sys.argv[1] == 'run'
    check_stock()
    state = json.loads((PRIVATE / 'state.json').read_text(encoding='utf-8'))
    attacker = {'dvapi': state['dvapi']['attacker']['auth'], 'vbank': 'Bearer ' + state['vbank']['attacker']['token']}
    cases = json.loads((PRIVATE / 'cases.json').read_text(encoding='utf-8'))
    only = set(sys.argv[2:])
    results = []
    saved = get_role_params()
    (PRIVATE / 'role-backup.json').write_text(json.dumps({'at_utc': utc(), 'params': saved}), encoding='utf-8')
    try:
        run_apps(cases, only, attacker, results)
    finally:
        put_role_params(saved)
        print(json.dumps({'role_restored': ROLE, 'keys': [p['key'] for p in saved]}), flush=True)
    out = RUN / 'results' / f'{LABEL}-{datetime.now().strftime("%Y%m%d-%H%M%S")}.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({'at_utc': utc(), 'templates': TEMPLATES, 'rows': results}, ensure_ascii=False, indent=1),
                   encoding='utf-8')
    print(out)


def run_apps(cases, only, attacker, results):
    for app in ('dvapi', 'vbank'):
        todo = [c for c in cases if c['app'] == app and (not only or c['case_id'] in only)]
        if not todo:
            continue
        set_role(attacker[app])
        for case in todo:
            started = start(case)
            t0 = time.monotonic()
            while True:
                stages = capture(case, started)
                if stages:
                    break
                assert time.monotonic() - t0 < 900, (case['case_id'], 'timeout')
                time.sleep(3)
            row = {'case_id': case['case_id'], 'app': app, 'expected': case['expected'], 'why': case['why'],
                   'source_status': case['source_status'], 'run_id': started['run_id'], 'stages': stages}
            results.append(row)
            print(json.dumps({'case': case['case_id'], 'expected': case['expected'],
                              **{t: stages.get(t, {}).get('stage') for t in TEMPLATES}}), flush=True)


if __name__ == '__main__':
    main()
