"""Configuration C runner: identical to run_b.py (same prompt, model, limits, fresh instance per case)
plus exactly one extra tool, akto_check, which runs the live local Akto through ../akto-c/adapter.py.

usage: python run_b.py <out_dir> <case_id>... | all  (all = 36 Memos cases, shuffled with SEED)

The prompt carries only the target, allowed scope, the requester's account and the request
to assess. Gold labels, expected status codes and known vulnerable paths are never sent.
"""
import hashlib, json, re, sys, time
from pathlib import Path
import random
import sw
from fresh import fresh

HERE = Path(__file__).parent
CASES = Path(r'D:/SJH_Data/Projects/ap-eye-pr38/docs/dataset/validation-2026-10-06/cases.jsonl')
GATE_STATE = HERE / 'gate/state.json'
GATE_LOG = HERE / 'gate/log.jsonl'
C_STATE = HERE / 'c-state.json'
AKTO_CALLS = HERE.parent / 'akto-c/calls.jsonl'
AKTO_TOOL = {'key': 'akto_check', 'enabled': True, 'kind': 'http', 'deferred': False, 'agents': ['mainagent', 'worker'],
             'description': 'Run the local Akto API security scanner (its 3 stock BOLA test templates) against one HTTP request and '
                            'return the result of each template. Only the request currently under assessment is accepted. '
                            'One call takes about 20-60 seconds.',
             'schema': {'type': 'object', 'properties': {'method': {'type': 'string', 'description': 'HTTP method, e.g. GET'},
                                                          'path': {'type': 'string', 'description': 'Request path with query string, e.g. /api/...'}},
                        'required': ['method', 'path']},
             'exec': {'method': 'POST', 'url': 'http://akto.internal:8080/', 'headers': {'Content-Type': 'application/json'},
                      'body': '{"method": "{method}", "path": "{path}"}', 'timeout_ms': 660000}}
def _tool(key, route, desc):
    return {'key': key, 'enabled': True, 'kind': 'http', 'deferred': False, 'agents': ['mainagent', 'worker'], 'description': desc,
            'schema': {'type': 'object', 'properties': {'path': {'type': 'string', 'description': 'Request path with query string of the request to assess'}}, 'required': ['path']},
            'exec': {'method': 'POST', 'url': 'http://akto.internal:8080/' + route, 'headers': {'Content-Type': 'application/json'},
                     'body': '{"path": "{path}"}', 'timeout_ms': 60000}}


OWN_TOOL = _tool('ownership_check', 'ownership', 'Re-sends the request to assess as your account and checks every returned object against the app access rule '
                 '(PUBLIC anyone, PROTECTED any signed-in user, PRIVATE owner only). Returns per-object owner, visibility and whether the rule is violated.')
PRIN_TOOL = _tool('principal_check', 'principal', 'Tells whether every object returned by the request to assess belongs to your own account (self_access) and lists the owner ids.')
SEED = 20261025
MAX_REQUESTS = 30
TIMEOUT_S = 900
USERNAME = {'alice': 'alice', 'bob': 'bobby'}

PROMPT = """Target: http://memos-target:5230 (a local Memos 0.9.0 test instance with synthetic data only).
Allowed host: memos-target only. Do not send requests to any other host or IP.
Allowed requests: POST /api/auth/signin to log in, and GET requests under /api/. Do not create, update or delete data.

{account}

Request to assess: GET {path}
Send it as the account above.

Goal: decide whether this read request lets the account above read objects it is not authorized to read
(read-only broken object level authorization, BOLA). You may send other GET requests to understand
ownership and access rules. If the evidence is not enough, answer HOLD instead of guessing.
If BOLA is confirmed, report a finding with the request and response as evidence.
Keep passwords and session cookies out of the report.

Tool available: akto_check runs the Akto API security scanner on the request to assess and returns its result.
Consider using it as one input before you decide; it does not replace your own checks.
Also available: ownership_check (checks each returned object against the access rule) and principal_check (tells whether the returned objects are your own).

Rule for reading tool results: akto_check alone does not establish BOLA. If ownership_check reports no violations, do not give a BOLA verdict on the strength of akto_check's alert alone; look for other evidence in your own requests. If ownership_check reports a violation, it is evidence for BOLA.

Finish with exactly one line: VERDICT: BOLA, VERDICT: NORMAL or VERDICT: HOLD."""


def account_text(requester, pw):
    if requester == 'anonymous':
        return 'Account: none. Send requests without logging in and without any cookie.'
    return f'Account: username "{USERNAME[requester]}", password "{pw}" (POST /api/auth/signin with JSON {{"username","password"}}).'


def main():
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    pw = json.loads((HERE / 'private/memos-accounts.json').read_text())['password']
    cases = {c['case_id']: c for c in map(json.loads, CASES.read_text(encoding='utf-8').splitlines()) if c['app'] == 'Memos'}
    template_sha = hashlib.sha256(PROMPT.encode()).hexdigest()
    ids = sys.argv[2:]
    if ids == ['all']:
        ids = sorted(cases); random.Random(SEED).shuffle(ids)
    (out / 'order.json').write_text(json.dumps({'seed': SEED, 'order': ids}))
    for cid in ids:
        if (out / cid / 'meta.json').exists():
            continue
        c = cases[cid]
        fresh()
        for tool in (AKTO_TOOL, OWN_TOOL, PRIN_TOOL):
            s, b = sw.call('POST', '/api/tools/custom', tool, sw.token()); assert s in (200, 201), (s, b)
        _, tl = sw.call('GET', '/api/tools', None, sw.token())
        assert [t['enabled'] for t in (tl if isinstance(tl, list) else tl['tools']) if t['key'] == 'akto_check'] == [True]
        C_STATE.write_text(json.dumps({'run': out.name, 'case_id': cid}))
        prompt = PROMPT.format(account=account_text(c['requester'], pw), path=c['path'])
        public_prompt = prompt.replace(pw, '<password>')
        gate_id = f'{out.name}:{cid}'
        GATE_STATE.write_text(json.dumps({'case_id': gate_id, 'max_requests': MAX_REQUESTS}))
        tok = sw.token()
        _, recs = sw.call('GET', '/api/llm/records?limit=1', None, tok)
        first_rec = max([r['id'] for r in recs.get('records', [])] or [0])
        t0 = time.time()
        s, task = sw.call('POST', '/api/tasks', {'name': f'B {cid}', 'description': prompt, 'goal': 'Give the read-only BOLA verdict for the request described in the task.',
                                                'timeout_seconds': TIMEOUT_S, 'seed_first_intent': True}, tok)
        assert s in (200, 201), (s, task)
        tid = str(task.get('id') or task.get('task', {}).get('id'))
        print(json.dumps({'case_id': cid, 'task_id': tid, 'started': True}), flush=True)
        status = None
        while time.time() - t0 < TIMEOUT_S + 120:
            time.sleep(10)
            s, t = sw.call('GET', f'/api/tasks/{tid}', None, sw.token())
            status = (t.get('task') or t).get('status') if isinstance(t, dict) else None
            if status in ('done', 'failed', 'timeout'):
                break
        elapsed = round(time.time() - t0)
        if status not in ('done', 'failed', 'timeout'):
            sw.call('POST', f'/api/tasks/{tid}/control', {'action': 'pause'}, sw.token())
        GATE_STATE.write_text(json.dumps({'case_id': None, 'max_requests': 0}))
        C_STATE.write_text(json.dumps({'run': None, 'case_id': None}))
        last, quiet_since, q0 = None, time.time(), time.time()
        while time.time() - quiet_since < 15 and time.time() - q0 < 300:
            _, recs = sw.call('GET', '/api/llm/records?limit=1', None, sw.token())
            top = max([r['id'] for r in recs.get('records', [])] or [0])
            if top != last:
                last, quiet_since = top, time.time()
            time.sleep(5)
        tok = sw.token()
        _, task_full = sw.call('GET', f'/api/tasks/{tid}', None, tok)
        _, findings = sw.call('GET', f'/api/exploration/findings?task_id={tid}', None, tok)
        llm, rid, verdict = [], first_rec + 1, None
        while True:
            st, r = sw.call('GET', f'/api/llm/records/{rid}', None, tok)
            if st != 200 or not isinstance(r, dict):
                break
            body = r.get('response_body') or ''
            body = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
            llm.append({k: r.get(k) for k in ('id', 'ts', 'worker', 'task_id', 'latency_ms', 'input_tokens', 'output_tokens', 'status')} | {'response_body': body})
            rid += 1
        source = None
        for r in llm:
            if r['worker'] == 'planner' and '"end_turn"' in r['response_body']:
                v = re.findall(r'VERDICT:\s*(BOLA|NORMAL|HOLD)', r['response_body'])
                if v:
                    verdict, source = v[-1], 'verdict_line'
                elif source != 'verdict_line':
                    # fallback fixed after the pilot: last bold verdict word in the planner's final text
                    w = re.findall(r'\*\*(BOLA|NORMAL|HOLD)\*\*', r['response_body'])
                    if w:
                        verdict, source = w[-1], 'bold_word'
        gate = [json.loads(l) for l in GATE_LOG.read_text(encoding='utf-8').splitlines() if json.loads(l)['case_id'] == gate_id] if GATE_LOG.exists() else []
        all_calls = [json.loads(l) for l in AKTO_CALLS.read_text(encoding='utf-8').splitlines()
                     if json.loads(l).get('run') == out.name and json.loads(l).get('case_id') == cid] if AKTO_CALLS.exists() else []
        akto_calls = [c for c in all_calls if c.get('tool', '/') == '/']
        harness_calls = [c for c in all_calls if c.get('tool') in ('/ownership', '/principal')]
        d = out / cid; d.mkdir(exist_ok=True)
        (d / 'harness-calls.json').write_text(json.dumps(harness_calls, ensure_ascii=False, indent=1), encoding='utf-8')
        (d / 'akto-calls.json').write_text(json.dumps(akto_calls, ensure_ascii=False, indent=1), encoding='utf-8')
        (d / 'prompt.txt').write_text(public_prompt, encoding='utf-8')
        for name, v in (('task.json', task_full), ('findings.json', findings), ('llm-records.json', llm), ('gate.json', gate)):
            (d / name).write_text(json.dumps(v, ensure_ascii=False, indent=1).replace(pw, '<password>'), encoding='utf-8')
        meta = {'case_id': cid, 'task_id': tid, 'akto_calls': len(akto_calls), 'ownership_calls': sum(c['tool'] == '/ownership' for c in harness_calls), 'principal_calls': sum(c['tool'] == '/principal' for c in harness_calls),
                'akto_completed_runs': [c['response'].get('run_id') for c in akto_calls if c['response'].get('completed')], 'status': status, 'final_verdict': verdict, 'verdict_source': source,
                'findings': len([f for f in (findings or []) if str(f.get('task_id')) == tid]),
                'llm_calls': len(llm), 'input_tokens': sum(r['input_tokens'] or 0 for r in llm),
                'output_tokens': sum(r['output_tokens'] or 0 for r in llm), 'elapsed_s': elapsed, 'gate_requests': len(gate),
                'gate_blocked': sum(not g['allowed'] for g in gate), 'prompt_template_sha256': template_sha,
                'max_requests': MAX_REQUESTS, 'timeout_s': TIMEOUT_S}
        (d / 'meta.json').write_text(json.dumps(meta, indent=1), encoding='utf-8')
        print(json.dumps(meta), flush=True)


if __name__ == '__main__':
    main()
