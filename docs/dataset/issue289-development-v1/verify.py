"""Verify a downloaded #289 handoff using only files in this directory."""
from __future__ import annotations

from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
FORBIDDEN = {'truth_status', 'attack_intent', 'expected_object_access',
             'expected_authentication', 'generator', 'based_on_request_ids'}
SENSITIVE_VALUE = re.compile(r'Bearer |apeye289_|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def rows(path):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line), line


def main():
    manifest = json.loads((HERE / 'manifest-v3.json').read_text(encoding='utf-8'))
    if (HERE.name not in (manifest['name'], 'issue289-' + manifest['name'])
            or manifest['schema'] != 'ap-eye.issue289.safe-handoff/3'):
        raise RuntimeError('wrong handoff manifest')
    if (digest(HERE / 'manifest-v2.json') != manifest['prior_manifest_v2_sha256']
            or digest(HERE / 'policy-observation-config.json') !=
            manifest['policy_observation_config_sha256']):
        raise RuntimeError('policy or prior manifest hash mismatch')
    for name, recorded in manifest['files'].items():
        path = HERE / name
        if not path.is_file() or path.stat().st_size != recorded['bytes'] or digest(path) != recorded['sha256']:
            raise RuntimeError(f'file hash mismatch: {name}')
    inputs, truths = {}, {}
    splits = Counter()
    sessions = {}
    for name in manifest['files']:
        if not name.endswith('-input.jsonl.gz'):
            continue
        split = name.removesuffix('-input.jsonl.gz')
        input_path, truth_path = HERE / name, HERE / f'{split}-truth.jsonl.gz'
        last_time = None
        session_set = set()
        input_count = 0
        for row, line in rows(input_path):
            rid = row['request_id']
            if rid in inputs or FORBIDDEN & row.keys() or SENSITIVE_VALUE.search(line):
                raise RuntimeError(f'unsafe or duplicate input: {rid}')
            if row['split'] != split or set(row['features']) != {
                'response_bytes', 'response_object_count', 'status_class', 'duration_ms',
                'request_bytes', 'query_param_count', 'record_sequential', 'owner_is_other'}:
                raise RuntimeError(f'input schema mismatch: {rid}')
            if last_time is not None and row['time'] < last_time:
                raise RuntimeError(f'input not time ordered: {split}')
            last_time = row['time']
            session_set.add(row['session_key'])
            inputs[rid] = row
            input_count += 1
        truth_count = 0
        for row, line in rows(truth_path):
            rid = row['request_id']
            if rid in truths or rid not in inputs or row['split'] != split or SENSITIVE_VALUE.search(line):
                raise RuntimeError(f'truth mismatch: {rid}')
            if split in ('train', 'calibration') and row['truth_status'] in (
                    'confirmed_exposure', 'blocked', 'inconclusive'):
                raise RuntimeError('attack or unknown in normal-only split')
            truths[rid] = row
            truth_count += 1
        if input_count != truth_count or input_count != manifest['files'][name]['rows']:
            raise RuntimeError(f'split row count mismatch: {split}')
        splits[split] = input_count
        sessions[split] = len(session_set)
    if len(inputs) != len(truths) or len(inputs) != manifest['selected_requests']:
        raise RuntimeError('input/truth request mismatch')
    process = []
    for row, line in rows(HERE / 'attack-process.jsonl.gz'):
        if SENSITIVE_VALUE.search(line):
            raise RuntimeError('unsafe model process row')
        process.append(row)
    missing_refs = []
    model_runs = set()
    for decision in process:
        model_runs.add(decision['run_id'])
        if any(rid not in inputs for rid in decision['actual_request_ids']):
            raise RuntimeError('model action missing from input')
        missing_refs.extend((decision['run_id'], decision['turn'], rid)
                            for rid in decision['based_on_request_ids'] if rid not in inputs)
    if len(model_runs) != manifest['ai_run_count']:
        raise RuntimeError('model run count mismatch')
    expected_missing = (1 if manifest['name'] == 'development-v1' else 0)
    if len(missing_refs) != expected_missing:
        raise RuntimeError(f'unexpected unresolved model refs: {missing_refs}')
    print(json.dumps({'verified_requests': len(inputs), 'splits': dict(splits),
                      'session_keys_by_split': sessions,
                      'ai_runs': len(model_runs), 'decision_rows': len(process),
                      'unresolved_model_response_refs': missing_refs}, sort_keys=True))


if __name__ == '__main__':
    main()
