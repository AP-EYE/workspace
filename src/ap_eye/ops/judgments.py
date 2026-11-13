"""Policy-consumer seam: explicit object-policy adoption and historical rejudgment.

This accepts the existing object projection after operator review. It does not
generate/translate #149 API policies or promote configured identities to verified.
"""
import hashlib
from psycopg.types.json import Jsonb

from ap_eye.evidence import capture_context
from ap_eye.evidence_reuse import assess_reuse
from ap_eye.targets import identifier, parse_config
from ap_eye.scanner.artex import now


def rejudge(conn, *, scan_id, username, config_value, policy_id, version, source_ref, query_keys):
    with conn.transaction():
        # Serialize version creation and comparison; a concurrent adoption cannot overwrite it.
        conn.execute('SELECT pg_advisory_xact_lock(164166)')
        return _rejudge(conn, scan_id=scan_id, username=username, config_value=config_value,
                        policy_id=policy_id, version=version, source_ref=source_ref, query_keys=query_keys)


def _rejudge(conn, *, scan_id, username, config_value, policy_id, version, source_ref, query_keys):
    row = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind='scan_evidence'", (scan_id + ':evidence:1',)).fetchone()
    if not row:
        raise ValueError('terminal_evidence_required')
    scan = row['payload']
    config = parse_config(config_value)
    # Supplied independently by the adopting operator; never reconstructed from the saved scan.
    key_ids = {a.get('query_proof', {}).get('key_id') for a in scan['context']['apis']}
    key_ids.discard(None)
    key_id = next(iter(key_ids)) if len(key_ids) == 1 else None
    expected = capture_context(config, redact=lambda x: x, query_keys=query_keys, query_key_id=key_id)
    entries = [{'api_key': api.key, 'record_id': obj.object_id,
                'policy': obj.policy.as_dict() if obj.policy else None}
               for api in config.apis for obj in api.objects]
    spec = {'schema': 'operator-object-policy/1', 'policy_id': policy_id, 'version': version,
            'source_ref': source_ref, 'entries': entries}
    policy_ref = 'policy:' + hashlib.sha256(f'{policy_id}@{version}'.encode()).hexdigest()
    old = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind='scan_policy'", (policy_ref,)).fetchone()
    if old and old['payload']['spec'] != spec:
        raise ValueError('policy_version_already_exists')
    policy = old['payload'] if old else {'spec': spec, 'adopted': True, 'adopted_by': username,
                                        'adopted_at': now(), 'source': 'operator_adopted_object_policy'}
    findings = []
    for f in scan['findings']:
        reader = f['reader_account']
        api = next((a for a in config.apis if a.key == f['api_key']), None)
        obj = next((o for o in api.objects if identifier(o.object_id) == identifier(f['record_id'])), None) if api else None
        decision = assess_reuse(scan, expected_context=expected, api_key=f['api_key'], object_id=f['record_id'],
                                owner_account=f['owner_account'], reader_account=reader,
                                required_types={'record_id': ['integer', 'string'], 'owner': ['integer', 'string']},
                                require_roles=False, require_verified_identity=True, temporal_scope='historical')
        # The current producer records operator assertions, not verified identity. Preserve the hold.
        # A future policy consumer/verifier can supply a separately reviewed evaluator implementation.
        findings.append({'api_key': f['api_key'], 'record_id': f['record_id'], 'reader_account': reader,
                         'verdict': '보류', 'reason': ', '.join(decision.get('reasons', [])) or 'policy_consumer_required',
                         'reuse': decision, 'policy_available': bool(obj and obj.policy)})
    import secrets
    judgment_id = 'judgment:' + secrets.token_hex(16)
    payload = {'scan_id': scan_id, 'evidence_ref': scan_id + ':evidence:1', 'policy_ref': policy_ref,
               'policy_id': policy_id, 'policy_version': version, 'evaluated_at': now(),
               'temporal_scope': 'historical', 'evaluator_version': 'reuse-gate/1',
               'evidence_version': scan['execution']['evidence_version'],
               'identity_basis': 'operator_config_unverified', 'findings': findings}
    with conn.transaction():
        if not old:
            conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'scan_policy',%s,%s)",
                         (policy_ref, username, Jsonb(policy)))
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'scan_judgment',%s,%s)",
                     (judgment_id, username, Jsonb(payload)))
    return {'id': judgment_id, 'payload': payload}
