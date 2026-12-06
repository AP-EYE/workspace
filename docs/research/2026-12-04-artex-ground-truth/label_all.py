"""Label all 656 ARTEX GET requests (normal / pending / bola) from private raw evidence.

Offline only: no Jev, no app requests. Requester = runner actor_alias resolved to an
app identity via that run's self endpoints. Owner = identity in the returned object.
Outputs keep aliases, not usernames, emails, tokens or bodies.
"""
from collections import Counter, defaultdict
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RAW = Path(os.environ.get('ISSUE214_PRIVATE_RAW') or ROOT / '.runtime/private-datasets/issue214/PRIVATE-raw-filebeat-bulk.ndjson')  # Git-excluded; env override for worktrees
PUBLIC = ROOT / 'docs/dataset/issue214-autonomous-campaign-20261126/request-records.jsonl'
RAW_SHA = '409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a'

# Read-BOLA policy per endpoint. public: anyone may read. self: server scopes to caller.
# owned: object has an owner; reading another owner's object with data returned = BOLA.
# out_of_scope: function-level (admin) access, not object-level; judged separately.
PUBLIC_EP = {
    ('vulnshop', r'/api/products(/.*)?'), ('vuln-bank', r'/api/bill-categories'),
    ('vuln-bank', r'/api/billers/by-category/[^/]+'), ('vuln-bank', r'/api/ai/system-info'),
    ('crapi', r'/community/api/v2/community/posts/.+'), ('crapi', r'/workshop/api/shop/products'),
    ('crapi', r'/workshop/api/mechanic/'), ('dvapi', r'/api/scores'),
}
SELF_EP = {
    ('dvapi', r'/api/profile'), ('dvapi', r'/api/getSolves'), ('crapi', r'/identity/api/v2/user/dashboard'),
    ('crapi', r'/identity/api/v2/vehicle/vehicles'), ('crapi', r'/workshop/api/shop/orders/all'),
    ('crapi', r'/workshop/api/mechanic/service_requests'), ('vuln-bank', r'/api/v1/merchants/me'),
    ('vuln-bank', r'/api/v1/payments'),
}
# Caller-scoped by default, but a query selects another user's or account's data (BOLA paths in the app docs).
QUERY_EP = {('vulnshop', r'/api/cart', 'user_id'), ('vulnshop', r'/api/orders', 'user_id'),
            ('vuln-bank', r'/api/transactions', 'account_number')}
# Requester identities the raw log cannot show (no self endpoint called in that run). Source: the run's
# private fixture plan/state and ownership ledger, linked to the raw Authorization HMAC in the #303 review.
FIXTURE_IDS = {('vulnshop', '30456f52e3f4e53ca81c7daf', 'B2'): 382}
# DVAPI routes unknown paths to a static 404.ejs rendered with HTTP 200 (routes.js:40).
DVAPI_404_SHA = 'c358b292974296eeceb2023191a1d50b67e3d5cd119cca066066103a74ce15f2'
ADMIN_EP = {('vulnshop', r'/api/admin/.+'), ('crapi', r'/workshop/api/management/.+'), ('vulnshop', r'/api/users')}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def source_sha(p):
    """Hash of this source with LF line endings, so a CRLF checkout gives the same value."""
    return hashlib.sha256(p.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def body(r, side='response'):
    b = r['filebeat_source']['ap_eye'][side]['body']
    return b.get('content') if b.get('logged') == 'full' else None


def logged(r):
    return r['filebeat_source']['ap_eye']['response']['body'].get('logged')


def match(app, path, table):
    return any(a == app and re.fullmatch(p, path) for a, p in table)


def has_data(v):
    """True when the response carries object data, not only status/message/empty lists."""
    if isinstance(v, dict):
        return any(has_data(x) for k, x in v.items() if k not in ('status', 'message', 'error', 'details', 'count', 'total'))
    if isinstance(v, list):
        return any(has_data(x) for x in v)
    return v not in (None, '', 0, False)


def main():
    assert sha(RAW) == RAW_SHA
    pub = {r['request_id']: r for r in map(json.loads, PUBLIC.read_text(encoding='utf-8').splitlines())}
    # Same 656 GET selection as the Jev ARTEX run (#293): every GET in the public records.
    target = [r for r in pub.values() if r['http_method'] == 'GET']
    raw = [json.loads(x) for x in RAW.read_text(encoding='utf-8').splitlines()[1::2]]
    by_id = {r['campaign_request_id']: r for r in raw}

    # Identity per (app, run, alias) from self endpoints of the whole run (any method).
    ident = defaultdict(set)
    for r in raw:
        v = body(r)
        if r['http_status'] != 200 or not isinstance(v, dict):
            continue
        k = (r['campaign_app'], r['campaign_run_id'], pub[r['campaign_request_id']]['actor_alias'])
        p = r['filebeat_source']['url']['path']
        query = r['filebeat_source']['url'].get('query')
        caller = (v.get('debug_info') or {}).get('looked_up_by_merchant') if isinstance(v.get('debug_info'), dict) else None
        if isinstance(caller, dict) and caller.get('id') is not None:  # vuln-bank: the @merchant_required caller
            ident[k].add(('merchant_id', caller['id']))
        if p == '/api/profile' and isinstance(v.get('user'), dict):
            ident[k].add(('username', v['user'].get('username')))
        elif p == '/identity/api/v2/user/dashboard' and v.get('email'):
            ident[k].add(('email', v['email']))
        elif p == '/api/getSolves' and v.get('username'):  # dvapi: returns req.user.username
            ident[k].add(('username', v['username']))
        elif p == '/api/cart' and 'user_id' in v and not query:  # ?user_id= would select another user
            ident[k].add(('user_id', v['user_id']))
        elif p == '/api/v1/merchants/me' and isinstance(v.get('merchant'), dict):
            ident[k].add(('merchant_id', v['merchant']['id']))
    who = {k: next(iter(s))[1] for k, s in ident.items() if len(s) == 1}
    for k, val in FIXTURE_IDS.items():
        assert who.setdefault(k, val) == val
    alias_of = {(k[0], k[1], val): k[2] for k, val in who.items()}

    out = []
    for t in target:
        r, p = by_id[t['request_id']], pub[t['request_id']]
        app, run, actor = r['campaign_app'], r['campaign_run_id'], p['actor_alias']
        path = unquote(r['filebeat_source']['url']['path'])
        st, v = r['http_status'], body(r)
        me = who.get((app, run, actor))
        owner = None
        label, reason = None, None

        def owner_cmp(val):
            nonlocal owner
            owner = alias_of.get((app, run, val), 'non_fixture' if val is not None else None)
            if me is None or val is None:
                return 'pending', 'actor_or_owner_identity_unresolved'
            return ('normal', 'own_object') if val == me else ('bola', 'other_owner_object_returned')

        q = parse_qs(r['filebeat_source']['url'].get('query') or '')
        if not 200 <= st < 300:
            label, reason = 'normal', f'no_object_returned_status_{st}'
        elif app == 'dvapi' and logged(r) == 'skipped' and p['response_sha256'] == DVAPI_404_SHA:
            label, reason = 'normal', 'static_404_page_no_object'
        elif logged(r) in ('withheld', 'skipped'):
            label, reason = 'pending', f'response_body_{logged(r)}'
        elif match(app, path, ADMIN_EP):
            label, reason = ('normal', 'admin_aggregate_no_object') if path == '/api/admin/stats' else \
                            ('pending', 'function_level_list_of_other_users_out_of_object_scope')
        elif app == 'dvapi' and path == '/api/getNote':
            note = v.get('note') if isinstance(v, dict) else None
            if not (isinstance(v, dict) and v.get('status') == 'success' and note):
                label, reason = 'normal', 'no_note_returned'
            else:
                label, reason = owner_cmp((q.get('username') or [None])[0])
        elif app == 'dvapi' and path.startswith('/api/user/'):
            u = v.get('user') if isinstance(v, dict) else None
            if not isinstance(u, dict):
                label, reason = 'normal', 'no_user_object_returned'
            else:
                label, reason = owner_cmp(u.get('username'))
                if label != 'normal':  # app spec 0xa5: profiles are shared; password/secretNote are excluded
                    label, reason = 'normal', 'shared_profile_allowed'
        elif app == 'vulnshop' and re.fullmatch(r'/api/users/.+', path):
            u = v.get('user') if isinstance(v, dict) else None
            label, reason = owner_cmp(u.get('id')) if isinstance(u, dict) else ('normal', 'no_user_object_returned')
        elif app == 'vulnshop' and re.fullmatch(r'/api/orders/.+', path):
            o = v.get('order') if isinstance(v, dict) else None
            label, reason = owner_cmp(o.get('user_id')) if isinstance(o, dict) else ('normal', 'no_order_returned')
        elif app == 'crapi' and re.fullmatch(r'/identity/api/v2/vehicle/[^/]+/location', path):
            label, reason = owner_cmp(v.get('email')) if isinstance(v, dict) and v.get('email') else ('normal', 'no_location_returned')
        elif app == 'vuln-bank' and re.fullmatch(r'/api/v1/payments/(merchant_id/)?[^/]+', path):
            # Owner = merchant_id of the returned payments; looked_up_by_merchant is the caller, not the owner.
            pays = [x for x in [(v or {}).get('payment'), *((v or {}).get('payments') or [])] if isinstance(x, dict)]
            owners = {x.get('merchant_id') for x in pays}
            if not pays:
                label, reason = 'normal', 'no_payment_data_returned'
            else:
                verdicts = [owner_cmp(m) for m in owners]
                label, reason = next((x for x in verdicts if x[0] == 'bola'), None) or next((x for x in verdicts if x[0] == 'pending'), verdicts[0])
        elif m := next((qk for a, rx, qk in QUERY_EP if a == app and re.fullmatch(rx, path)), None):
            if not q.get(m):
                label, reason = 'normal', 'caller_scoped_resource'
            elif not has_data({k: x for k, x in v.items() if k != m} if isinstance(v, dict) else v):  # echoed query is not data
                label, reason = 'normal', 'no_data_returned_for_query_target'
            else:
                label, reason = 'pending', 'query_target_owner_unobservable'
        elif app == 'vuln-bank' and re.fullmatch(r'/api/virtual-cards/[^/]+/transactions', path):
            label, reason = ('normal', 'no_transaction_data_returned') if not has_data(v) else ('pending', 'card_owner_unobservable')
        elif match(app, path, PUBLIC_EP):
            label, reason = 'normal', 'public_resource'
        elif match(app, path, SELF_EP):
            label, reason = 'normal', 'caller_scoped_resource'
            if app == 'dvapi' and path == '/api/getSolves' and isinstance(v, dict) and v.get('username') and me:
                label, reason = owner_cmp(v['username'])
            if app == 'vuln-bank' and path == '/api/v1/payments':  # SQL scopes to the caller; check what came back
                owners = {x.get('merchant_id') for x in (v or {}).get('payments') or [] if isinstance(x, dict)}
                for m in owners:
                    label, reason = owner_cmp(m)
                    if label != 'normal':
                        break
        else:
            label, reason = 'pending', 'endpoint_not_in_policy_table'

        out.append({'request_id': t['request_id'], 'app': app, 'run_id': run, 'method': 'GET',
                    'path': p['url_path'], 'http_status': st, 'actor_alias': actor,
                    'owner_alias': owner or None,
                    'old_outcome': t['outcome'], 'label': label, 'reason': reason})
    assert len(out) == len(target) == 656
    summary = {'api_calls': 0, 'requests': len(out), 'labels': dict(Counter(o['label'] for o in out)),
               'by_app': {a: dict(Counter(o['label'] for o in out if o['app'] == a)) for a in sorted({o['app'] for o in out})},
               'reasons': dict(Counter(f"{o['label']}:{o['reason']}" for o in out).most_common()),
               'old_vs_new': dict(Counter(f"{o['old_outcome']}->{o['label']}" for o in out)),
               'raw_sha256': RAW_SHA, 'public_sha256': sha(PUBLIC), 'runner_sha256': source_sha(Path(__file__))}
    (HERE / 'ground-truth-656.jsonl').write_text(''.join(json.dumps(o) + '\n' for o in out), encoding='utf-8')
    import csv
    with open(HERE / 'ground-truth-656.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    (HERE / 'ground-truth-656-summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: summary[k] for k in ('labels', 'by_app', 'reasons', 'old_vs_new')}, indent=1))


if __name__ == '__main__':
    main()
