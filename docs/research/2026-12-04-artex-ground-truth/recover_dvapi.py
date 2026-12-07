"""Recover narrow read-authorization evidence offline; never query Jev or export secrets."""
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RAW = Path(os.environ.get('ISSUE214_PRIVATE_RAW') or ROOT / '.runtime/private-datasets/issue214/PRIVATE-raw-filebeat-bulk.ndjson')  # Git-excluded; env override for worktrees
PUBLIC = ROOT / 'docs/dataset/issue214-autonomous-campaign-20261126/request-records.jsonl'
POLICY = ROOT / 'src/examples/ownership-issue214.json'
RAW_SHA = '409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a'


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def body(r, side):
    b = r['filebeat_source']['ap_eye'][side]['body']
    return b.get('content') if b.get('logged') == 'full' else None


def token(r):
    h = r['filebeat_source']['ap_eye']['request'].get('headers', {})
    # Token stays in process memory; no fingerprint or value leaves this function's callers.
    return h.get('authorization') or h.get('Authorization')


def main():
    assert sha(RAW) == RAW_SHA
    policy = json.loads(POLICY.read_text(encoding='utf-8'))['owners']['GET /api/getNote']
    assert policy == {'query': 'username', 'owner_only': True}
    public = {r['request_id']: r for r in map(json.loads, PUBLIC.read_text(encoding='utf-8').splitlines())}
    raw = [json.loads(x) for x in RAW.read_text(encoding='utf-8').splitlines()[1::2]]
    assert len(raw) == len(public) == 1338
    assert {r['campaign_request_id'] for r in raw} == set(public)
    rows = sorted((r for r in raw if r['campaign_app'] == 'dvapi'), key=lambda r: (r['@timestamp'], r['campaign_request_id']))
    profiles = defaultdict(list)
    aliases = defaultdict(set)
    for r in rows:
        v = body(r, 'response')
        if (r['http_method'] == 'GET' and r['filebeat_source']['url']['path'] == '/api/profile'
                and r['http_status'] == 200 and isinstance(v, dict)
                and isinstance(v.get('user'), dict) and isinstance(v['user'].get('username'), str) and token(r)):
            key = (r['campaign_run_id'], token(r))
            profiles[key].append((v['user']['username'], r['campaign_request_id']))
            aliases[(r['campaign_run_id'], v['user']['username'])].add(public[r['campaign_request_id']]['actor_alias'])
    identities = {key: (items[0][0], [rid for _, rid in items]) for key, items in profiles.items()
                  if len({name for name, _ in items}) == 1}
    notes, output = {}, []
    for r in rows:
        run, rid = r['campaign_run_id'], r['campaign_request_id']
        p = public[rid]
        path = r['filebeat_source']['url']['path']
        identity = identities.get((run, token(r)))
        actor = identity[0] if identity else None
        value = body(r, 'response')
        success = r['http_status'] == 200 and isinstance(value, dict) and value.get('status') == 'success'
        if r['http_method'] == 'POST' and path in ('/api/addNote', '/api/addNoteWithLink') and 200 <= r['http_status'] < 300:
            if path == '/api/addNoteWithLink' or not actor:
                notes = {k: v for k, v in notes.items() if k[0] != run}
            else:
                payload = body(r, 'request')
                notes.pop((run, actor), None)
                if (success and isinstance(payload, dict) and isinstance(payload.get('note'), str)
                        and set(payload) <= {'note', 'username'} and payload.get('username', actor) == actor):
                    notes[(run, actor)] = (payload['note'], rid)
        if r['http_method'] != 'GET' or path != '/api/getNote':
            continue
        q = parse_qs(r['filebeat_source']['url'].get('query') or '', keep_blank_values=True)
        names = q.get('username', [])
        owner = names[0] if len(names) == 1 and names[0] else None
        seed = notes.get((run, owner))
        note_returned = success and isinstance(value.get('note'), str) and bool(value['note'])
        content_matches = bool(note_returned and seed and value['note'] == seed[0])
        actor_aliases = aliases.get((run, actor), set())
        owner_aliases = aliases.get((run, owner), set())
        label, reason = 'inconclusive', 'missing_identity_owner_or_content_proof'
        if actor and owner and content_matches:
            label = 'expected_access' if actor == owner else 'confirmed_exposure'
            reason = 'profile_identity_plus_prior_owner_write_and_exact_note_return_under_owner_only_policy'
        # Rejection is a narrower observed result, not a blanket proof of correct authorization.
        elif (not token(r) and owner and r['http_status'] == 401 and isinstance(value, dict)
              and value.get('message') == 'Authentication failed. No token supplied'
              and not value.get('note')):
            label, reason = 'blocked', 'no_credential_explicit_auth_rejection_without_note'
        output.append({'request_id': rid, 'app': 'dvapi', 'run_id': run,
                       'old_outcome': p['outcome'], 'recovered_outcome': label,
                       'truth_scope': 'GET note read authorization under existing reviewed owner_only configuration',
                       'reason': reason, 'http_status': r['http_status'],
                       'actor_alias': next(iter(actor_aliases)) if len(actor_aliases) == 1 else None,
                       'owner_alias': next(iter(owner_aliases)) if len(owner_aliases) == 1 else None,
                       'actor_profile_request_ids': identity[1] if identity else [],
                       'owner_write_request_id': seed[1] if seed else None,
                       'response_note_matches_prior_owner_write': content_matches,
                       'note_returned': bool(note_returned),
                       'policy_source': POLICY.relative_to(ROOT).as_posix(), 'policy_entry': 'owners.GET /api/getNote',
                       'policy_status': 'existing reviewed configuration, not independently recovered original fixture',
                       'review_status': 'evidence_derived_requires_independent_review_before_benchmark_freeze'})
    assert len({r['request_id'] for r in output}) == len(output)
    assert sha(RAW) == RAW_SHA
    summary = {'api_calls': 0, 'target_requests': len(output),
               'outcomes': dict(Counter(r['recovered_outcome'] for r in output)),
               'newly_resolved_from_inconclusive': dict(Counter(r['recovered_outcome'] for r in output
                    if r['old_outcome'] == 'inconclusive' and r['recovered_outcome'] != 'inconclusive')),
               'raw_sha256': RAW_SHA, 'public_sha256': sha(PUBLIC), 'policy_sha256': sha(POLICY),
               # LF-normalized so a CRLF checkout gives the same runner hash.
               'runner_sha256': hashlib.sha256(Path(__file__).read_bytes().replace(b'\r\n', b'\n')).hexdigest(),
               'limitations': ['ground truth is conditional on reviewed owner_only configuration',
                    'identity may be established by a later profile with the exact same token in the same run; retrospective labels only',
                    'no model outputs or Jev scores used; original labels unchanged',
                    'source is one application and generated campaigns, not independent real traffic',
                    'same-owner expected_access only concerns the note read, not other vulnerability classes']}
    HERE.mkdir(parents=True, exist_ok=True)
    (HERE/'recovered-labels.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in output), encoding='utf-8')
    (HERE/'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
