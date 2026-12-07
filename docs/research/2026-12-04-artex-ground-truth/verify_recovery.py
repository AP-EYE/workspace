"""Check recovered evidence links directly against private logs, without printing values."""
import json
from recover_dvapi import RAW, PUBLIC, POLICY, RAW_SHA, HERE, sha, token, body
from urllib.parse import parse_qs


assert sha(RAW) == RAW_SHA
raw = {r['campaign_request_id']: r for r in
       [json.loads(x) for x in RAW.read_text(encoding='utf-8').splitlines()[1::2]]}
public = {r['request_id']: r for r in map(json.loads, PUBLIC.read_text(encoding='utf-8').splitlines())}
labels = [json.loads(x) for x in (HERE/'recovered-labels.jsonl').read_text().splitlines()]
summary = json.loads((HERE/'summary.json').read_text())
assert summary['public_sha256'] == sha(PUBLIC) and summary['policy_sha256'] == sha(POLICY)
assert len(labels) == 21 and len({r['request_id'] for r in labels}) == 21
verified = 0
for label in labels:
    if label['recovered_outcome'] == 'inconclusive':
        continue
    r = raw[label['request_id']]
    assert r['campaign_run_id'] == label['run_id'] and r['campaign_app'] == 'dvapi'
    assert public[label['request_id']]['outcome'] == label['old_outcome']
    if label['recovered_outcome'] == 'blocked':
        assert not token(r) and r['http_status'] == 401
        assert body(r, 'response') == {'message': 'Authentication failed. No token supplied', 'status': 'error'}
    else:
        owner = parse_qs(r['filebeat_source']['url']['query'])['username'][0]
        actor_profiles = [raw[x] for x in label['actor_profile_request_ids']]
        assert actor_profiles and all(p['campaign_run_id'] == r['campaign_run_id']
            and token(p) == token(r) and p['http_status'] == 200
            and p['filebeat_source']['url']['path'] == '/api/profile' for p in actor_profiles)
        actor_names = {body(p, 'response')['user']['username'] for p in actor_profiles}
        assert len(actor_names) == 1
        actor = next(iter(actor_names))
        assert (actor != owner) == (label['recovered_outcome'] == 'confirmed_exposure')
        write = raw[label['owner_write_request_id']]
        assert write['campaign_run_id'] == r['campaign_run_id'] and write['@timestamp'] < r['@timestamp']
        assert write['http_method'] == 'POST' and write['filebeat_source']['url']['path'] == '/api/addNote'
        assert write['http_status'] == 200 and body(write, 'response')['status'] == 'success'
        assert body(write, 'request')['note'] == body(r, 'response')['note']
        writer_profiles = [p for p in raw.values() if p['campaign_run_id'] == r['campaign_run_id']
            and p['campaign_app'] == 'dvapi' and p['http_method'] == 'GET' and p['http_status'] == 200
            and p['filebeat_source']['url']['path'] == '/api/profile' and token(p) == token(write)]
        assert writer_profiles and {body(p, 'response')['user']['username'] for p in writer_profiles} == {owner}
    verified += 1
assert verified == 7
assert summary['newly_resolved_from_inconclusive'] == {'blocked': 2, 'confirmed_exposure': 4}
assert sha(RAW) == RAW_SHA
(HERE/'verification.json').write_text(json.dumps({'evidence_chains_verified': verified,
    'new_evidence_chains': 6, 'original_private_and_public_hashes_verified': True,
    'policy_configuration_hash_verified': True, 'original_fixture_policy_independently_verified': False,
    'api_calls': 0}, indent=2) + '\n')
print('Verified 7 evidence chains, including 6 previously inconclusive; no API calls.')
