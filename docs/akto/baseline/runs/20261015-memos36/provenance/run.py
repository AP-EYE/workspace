#!/usr/bin/env python3
"""Run the 36 official Memos cases through one local Akto instance with the 3 stock BOLA
templates (same set and per-case-collection design as the PR #25 wger-60 run).

usage: python3 run.py v1785|v1856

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

RUN = Path('/home/h34hg0/akto_code/memos36-run')
PRIVATE = RUN / 'private'
TEMPLATES = ['ADD_USER_ID', 'FUZZ_USER_ID', 'REPLACE_AUTH_TOKEN']
ROLE = 'ATTACKER_TOKEN_ALL'

LABEL = sys.argv[1]
CFG = json.loads((PRIVATE / 'api-keys.json').read_text())[LABEL]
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


def freeze(pre):
    templates = mongo("print(EJSON.stringify(Object.fromEntries(%s.map(id=>[id,d.yaml_templates.findOne({_id:id}).content]))))"
                      % json.dumps(TEMPLATES))
    manifest = PUB / 'run-manifest.json'
    if not manifest.exists():
        save(OUT / 'stock-templates.json', templates)
        save(manifest, {
            'status': 'FROZEN_BEFORE_SCANNER', 'at_utc': utc(), 'instance': LABEL,
            'runner_sha256': sha(Path(__file__).read_bytes()),
            'preflight_sha256': sha((RUN / 'preflight.json').read_bytes()),
            'template_sha256': {k: sha(v.encode()) for k, v in templates.items()},
            'templates': TEMPLATES, 'cases': [r['case_id'] for r in pre['rows']], 'repeats': 1,
            'scope': 'official Memos 36: exact requester, path+query, method and expected response; 3 unmodified stock templates; one collection per case',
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
