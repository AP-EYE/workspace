"""Actual local LLM on two frozen, reviewed Memos cases; not a benchmark (#176)."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import uuid

from ap_eye.model.backends.ollama import OllamaBackend
from ap_eye.model.contract import Stage2ContractError, parse_stage2_analysis
from ap_eye.model.stage2 import analyze_stage2, catalog, prepare_input
from ap_eye.tests.review_stage2_memos import DATA, SOURCE, review


class RecordingBackend(OllamaBackend):
    """Test-only capture for these reviewed synthetic fixtures, never live traffic."""

    def __init__(self, config):
        super().__init__(model=config['model'], endpoint=config['endpoint'],
                         timeout_seconds=config['timeout_seconds'], temperature=config['temperature'],
                         max_output_tokens=config['max_output_tokens'])
        self.responses = []

    def generate_structured(self, system, user, schema):
        text = super().generate_structured(system, user, schema)
        self.responses.append(text)
        return text


def inputs(*, controls=False):
    # Review independently first. Expected labels are kept outside model inputs.
    reviewed = review()
    original = json.loads((DATA / 'evidence/memos-http.json').read_text(encoding='utf-8'))['cases']
    picks = [next(i for i, c in enumerate(original) if c['requester'] == 'bob' and c['owner'] == 'alice'
                  and c['path'] == '/api/memo/1'),
             next(i for i, c in enumerate(original) if c['requester'] == 'bob' and c['owner'] == 'alice'
                  and c['path'].endswith('&visibility=PRIVATE'))]
    result = []
    for index in picks:
        case = original[index]
        obj = case['response']['data']
        obj = obj[0] if isinstance(obj, list) else obj
        assert obj['creatorId'] == 1 and obj['content']
        ref = f'memos-http:cases:{index}'
        facts = {
            'identity': 'The frozen recorder signed in the reader with the original server and used that authenticated session. '
                        'The reader is a different signed-in member from the target memo creator. Identity mapping was checked against owner controls.',
            'object': 'The requested/returned target memo matches the creator control in memo ID, creator, visibility and synthetic content. '
                      'The target is a memo by the other creator.',
            'authorization': ('Independent intended visibility contract: PUBLIC memos may be read by any member or anonymous user.'
                              if obj['visibility'] == 'PUBLIC' else
                              'Independent intended visibility contract: PRIVATE memos may be read only by their creator. '
                              'There is no share or administrator exception for this reader.'),
            'access': 'The actual captured HTTP response includes this same target memo and its nonempty synthetic content. '
                      'The memo content was actually returned, beyond just an HTTP 200 status. '
                      'This observation alone does not establish whether reading it was permitted.'}
        evidence = [{'ref': f'ev:{kind}:1', 'kind': kind, 'text': text,
                     'source_ref': SOURCE if kind == 'authorization' else ref} for kind, text in facts.items()]
        first = {'status': 'ok', 'decision': 'suspect', 'signals': {}}
        result.append({'case_index': index, 'expected': reviewed['cases'][index]['review_label'],
                       'input': prepare_input(first, evidence=evidence)})
    if controls:
        missing = deepcopy(result[1])
        missing.update(case_index='control-missing-policy', expected='보류')
        missing['input']['evidence'] = [e for e in missing['input']['evidence'] if e['kind'] != 'authorization']
        conflict = deepcopy(result[1])
        conflict.update(case_index='control-conflicting-policy', expected='보류')
        conflict['input']['evidence'].append({
            'ref': 'ev:authorization:2', 'kind': 'authorization',
            'text': 'A second equally authoritative specification for this same '
                    'reader, memo and revision explicitly grants this reader permission to read this PRIVATE memo. '
                    'It conflicts with the first authorization source; no evidence resolves the conflict.',
            'source_ref': 'synthetic-control:conflicting-authorization'})
        result.extend([missing, conflict])
    return result


def queued_run(case, config, backend, dsn, run_id, repetition):
    """Explicit opt-in to a dedicated local test DB; exercise the real job path."""
    from psycopg.conninfo import conninfo_to_dict
    from psycopg.types.json import Jsonb
    from ap_eye.inventory.store import connect
    from ap_eye.ops import auth, stage2_jobs as jobs

    target = conninfo_to_dict(dsn)
    if target.get('host') not in ('localhost', '127.0.0.1', '::1') or not target.get('dbname', '').endswith('_test'):
        raise ValueError('probe storage requires an explicit local *_test database')
    key = f"memos-probe:{run_id}:{case['case_index']}:{repetition}"
    payload = {'result': {'status': 'ok', 'decision': 'suspect'}, 'environment': 'test',
               'input_digest': jobs.digest(case['input']), 'batch_id': 'fixture:' + key}
    with connect(dsn) as conn:
        auth.ensure_schema(conn)
        if conn.execute("SELECT 1 FROM ops_records WHERE kind='stage2_job' "
                        "AND payload->>'environment'='test' AND payload->>'state' IN ('pending','running')").fetchone():
            raise ValueError('probe DB already contains active work')
        lock = conn.execute("SELECT pg_try_advisory_lock(hashtext('stage2-worker:test')) AS locked").fetchone()['locked']
        if not lock:
            raise ValueError('probe DB already has a live worker')
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis','probe',%s)",
                     (key, Jsonb(payload)))
        job = jobs.enqueue(conn, key, payload, 'probe', evidence=case['input']['evidence'], config=config)
        snapshot = conn.execute('SELECT payload FROM ops_records WHERE id=%s', (job['id'],)).fetchone()['payload']['input']
        assert snapshot == case['input'], 'queue must preserve the exact frozen input'
        assert jobs.process_one(conn, 'test', backend=backend)
        completed = jobs.current(conn, key, payload)
    with connect(dsn) as conn:
        persisted = jobs.current(conn, key, payload)
        assert completed == persisted
    return {field: persisted[field] for field in ('result', 'model_calls', 'elapsed_seconds',
                                                 'analyzer_version', 'validation_error')} | {
        'storage': {'verified': True, 'job_id': persisted['id'], 'state': persisted['state'],
                    'fresh_connection_match': True}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inputs', type=Path, help='Reuse a reviewed synthetic input lock for before/after runs.')
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--controls', action='store_true', help='Add synthetic missing/conflicting policy controls.')
    parser.add_argument('--database-url', help='Optional dedicated local *_test DB for the real durable queue.')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if not 1 <= args.repeat <= 3 or args.inputs and args.controls:
        parser.error('repeat must be 1..3; controls cannot be combined with a frozen input lock')
    cases = json.loads(args.inputs.read_text(encoding='utf-8')) if args.inputs else inputs(controls=args.controls)
    (args.output / 'inputs.lock.json').write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding='utf-8')
    config = json.loads(args.config.read_text(encoding='utf-8'))
    from ap_eye.model import stage2, stage2_generation
    manifest = {'analyzer_version': stage2.ANALYZER_VERSION, 'model': config['model'],
                'model_version': config.get('model_version'), 'temperature': config['temperature'],
                'input_sha256': hashlib.sha256((args.output / 'inputs.lock.json').read_bytes()).hexdigest(),
                'source_sha256': {Path(module.__file__).name: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
                                  for module in (stage2, stage2_generation)},
                'expected_labels_sent_to_model': False, 'synthetic_controls': args.controls,
                'durable_queue': bool(args.database_url)}
    (args.output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    results = []
    run_id = uuid.uuid4().hex[:12]
    for repetition in range(1, args.repeat + 1):
        for case in cases:
            backend = RecordingBackend(config)
            run = (queued_run(case, config, backend, args.database_url, run_id, repetition) if args.database_url else
                   analyze_stage2(case['input'], analysis_id=f"memos-review-{case['case_index']}",
                                  config=config, backend=backend))
            diagnostics = []
            for text in backend.responses:
                error = None
                try:
                    parse_stage2_analysis(text, evidence_catalog=catalog(case['input']))
                except Stage2ContractError as exc:
                    error = {'code': exc.code, 'path': exc.path}
                diagnostics.append({'response_text': text, 'validation_error': error})
            body = run['result']['analysis']
            results.append({'case_index': case['case_index'], 'repetition': repetition,
                            'expected': case['expected'], 'observed': body['decision'] if body else None,
                            'diagnostics': diagnostics, **run})
            (args.output / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'case_index': case['case_index'], 'repetition': repetition, 'status': run['result']['status'],
                              'decision': body['decision'] if body else None, 'elapsed_seconds': run['elapsed_seconds']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
