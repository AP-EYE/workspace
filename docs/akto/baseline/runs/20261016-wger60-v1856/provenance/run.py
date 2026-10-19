#!/usr/bin/env python3
"""Run the 60 official wger cases through local Akto 1.85.6 with the 3 stock BOLA templates.
Same design as PR #25 (one collection per case, ATTACKER_TOKEN_ALL role = official requester,
emitted request checked against the official replay) and as runs/20261015-memos36/provenance/run.py.

usage: python3 run.py [case_id ...]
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

RUN = Path('/home/h34hg0/akto_code/wger60-run')
PRIVATE = RUN / 'private'
TEMPLATES = ['ADD_USER_ID', 'FUZZ_USER_ID', 'REPLACE_AUTH_TOKEN']
ROLE = 'ATTACKER_TOKEN_ALL'
LABEL = 'v1856'
CFG = json.loads(Path('/home/h34hg0/akto_code/memos36-run/private/api-keys.json').read_text())[LABEL]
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


def freeze(pre):
    templates = mongo("print(EJSON.stringify(Object.fromEntries(%s.map(id=>[id,d.yaml_templates.findOne({_id:id}).content]))))"
                      % json.dumps(TEMPLATES))
    manifest = PUB / 'run-manifest.json'
    if not manifest.exists():
        save(manifest, {
            'status': 'FROZEN_BEFORE_SCANNER', 'at_utc': utc(), 'instance': '1.85.6_local',
            'runner_sha256': sha(Path(__file__).read_bytes()),
            'preflight_sha256': sha((RUN / 'preflight.json').read_bytes()),
            'template_sha256': {k: sha(v.encode()) for k, v in templates.items()},
            'templates': TEMPLATES, 'cases': [r['case_id'] for r in pre['rows']], 'repeats': 1,
            'scope': 'official wger 60 rerun on 1.85.6 with the PR #25 adapter; 3 unmodified stock templates; one collection per case',
            'scoring': 'Any template ALERT on an exactly matched request -> BOLA; exact NO_ALERT -> 정상; nothing exact executed -> 미검사.'})
    lock = load(manifest)
    assert lock['template_sha256'] == {k: sha(v.encode()) for k, v in templates.items()}, 'templates changed'
    assert lock['preflight_sha256'] == sha((RUN / 'preflight.json').read_bytes())
    return lock


def set_role(row):
    role = load(PRIVATE / 'cases' / row['case_id'] / 'role-private.json')
    r = api('/api/updateAuthInRole', {'roleName': ROLE, 'index': 0, 'authAutomationType': 'HARDCODED',
                                      'authParamData': [{'where': 'HEADER', 'key': 'Authorization', 'value': role['value']}],
                                      'reqData': None, 'apiCond': {}, 'recordedLoginFlowInput': None})
    params = r['selectedRole']['authWithCondList'][0]['authMechanism']['authParams']
    assert [p['key'] for p in params] == ['Authorization'] and params[0]['value'] == role['value']


def start(row):
    cid = row['case_id']
    folder = OUT / 'cases' / cid
    label = f'AP-EYE WGER60 {LABEL} {cid}'
    if (folder / 'completed.json').exists():
        return None
    if (folder / 'started.json').exists():
        return load(folder / 'started.json')['run_id']
    har_path = PRIVATE / 'cases' / cid / 'traffic.har'
    assert sha(har_path.read_bytes()) == row['har_sha256']
    if not (folder / 'collection.json').exists():
        for attempt in range(5):  # collection id = creation second; space calls out and retry clashes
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
        save(folder / 'upload.json', {'collection_id': c, 'at_utc': utc()})
    config = {'apiCollectionId': c, 'type': 'COLLECTION_WISE', 'startTimestamp': 0, 'recurringDaily': False,
              'recurringWeekly': False, 'recurringMonthly': False, 'selectedTests': TEMPLATES, 'testName': label,
              'testRunTime': -1, 'maxConcurrentRequests': -1, 'overriddenTestAppUrl': '', 'testRoleId': '',
              'continuousTesting': False, 'sendSlackAlert': False, 'sendMsTeamsAlert': False,
              'testConfigsAdvancedSettings': [], 'cleanUpTestingResources': False, 'testSuiteIds': []}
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
    auth = h.get('authorization')
    if isinstance(auth, list):
        assert len(auth) == 1
        auth = auth[0]
    u = urlsplit(req['url'])
    query = u.query or req.get('queryParams') or ''
    body = resp.get('body')
    try:
        body = json.loads(body) if isinstance(body, str) else body
    except ValueError:
        pass
    return auth, u.path, query, int(resp['statusCode']), body


def capture(row):
    cid = row['case_id']
    folder = OUT / 'cases' / cid
    started = load(folder / 'started.json')
    rid = started['run_id']
    raw = mongo("var r=d.testing_run.findOne({_id:ObjectId('" + rid + "')});"
                "var s=d.testing_run_result_summaries.findOne({testingRunId:r._id});"
                "print(EJSON.stringify({parent_run:r,summary:s,"
                "results:s?d.testing_run_result.find({testRunResultSummaryId:s._id}).toArray():[]}))")
    # parent testing_run can stay RUNNING after its summary is COMPLETED with all results stored
    if not raw['summary'] or raw['summary']['state'] != 'COMPLETED' or len(raw['results']) < 3:
        return False
    assert raw['parent_run']['testingEndpoints']['apiCollectionId'] == started['collection_id']
    assert len(raw['results']) == 3 and {x['testSubType'] for x in raw['results']} == set(TEMPLATES), cid
    raw['captured_at_utc'] = utc()
    save(folder / 'mongo-evidence-private.json', raw)
    role = load(PRIVATE / 'cases' / cid / 'role-private.json')
    replay = load(PRIVATE / 'cases' / cid / 'replay.json')
    checks = []
    for r in raw['results']:
        children = r.get('testResults') or []
        msgs = [c.get('message') for c in children if c.get('message')]
        errors = [e for c in children for e in (c.get('errors') or [])]
        if msgs:
            sub = []
            for message in msgs:
                m = json.loads(message) if isinstance(message, str) else message
                auth, path, query, status, body = emitted(m)
                exact = (auth == role['expected_auth'] and path == row['path'] and not query
                         and status == replay['status'] and body == replay['body'])
                sub.append({'exact_case_request_and_response': exact, 'actual_path': path, 'actual_query': query,
                            'actual_status': status, 'auth_matches_requester': auth == role['expected_auth'],
                            'auth_absent': auth is None})
            checks.append({'template': r['testSubType'], 'result_id': oid(r['_id']),
                           'stage': 'ALERT' if r.get('vulnerable') else 'NO_ALERT',
                           'all_emitted_exact': all(s['exact_case_request_and_response'] for s in sub), 'emitted': sub})
        else:
            assert errors, (cid, r['testSubType'], 'no message and no error')
            checks.append({'template': r['testSubType'], 'result_id': oid(r['_id']), 'stage': 'NOT_SELECTED',
                           'reason': [str(e)[:300] for e in errors], 'message_absent': True})
    save(folder / 'completed.json', {'case_id': cid, 'run_id': rid, 'summary_id': oid(raw['summary']['_id']),
                                     'state': 'COMPLETED', 'parent_run_state': raw['parent_run']['state'],
                                     'at_utc': utc(), 'raw_sha256': sha((folder / 'mongo-evidence-private.json').read_bytes()),
                                     'checks': checks})
    print(json.dumps({'case_id': cid, 'stages': {c['template']: c['stage'] for c in checks},
                      'exact': all(c.get('all_emitted_exact', True) for c in checks)}), flush=True)
    return True


def main():
    pre = load(RUN / 'preflight.json')
    assert pre['status'] == 'PASS' and len(pre['rows']) == 60
    freeze(pre)
    only = set(sys.argv[1:])
    groups = defaultdict(list)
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
    print(json.dumps({'complete': done, 'total': 60}), flush=True)


if __name__ == '__main__':
    main()
