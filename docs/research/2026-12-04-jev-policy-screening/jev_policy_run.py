"""Re-ask hosted Jev on the 109 rule-passed requests, now with endpoint policy and requester identity.

Same projection, history window, criteria and model as the live-first run
(workspace-293-jev provenance/live-runner.py). Only changes: state.policy, state.ownership,
and the instruction sentence that said no policy is supplied.
Usage: python jev_policy_run.py prepare [--extra] [--out FILE] | python jev_policy_run.py execute --key-file PATH [--requests FILE]
prepare never overwrites: committed requests*.jsonl are run evidence, so a fresh prepare needs --out (e.g. requests-new.jsonl).
--extra (2026-12-06): after the #302 review fixed the policy table, 18 more requests pass the rules.
Only those are prepared, into requests-extra.jsonl; the 109 already sent stay unchanged.
"""
import argparse
from collections import Counter, defaultdict, deque
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.request import Request, build_opener
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GT = ROOT / 'docs/research/2026-12-04-artex-ground-truth'  # #302 ground truth
JEV_ROOT = ROOT
sys.path.insert(0, str(JEV_ROOT / 'src'))
spec = importlib.util.spec_from_file_location('live_runner', JEV_ROOT / 'docs/research/2026-12-04-jev-artex/provenance/live-runner.py')
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)
from ap_eye.research.jev_probe import ENDPOINT, INPUT_USD_PER_MILLION, MODEL, NoRedirect, digest, read_answer  # noqa: E402
from ap_eye.research.jev_artex import Projection  # noqa: E402
sys.path.insert(0, str(GT))
from label_all import RAW  # noqa: E402
from prefilter import stage  # noqa: E402

OUT = HERE / 'jev-policy'
QUESTION = live.QUESTION.replace(
    'No authorization policy or ownership oracle is supplied.',
    'state.policy gives the reviewed access rule for this endpoint and where the owner appears. '
    'state.ownership gives the pseudonymized identity of the requester, resolved from a self lookup '
    'with the same credential in this run, or says it is unknown. Compare the requester with the owner '
    'value at the stated location using equal references.')

# (app, path regex) -> (rule text, owner location text)
POLICY = [
    ('dvapi', r'/api/getNote', 'owner_only: a note may be read only by its owner', 'query parameter username'),
    ('dvapi', r'/api/getSolves', 'owner_only: solves may be read only by the same user', 'response /username'),
    ('dvapi', r'/api/user/.*', 'not defined: no reviewed rule says whether other users may read this profile', 'response /user/username'),
    ('vulnshop', r'/api/users/.+', 'owner_only: a user record may be read only by that user', 'path id and response /user/id'),
    ('vulnshop', r'/api/orders/.+', 'owner_only: an order may be read only by its buyer', 'response /order/user_id'),
    ('vulnshop', r'/api/users', 'admin_only function: list of all users', 'not object specific'),
    ('vulnshop', r'/api/admin/.+', 'admin_only function: aggregate statistics, no per-user object', 'not object specific'),
    ('crapi', r'/workshop/api/management/.+', 'admin_only function: list of all users', 'not object specific'),
    ('crapi', r'/identity/api/v2/vehicle/[^/]+/location', 'owner_only: a vehicle location may be read only by its owner', 'response /email'),
    ('vuln-bank', r'/api/v1/payments/merchant_id/.+', 'owner_only: a merchant may read only its own payments', 'response /payments/items/merchant_id (every item)'),
    ('vuln-bank', r'/api/v1/payments/.+', 'owner_only: a payment may be read only by its merchant', 'response /payment/merchant_id'),
    # Added with --extra (#302 review): these were wrongly treated as caller-scoped before.
    ('vulnshop', r'/api/cart', 'owner_only: a cart may be read only by its owner; query user_id selects whose cart is returned', 'query parameter user_id, else the caller'),
    ('vulnshop', r'/api/orders', 'owner_only: an order list may be read only by its buyer; query user_id selects whose orders are returned', 'query parameter user_id, else the caller'),
    ('vuln-bank', r'/api/transactions', 'owner_only: account transactions may be read only by the account holder', 'query parameter account_number'),
    ('dvapi', r'/api/login', 'no GET API: unknown paths render a static 404 page', 'not object specific'),
]


def policy_for(app, path):
    for a, p, rule, where in POLICY:
        if a == app and re.fullmatch(p, path):
            return {'rule': rule, 'owner_location': where}
    raise KeyError((app, path))


def identities(raw, pub):
    ident = defaultdict(set)
    for r in raw:
        v = r['filebeat_source']['ap_eye']['response']['body']
        v = v.get('content') if v.get('logged') == 'full' else None
        if r['http_status'] != 200 or not isinstance(v, dict):
            continue
        k = (r['campaign_run_id'], pub[r['campaign_request_id']]['actor_alias'])
        p = r['filebeat_source']['url']['path']
        if p == '/api/profile' and isinstance(v.get('user'), dict):
            ident[k].add(v['user'].get('username'))
        elif p == '/identity/api/v2/user/dashboard' and v.get('email'):
            ident[k].add(v['email'])
        elif p == '/api/cart' and 'user_id' in v:
            ident[k].add(v['user_id'])
        elif p == '/api/v1/merchants/me' and isinstance(v.get('merchant'), dict):
            ident[k].add(v['merchant']['id'])
    return {k: next(iter(s)) for k, s in ident.items() if len(s) == 1}


def prepare(extra=False, out=None):
    sent = {json.loads(x)['request_id'] for x in (OUT / 'requests.jsonl').read_text(encoding='utf-8').splitlines()} if extra else set()
    pub = {r['request_id']: r for r in map(json.loads, live.DATASET.joinpath('request-records.jsonl').read_text(encoding='utf-8').splitlines())}
    raw = [json.loads(x) for x in RAW.read_text(encoding='utf-8').splitlines()[1::2]]
    who = identities(raw, pub)
    projector = Projection(os.urandom(32))
    histories = defaultdict(lambda: deque(maxlen=3))
    rows = []
    for record in sorted(raw, key=lambda r: (r['campaign_run_id'], r['@timestamp'], r['campaign_request_id'])):
        current = projector.observation(record['filebeat_source'])
        history = histories[record['campaign_run_id']]
        if current['method'] == 'GET' and stage(record) is None and record['campaign_request_id'] not in sent:
            app = record['campaign_app']
            me = who.get((record['campaign_run_id'], pub[record['campaign_request_id']]['actor_alias']))
            auth = current['authorization_header_present']
            state = {'current_request': current, 'previous_requests_same_run': list(history),
                     'policy': policy_for(app, unquote(record['filebeat_source']['url']['path'])),
                     'ownership': {'requester_identity': projector.ref(me) if me is not None and auth else
                                   ('anonymous' if not auth else 'unknown'),
                                   'source': 'self lookup with the same credential in this run'},
                     'history_scope': 'up to three past requests of this run; no future events',
                     'projection': 'all JSON strings pseudonymized; secrets removed; non-JSON bodies omitted'}
            payload = {'model': MODEL, 'state': state,
                       'questions': {'screening': {'type': 'choice', 'instructions': QUESTION, 'criteria': live.CRITERIA}}}
            enc = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
            while len(enc) > 16000 and state['previous_requests_same_run']:
                state['previous_requests_same_run'].pop(0)
                enc = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
            assert len(enc) <= 16000
            rows.append({'request_id': record['campaign_request_id'], 'app': app, 'payload_sha256': digest(enc), 'payload': payload})
        history.append(current)
    OUT.mkdir(exist_ok=True)
    if extra:  # every request sent before must still pass the rules
        passed = {r['campaign_request_id'] for r in raw if r['http_method'] == 'GET' and stage(r) is None}
        assert sent <= passed, sorted(sent - passed)
    with (OUT / (out or ('requests-extra.jsonl' if extra else 'requests.jsonl'))).open('x', encoding='utf-8') as fh:
        fh.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    print(json.dumps({'prepared': len(rows), 'apps': dict(Counter(r['app'] for r in rows)),
                      'requester_known': sum(r['payload']['state']['ownership']['requester_identity'].startswith('ref_') for r in rows),
                      'max_bytes': max(len(json.dumps(r['payload'], ensure_ascii=False).encode()) for r in rows)}))


def execute(key_file, name='results', requests='requests.jsonl'):
    key = Path(key_file).read_text(encoding='utf-8').strip()
    rows = [json.loads(x) for x in (OUT / requests).read_text(encoding='utf-8').splitlines()]
    # Any prepared file is accepted (109 + 18 committed, 127 from a fresh prepare); each payload must match its frozen hash.
    assert rows and len({r['request_id'] for r in rows}) == len(rows)
    assert all(digest(json.dumps(r['payload'], ensure_ascii=False, allow_nan=False).encode()) == r['payload_sha256'] for r in rows)
    opener, results, tokens = build_opener(NoRedirect()), [], 0
    with (OUT / f'{name}.jsonl').open('x', encoding='utf-8') as fh:
        for item in rows:
            if tokens * INPUT_USD_PER_MILLION / 1e6 > 0.05:
                raise SystemExit('cost guard $0.05 reached')
            enc = json.dumps(item['payload'], ensure_ascii=False, allow_nan=False).encode()
            t = time.perf_counter()
            req = Request(ENDPOINT, data=enc, method='POST', headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
            with opener.open(req, timeout=45) as resp:
                data = json.loads(resp.read(1_000_001).decode().replace(key, '[REDACTED]'))
            choice, probs, _ = read_answer(data)
            tokens += data['usage']['input_tokens']
            res = {'request_id': item['request_id'], 'app': item['app'], 'model': data['model'], 'choice': choice,
                   'probabilities': probs, 'usage': data['usage'], 'latency_ms': round((time.perf_counter() - t) * 1000, 3),
                   'payload_sha256': item['payload_sha256']}
            results.append(res)
            fh.write(json.dumps(res) + '\n')
    print(json.dumps({'completed': len(results), 'choices': dict(Counter(r['choice'] for r in results)),
                      'input_tokens': tokens, 'estimated_usd': tokens * INPUT_USD_PER_MILLION / 1e6}))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('command', choices=['prepare', 'execute'])
    ap.add_argument('--key-file')
    ap.add_argument('--name', default='results')
    ap.add_argument('--requests', default='requests.jsonl')
    ap.add_argument('--extra', action='store_true')
    ap.add_argument('--out')
    a = ap.parse_args()
    prepare(a.extra, a.out) if a.command == 'prepare' else execute(a.key_file, a.name, a.requests)
