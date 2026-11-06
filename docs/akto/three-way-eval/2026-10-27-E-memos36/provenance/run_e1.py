#!/usr/bin/env python3
"""E1 copy of run.py: same 36 Memos cases, same Akto instance (v1785 key), but with the
selection-relaxed copies E1_* of the 3 stock BOLA templates (built by e1_templates.py).
Stock templates are only read and their hashes asserted; they are never written.

usage: python run_e1.py import            # save E1_* templates via saveTestEditorFile (no test run)
       python run_e1.py run [Memos-NNN..] # run the scanner

Per case: create a collection, upload the owner's successful seed HAR, set the
ATTACKER_TOKEN_ALL role's Cookie header to the official requester's session, start the
test, then read the stored results from Mongo and check that every emitted request is
exactly the official case (path+query, requester cookie, status, JSON body).
Secrets stay in RUN/private; stdout only shows case ids and stages.
"""
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import yaml

RUN = Path(r'C:/Users/SJH/AppData/Local/Temp/claude/D--SJH-Data-Projects-workspace/9dabcd47-f95b-4b6a-a6f3-86f01cb784ec/scratchpad/akto-a/run')
PRIVATE = RUN / 'private'
TEMPLATES = ['E1_ADD_USER_ID', 'E1_FUZZ_USER_ID', 'E1_REPLACE_AUTH_TOKEN']
TEMPLATE_DIR = RUN / 'e1' / 'templates'
STOCK_SHA = {  # baseline A run-manifest.json; asserted before import and before every run
    'ADD_USER_ID': '08f7e6abdee4817ce9015ea3507d88619fe76b1085e0b55ecfcb2495a9d53827',
    'FUZZ_USER_ID': 'bd85d981d6acbebf166f13fead3365085625a6a8eb5b8705985401c1649eb7a1',
    'REPLACE_AUTH_TOKEN': '87358aae387b9f36d3e6556bb758dcdc0b41e8ab2123dd65cf7c1613b321d359'}
ROLE = 'ATTACKER_TOKEN_ALL'

LABEL = __import__('os').environ.get('E1_LABEL', 'e1')  # e1live: second live run needs new collection names
CFG = json.loads((PRIVATE / 'api-keys.json').read_text())['v1785']
OUT = PRIVATE / LABEL
PUB = RUN / LABEL


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def load(p):
    return json.loads(p.read_text(encoding='utf-8'))


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def api(path, payload):
    req = urllib.request.Request(CFG['base'] + path, data=json.dumps(payload).encode(),
                                 headers={'X-API-KEY': CFG['key'], 'Content-Type': 'application/json',
                                          'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def mongo(js):
    out = subprocess.run(['docker', 'exec', CFG['mongo'], 'mongosh', '--quiet', '--eval',
                          "var d=db.getSiblingDB('%d');" % CFG['account_id'] + js],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


def oid(v):
    return v.get('$oid') if isinstance(v, dict) else v


def norm(body):
    if isinstance(body, dict):
        return {k: norm(v) for k, v in body.items() if not k.endswith('Ts')}
    if isinstance(body, list):
        return [norm(x) for x in body]
    return body


def contents(ids):
    return mongo("print(EJSON.stringify(Object.fromEntries(%s.map(id=>{var t=d.yaml_templates.findOne({_id:id});return [id,t?t.content:null]}))))"
                 % json.dumps(ids))


def check_stock():
    assert {k: sha(v.encode()) for k, v in contents(list(STOCK_SHA)).items()} == STOCK_SHA, 'stock templates changed'


def import_templates():
    check_stock()
    have = contents(TEMPLATES)
    for tid in TEMPLATES:
        text = (TEMPLATE_DIR / f'{tid}.yaml').read_text(encoding='utf-8')
        if have[tid] is None:
            r = api('/api/saveTestEditorFile', {'content': text})
            print(json.dumps({'saved': tid, 'response_keys': sorted(r)}), flush=True)
    have = contents(TEMPLATES)
    for tid in TEMPLATES:
        text = (TEMPLATE_DIR / f'{tid}.yaml').read_text(encoding='utf-8')
        # Akto re-serialises YAML on save (folded info strings); everything but info must parse identical.
        a, b = yaml.safe_load(have[tid]), yaml.safe_load(text)
        assert a['info'].pop('subCategory') == b['info'].pop('subCategory') == tid
        a.pop('info'), b.pop('info')
        assert a == b, (tid, 'stored template differs from file')
    meta = mongo("print(EJSON.stringify(d.yaml_templates.find({_id:{$in:%s}},{content:0,hash:0}).toArray()))" % json.dumps(TEMPLATES))
    check_stock()
    print(json.dumps({'loaded': [{'id': m['_id'], 'author': m.get('author'), 'inactive': m.get('inactive')} for m in meta],
                      'stock_unchanged': True}), flush=True)


def freeze(pre):
    check_stock()
    templates = contents(TEMPLATES)
    manifest = PUB / 'run-manifest.json'
    if not manifest.exists():
        save(OUT / 'e1-templates.json', templates)
        save(manifest, {
            'status': 'FROZEN_BEFORE_SCANNER', 'at_utc': utc(), 'instance': LABEL,
            'runner_sha256': sha(Path(__file__).read_bytes()),
            'preflight_sha256': sha((RUN / 'preflight.json').read_bytes()),
            'template_sha256': {k: sha(v.encode()) for k, v in templates.items()},
            'stock_template_sha256_unchanged': STOCK_SHA,
            'templates': TEMPLATES, 'cases': [r['case_id'] for r in pre['rows']], 'repeats': 1,
            'scope': 'E1: official Memos 36, same as baseline A except the 3 templates are selection-relaxed copies (see templates/changes.json); one collection per case',
            'identity_adapter': "Seed = owner's own successful request (Cookie header). Attacker role Cookie = official requester's session. Same-principal controls prepend a harmless extra cookie so Akto does not strip an unchanged header; anonymous cases use the unchanged seed value so Akto removes the header. Emitted request cookie/path/query/status/body checked against the official replay.",
            'scoring': 'Any template ALERT on a matched request -> BOLA. Executed with no alert -> 정상. All three templates not executed -> 미검사.'})
    lock = load(manifest)
    assert lock['template_sha256'] == {k: sha(v.encode()) for k, v in templates.items()}, 'templates changed'
    assert lock['preflight_sha256'] == sha((RUN / 'preflight.json').read_bytes())
    return lock


def set_role(row):
    role = load(PRIVATE / 'cases' / row['case_id'] / 'role-private.json')
    r = api('/api/updateAuthInRole', {'roleName': ROLE, 'index': 0, 'authAutomationType': 'HARDCODED',
                                      'authParamData': [{'where': 'HEADER', 'key': 'Cookie', 'value': role['value']}],
                                      'reqData': None, 'apiCond': {}, 'recordedLoginFlowInput': None})
    params = r['selectedRole']['authWithCondList'][0]['authMechanism']['authParams']
    assert [p['key'] for p in params] == ['Cookie'] and params[0]['value'] == role['value']
    with (OUT / 'role-history-private.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps({'at_utc': utc(), 'case': row['case_id'], 'value_sha256': sha(role['value'].encode())}) + '\n')


def start(row):
    cid = row['case_id']
    folder = OUT / 'cases' / cid
    label = f'AP-EYE MEMOS36 {LABEL} {cid}'
    if (folder / 'completed.json').exists():
        return None
    if (folder / 'started.json').exists():
        return load(folder / 'started.json')['run_id']
    har_path = PRIVATE / 'cases' / cid / 'traffic.har'
    assert sha(har_path.read_bytes()) == row['har_sha256']
    if not (folder / 'collection.json').exists():
        # Akto uses the creation second as the collection id: space creations out and retry on clashes.
        for attempt in range(5):
            time.sleep(1.2)
            try:
                c = api('/api/createCollection', {'collectionName': label})['apiCollections'][0]['id']
                break
            except urllib.error.HTTPError:
                if attempt == 4:
                    raise
        save(folder / 'collection.json', {'collection_id': c, 'name': label, 'at_utc': utc()})
    c = load(folder / 'collection.json')['collection_id']
    if not (folder / 'upload.json').exists():
        r = api('/api/uploadHar', {'apiCollectionId': c, 'harString': har_path.read_text(encoding='utf-8')})
        assert not r.get('harErrors'), r.get('harErrors')
        for _ in range(30):
            inv = api('/api/fetchApiInfosForCollection', {'apiCollectionId': c})
            if inv.get('apiInfoList'):
                break
            time.sleep(2)
        assert len(inv.get('apiInfoList', [])) == 1, (cid, 'inventory', len(inv.get('apiInfoList', [])))
        save(folder / 'upload.json', {'collection_id': c, 'inventory': [x.get('id') for x in inv['apiInfoList']], 'at_utc': utc()})
    config = {'apiCollectionId': c, 'type': 'COLLECTION_WISE', 'startTimestamp': 0, 'recurringDaily': False,
              'recurringWeekly': False, 'recurringMonthly': False, 'selectedTests': TEMPLATES, 'testName': label,
              'testRunTime': -1, 'maxConcurrentRequests': -1, 'overriddenTestAppUrl': '', 'testRoleId': '',
              'continuousTesting': False, 'sendSlackAlert': False, 'sendMsTeamsAlert': False,
              'testConfigsAdvancedSettings': [], 'cleanUpTestingResources': False, 'testSuiteIds': []}
    save(folder / 'effective-config.json', config)
    result = api('/api/startTest', config)
    rid = result['testingRunHexId']
    assert len(rid) == 24
    save(folder / 'started.json', {'run_id': rid, 'collection_id': c, 'at_utc': utc()})
    return rid


def emitted(m):
    req, resp = m['request'], m['response']
    headers = req.get('headers') or {}
    if isinstance(headers, str):
        headers = json.loads(headers)
    h = {k.lower(): v for k, v in headers.items()}
    cookie = h.get('cookie')
    if isinstance(cookie, list):
        assert len(cookie) == 1
        cookie = cookie[0]
    u = urlsplit(req['url'])
    query = u.query or req.get('queryParams') or ''
    body = resp.get('body')
    try:
        body = json.loads(body) if isinstance(body, str) else body
    except ValueError:
        pass
    return cookie, u.path, query, int(resp['statusCode']), body


def capture(row):
    cid = row['case_id']
    folder = OUT / 'cases' / cid
    started = load(folder / 'started.json')
    rid = started['run_id']
    raw = mongo("var r=d.testing_run.findOne({_id:ObjectId('" + rid + "')});"
                "var s=d.testing_run_result_summaries.findOne({testingRunId:r._id});"
                "print(EJSON.stringify({parent_run:r,summary:s,run_config:d.testing_run_config.findOne({_id:r.testIdConfig}),"
                "results:s?d.testing_run_result.find({testRunResultSummaryId:s._id}).toArray():[]}))")
    # The parent testing_run sometimes stays RUNNING after its result summary is COMPLETED with all
    # template results stored; treat the summary as authoritative and record the parent state.
    if not raw['summary'] or raw['summary']['state'] != 'COMPLETED':
        return False
    if len(raw['results']) < 3:
        return False
    assert raw['parent_run']['testingEndpoints']['apiCollectionId'] == started['collection_id']
    assert len(raw['results']) == 3 and {x['testSubType'] for x in raw['results']} == set(TEMPLATES), (cid, len(raw['results']))
    raw['captured_at_utc'] = utc()
    save(folder / 'mongo-evidence-private.json', raw)
    role = load(PRIVATE / 'cases' / cid / 'role-private.json')
    replay = load(PRIVATE / 'cases' / cid / 'replay.json')
    exp_path, _, exp_query = row['path'].partition('?')
    checks = []
    for r in raw['results']:
        children = r.get('testResults') or []
        msgs = [c.get('message') for c in children if c.get('message')]
        errors = [e for c in children for e in (c.get('errors') or [])]
        if msgs:
            sub = []
            for message in msgs:
                m = json.loads(message) if isinstance(message, str) else message
                cookie, path, query, status, body = emitted(m)
                exact = (cookie == role['expected_cookie'] and path == exp_path and query == exp_query
                         and status == replay['status'] and norm(body) == norm(replay['body']))
                sub.append({'exact_case_request_and_response': exact, 'actual_path': path, 'actual_query': query,
                            'actual_status': status, 'cookie_matches_requester': cookie == role['expected_cookie'],
                            'cookie_absent': cookie is None})
            checks.append({'template': r['testSubType'], 'result_id': oid(r['_id']),
                           'stage': 'ALERT' if r.get('vulnerable') else 'NO_ALERT',
                           'all_emitted_exact': all(s['exact_case_request_and_response'] for s in sub),
                           'emitted': sub})
        else:
            assert errors, (cid, r['testSubType'], 'no message and no error')
            checks.append({'template': r['testSubType'], 'result_id': oid(r['_id']), 'stage': 'NOT_SELECTED',
                           'reason': [str(e)[:300] for e in errors], 'message_absent': True})
    stages = [c['stage'] for c in checks]
    verdict = 'BOLA' if 'ALERT' in stages else ('정상' if 'NO_ALERT' in stages else '미검사')
    save(folder / 'completed.json', {'case_id': cid, 'run_id': rid, 'summary_id': oid(raw['summary']['_id']),
                                     'state': 'COMPLETED', 'parent_run_state': raw['parent_run']['state'],
                                     'at_utc': utc(), 'verdict': verdict,
                                     'raw_sha256': sha((folder / 'mongo-evidence-private.json').read_bytes()),
                                     'checks': checks})
    print(json.dumps({'instance': LABEL, 'case_id': cid, 'verdict': verdict,
                      'stages': {c['template']: c['stage'] for c in checks},
                      'exact': all(c.get('all_emitted_exact', True) for c in checks)}, ensure_ascii=False), flush=True)
    return True


def main():
    if sys.argv[1] == 'import':
        return import_templates()
    assert sys.argv[1] == 'run', 'usage: run_e1.py import|run [cases]'
    pre = load(RUN / 'preflight.json')
    assert pre['status'] == 'PASS' and len(pre['rows']) == 36
    freeze(pre)
    groups = defaultdict(list)
    only = set(sys.argv[2:])
    for row in pre['rows']:
        if not only or row['case_id'] in only:
            groups[row['role_value_sha256']].append(row)
    for _, rows in groups.items():
        pending = [r for r in rows if not (OUT / 'cases' / r['case_id'] / 'completed.json').exists()]
        if not pending:
            continue
        set_role(pending[0])
        inflight = []
        for row in pending:
            start(row)
            inflight.append((row, time.monotonic()))
            if len(inflight) >= 4:
                while inflight:
                    inflight = [(r, t) for r, t in inflight if not capture(r)]
                    assert all(time.monotonic() - t < 900 for r, t in inflight), 'scanner timeout'
                    if inflight:
                        time.sleep(3)
        while inflight:
            inflight = [(r, t) for r, t in inflight if not capture(r)]
            assert all(time.monotonic() - t < 900 for r, t in inflight), 'scanner timeout'
            if inflight:
                time.sleep(3)
    done = sum((OUT / 'cases' / r['case_id'] / 'completed.json').exists() for r in pre['rows'])
    print(json.dumps({'instance': LABEL, 'complete': done, 'total': 36}), flush=True)


if __name__ == '__main__':
    main()
