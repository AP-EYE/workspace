"""Freeze, run, and score the corrected 49-case Stage 2 replay (#349).

The frozen cohort is historical, but every prepared input is rebuilt with the
current production session and Stage 2 code.  Private sessions and prompts stay
under the caller's runtime directory.  The public result contains only hashes,
categorical decisions, and numeric telemetry.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import Any, Callable
import urllib.error
import urllib.request

from ap_eye.collector.masking import stage2_prefix_previews_enabled
from ap_eye.collector.session import group_session
from ap_eye.model.connector import validate_local_endpoint
from ap_eye.model.contract import STAGE2_ERROR_CODES
from ap_eye.model.stage2 import ANALYZER_VERSION, analyze_stage2, local_authorization_evidence, prepare_session_input
from ap_eye.screening.ownership import Ownership
from ap_eye.experiments.table6_causal import RawSearch, canonical, file_digest, read_bulk


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_COHORT = ROOT / 'docs/research/2026-12-13-stage2-corrected-49/cohort.lock.json'
DEFAULT_GT = ROOT / 'docs/research/2026-12-04-artex-ground-truth/ground-truth-656.jsonl'
DEFAULT_OWNERSHIP = ROOT / 'src/examples/ownership-artex.json'

COHORT_SCHEMA = 'ap-eye.stage2-corrected-49-cohort/1'
FREEZE_SCHEMA = 'ap-eye.stage2-corrected-49-inputs/1'
RUN_SCHEMA = 'ap-eye.stage2-corrected-49-run/1'
SCORE_SCHEMA = 'ap-eye.stage2-corrected-49-score/1'
EXPECTED_CASES = 49
EXPECTED_COHORT_LOCK_SHA256 = 'ae4c6f8839ec730d8753d987d9de1834419d46655f6807b64c3d7adbcfaf75cf'
EXPECTED_IDS_SHA256 = '2161fed1e2953e1e2140b37e517841ddbd05631968ef49ce33ce069ce8df67dd'
EXPECTED_BULK_SHA256 = '409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a'
EXPECTED_GT_PROVENANCE_SHA256 = '7e9a5d3f11415dc9d1064e281609104388ab18bc3b6ae329e3305d3e193df9d4'
EXPECTED_GT_CANONICAL_SHA256 = 'f2a0c5a84f7583fc0609df952b796812dc5843814d1b2810d77a049b44641484'
EXPECTED_OWNERSHIP_CANONICAL_SHA256 = 'cd9b9cc5effbff2df7139e8446f5465993493b96d054ee2ec15b44421c2cb21f'
EXPECTED_LABELS = {'bola': 23, 'normal': 22, 'pending': 4}
MODEL_ENDPOINT = 'http://127.0.0.1:21434'
MODEL_NAME = 'qwen3.5:4b'
MODEL_DIGEST = 'd8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04'
FIRST = {'status': 'ok', 'decision': 'suspect'}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _digest(value: Any) -> str:
    return sha256(canonical(value)).hexdigest()


def _ids_digest(case_ids: list[str]) -> str:
    return sha256(('\n'.join(case_ids) + '\n').encode()).hexdigest()


def _read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'JSON object required: {path}')
    return value


def _read_jsonl(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError(f'JSON objects required: {path}')
    return rows


def canonical_json_digest(path: Path) -> str:
    return _digest(_read_json(path))


def canonical_jsonl_digest(path: Path) -> str:
    return sha256(b''.join(canonical(row) + b'\n' for row in _read_jsonl(path))).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write('\n')


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open('xb') as stream:
        for row in rows:
            stream.write(canonical(row) + b'\n')


def _append_jsonl(path: Path, row: dict) -> None:
    with path.open('ab') as stream:
        stream.write(canonical(row) + b'\n')


def _replace_json(path: Path, value: Any) -> None:
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write('\n')
    os.replace(temporary, path)


def load_cohort(path: Path) -> tuple[dict, list[str]]:
    cohort = _read_json(path)
    if _digest(cohort) != EXPECTED_COHORT_LOCK_SHA256:
        raise ValueError('cohort lock SHA-256 mismatch')
    case_ids = cohort.get('case_ids')
    if cohort.get('schema') != COHORT_SCHEMA:
        raise ValueError('unexpected cohort schema')
    if (not isinstance(case_ids, list) or len(case_ids) != EXPECTED_CASES
            or not all(isinstance(case_id, str) and len(case_id) == 32 for case_id in case_ids)
            or len(set(case_ids)) != EXPECTED_CASES):
        raise ValueError('cohort must contain 49 unique request IDs')
    if cohort.get('case_ids_sha256') != EXPECTED_IDS_SHA256 or _ids_digest(case_ids) != EXPECTED_IDS_SHA256:
        raise ValueError('cohort request IDs do not match the frozen 49')
    sources = cohort.get('source_sha256')
    if (not isinstance(sources, dict) or sources.get('private_bulk') != EXPECTED_BULK_SHA256
            or sources.get('ground_truth') != EXPECTED_GT_PROVENANCE_SHA256):
        raise ValueError('cohort source hashes do not match the frozen lineage')
    if cohort.get('expected_labels') != EXPECTED_LABELS:
        raise ValueError('cohort label distribution does not match the protocol')
    return cohort, case_ids


def freeze(*, private_bulk: Path, output_dir: Path, cohort_path: Path = DEFAULT_COHORT,
           ground_truth_path: Path = DEFAULT_GT, ownership_path: Path = DEFAULT_OWNERSHIP) -> dict:
    """Build private prepared inputs and a separate scoring key in a new directory."""
    if output_dir.exists():
        raise FileExistsError(f'output already exists: {output_dir}')
    if stage2_prefix_previews_enabled():
        raise ValueError('prefix previews must be disabled for this experiment')
    cohort, case_ids = load_cohort(cohort_path)
    bulk_hash = file_digest(private_bulk)
    gt_hash = canonical_jsonl_digest(ground_truth_path)
    ownership_hash = canonical_json_digest(ownership_path)
    if bulk_hash != EXPECTED_BULK_SHA256:
        raise ValueError('private bulk SHA-256 mismatch')
    if gt_hash != EXPECTED_GT_CANONICAL_SHA256:
        raise ValueError('ground truth canonical SHA-256 mismatch')
    if ownership_hash != EXPECTED_OWNERSHIP_CANONICAL_SHA256:
        raise ValueError('current ownership configuration canonical SHA-256 mismatch')

    ground_truth = _read_jsonl(ground_truth_path)
    labels = {row['request_id']: row['label'] for row in ground_truth}
    if set(case_ids) - labels.keys():
        raise ValueError('one or more cohort IDs are absent from ground truth')
    distribution = dict(Counter(labels[case_id] for case_id in case_ids))
    if distribution != EXPECTED_LABELS:
        raise ValueError('ground truth labels do not match 23/22/4')

    rows = read_bulk(private_bulk)
    anchors = {row.get('campaign_request_id'): row for row in rows if row.get('campaign_request_id') in set(case_ids)}
    if set(anchors) != set(case_ids):
        raise ValueError('one or more cohort anchors are absent from private bulk')
    search = RawSearch(rows)
    ownership = Ownership(_read_json(ownership_path))
    input_rows, scoring_rows, lock_rows = [], [], []
    local_states = Counter()
    for position, case_id in enumerate(case_ids, 1):
        source = anchors[case_id]['filebeat_source']
        anchor_request_id = source.get('http', {}).get('request', {}).get('id')
        if not isinstance(anchor_request_id, str) or not anchor_request_id:
            raise ValueError(f'anchor HTTP request ID missing for {case_id}')
        events = group_session(search, anchor_request_id, through_anchor=True)
        prepared = prepare_session_input(FIRST, events=events, ownership=ownership)
        input_hash = _digest(prepared)
        local = local_authorization_evidence(prepared.get('session'))
        local_states[json.dumps(local, sort_keys=True)] += 1
        input_rows.append({'case_id': case_id, 'input_sha256': input_hash, 'prepared_input': prepared})
        scoring_rows.append({'case_id': case_id, 'label': labels[case_id]})
        lock_rows.append({'position': position, 'case_id': case_id, 'input_sha256': input_hash,
                          'local_authorization_evidence': local})

    output_dir.mkdir(parents=True)
    _write_jsonl(output_dir / 'inputs.jsonl', input_rows)
    _write_jsonl(output_dir / 'scoring.jsonl', scoring_rows)
    lock = {
        'schema': FREEZE_SCHEMA,
        'created_at': _now(),
        'cohort_id': cohort['cohort_id'],
        'cohort_lock_sha256': EXPECTED_COHORT_LOCK_SHA256,
        'case_ids_sha256': EXPECTED_IDS_SHA256,
        'case_count': EXPECTED_CASES,
        'analyzer_version': ANALYZER_VERSION,
        'source_commit': cohort['source_commit'],
        'private_bulk_sha256': bulk_hash,
        'ground_truth_canonical_sha256': gt_hash,
        'ownership_canonical_sha256': ownership_hash,
        'prefix_previews': False,
        'inputs_sha256': file_digest(output_dir / 'inputs.jsonl'),
        'unique_input_sha256': len({row['input_sha256'] for row in input_rows}),
        'records': lock_rows,
    }
    _write_json(output_dir / 'inputs.lock.json', lock)
    manifest = {
        'schema': FREEZE_SCHEMA,
        'state': 'complete',
        'case_count': EXPECTED_CASES,
        'label_distribution': distribution,
        'unique_input_sha256': lock['unique_input_sha256'],
        'local_authorization_evidence_groups': len(local_states),
        'inputs_lock_sha256': file_digest(output_dir / 'inputs.lock.json'),
        'scoring_sha256': file_digest(output_dir / 'scoring.jsonl'),
    }
    _write_json(output_dir / 'freeze.json', manifest)
    return manifest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise urllib.error.HTTPError(req.full_url, code, 'redirect refused', headers, fp)


def probe_model(endpoint: str, model: str) -> str:
    endpoint = validate_local_endpoint(endpoint)
    if endpoint != MODEL_ENDPOINT or model != MODEL_NAME:
        raise ValueError('experiment requires qwen3.5:4b at 127.0.0.1:21434')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(endpoint + '/api/tags', headers={'Accept': 'application/json'})
    with opener.open(request, timeout=10) as response:
        payload = json.load(response)
    models = payload.get('models') if isinstance(payload, dict) else None
    match = next((item for item in models or [] if isinstance(item, dict)
                  and item.get('name') == model), None)
    digest = match.get('digest') if match else None
    if digest != MODEL_DIGEST:
        raise ValueError('local model digest does not match the frozen experiment')
    return digest


def _validate_frozen_inputs(input_dir: Path) -> tuple[dict, list[dict]]:
    lock = _read_json(input_dir / 'inputs.lock.json')
    rows = _read_jsonl(input_dir / 'inputs.jsonl')
    if lock.get('schema') != FREEZE_SCHEMA or lock.get('case_count') != EXPECTED_CASES:
        raise ValueError('invalid frozen input lock')
    if lock.get('case_ids_sha256') != EXPECTED_IDS_SHA256 or lock.get('analyzer_version') != ANALYZER_VERSION:
        raise ValueError('frozen input does not match the current analyzer/cohort')
    if lock.get('prefix_previews') is not False or stage2_prefix_previews_enabled():
        raise ValueError('prefix previews must be disabled for this experiment')
    if file_digest(input_dir / 'inputs.jsonl') != lock.get('inputs_sha256'):
        raise ValueError('frozen input file hash mismatch')
    records = lock.get('records')
    if not isinstance(records, list) or len(records) != EXPECTED_CASES or len(rows) != EXPECTED_CASES:
        raise ValueError('frozen input must contain 49 records')
    for row, record in zip(rows, records):
        if set(row) != {'case_id', 'input_sha256', 'prepared_input'}:
            raise ValueError('unexpected frozen input field')
        if row['case_id'] != record.get('case_id') or row['input_sha256'] != record.get('input_sha256'):
            raise ValueError('frozen input order does not match lock')
        if _digest(row['prepared_input']) != row['input_sha256']:
            raise ValueError('prepared input hash mismatch')
    if _ids_digest([row['case_id'] for row in rows]) != EXPECTED_IDS_SHA256:
        raise ValueError('frozen input IDs do not match the corrected 49')
    return lock, rows


_TELEMETRY_KEYS = {'attempt', 'elapsed_seconds', 'outcome', 'error_code', 'input_tokens', 'output_tokens',
                   'cached_input_tokens', 'reasoning_tokens'}


_PUBLIC_ERROR_CODES = frozenset(code for codes in STAGE2_ERROR_CODES.values() for code in codes)


def _safe_code(value: Any) -> str | None:
    return value if isinstance(value, str) and value in _PUBLIC_ERROR_CODES else None


def _safe_validation_error(value: Any) -> dict | None:
    # Paths and messages may contain arbitrary model output.
    code = _safe_code(value.get('code')) if isinstance(value, dict) else None
    return {'code': code} if code else None


def _safe_telemetry(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    output = []
    for item in value:
        if not isinstance(item, dict) or item.keys() - _TELEMETRY_KEYS:
            raise ValueError('unexpected model telemetry')
        clean = dict(item)
        if 'error_code' in clean:
            clean['error_code'] = _safe_code(clean['error_code'])
        output.append(clean)
    return output


def run(*, input_dir: Path, output_dir: Path, endpoint: str = MODEL_ENDPOINT, model: str = MODEL_NAME,
        model_digest: str = MODEL_DIGEST, analyzer: Callable[..., dict] = analyze_stage2,
        model_probe: Callable[[str, str], str] = probe_model) -> dict:
    """Invoke the current analyzer once per locked case.  This function never opens scoring.jsonl."""
    if output_dir.exists():
        raise FileExistsError(f'output already exists: {output_dir}')
    endpoint = validate_local_endpoint(endpoint)
    if endpoint != MODEL_ENDPOINT or model != MODEL_NAME or model_digest != MODEL_DIGEST:
        raise ValueError('model endpoint, name, or digest differs from the protocol')
    observed_digest = model_probe(endpoint, model)
    if observed_digest != model_digest:
        raise ValueError('running model digest differs from the protocol')
    lock, inputs = _validate_frozen_inputs(input_dir)
    config = {'backend': 'ollama', 'model': model, 'model_version': model_digest, 'endpoint': endpoint,
              'timeout_seconds': 300, 'temperature': 0, 'max_output_tokens': 2048, 'data_scope': 'summary'}
    config_hash = _digest(config)
    output_dir.mkdir(parents=True)
    cases_path = output_dir / 'cases.jsonl'
    manifest_path = output_dir / 'run.json'
    _write_jsonl(cases_path, [])
    manifest = {
        'schema': RUN_SCHEMA, 'state': 'running', 'started_at': _now(), 'completed_at': None,
        'case_count': EXPECTED_CASES, 'completed_cases': 0, 'analyzer_invocations': 0,
        'analyzer_version': ANALYZER_VERSION, 'inputs_lock_sha256': file_digest(input_dir / 'inputs.lock.json'),
        'config_sha256': config_hash, 'model': model, 'model_digest': model_digest,
    }
    _write_json(manifest_path, manifest)
    unavailable = None
    try:
        for position, row in enumerate(inputs, 1):
            manifest['analyzer_invocations'] = position
            outcome = analyzer(row['prepared_input'], analysis_id=row['case_id'], config=config)
            result = outcome.get('result') if isinstance(outcome, dict) else None
            if not isinstance(result, dict):
                raise ValueError('analyzer returned an invalid result')
            analysis = result.get('analysis')
            decision = analysis.get('decision') if isinstance(analysis, dict) else None
            record = {
                'position': position,
                'case_id': row['case_id'],
                'input_sha256': row['input_sha256'],
                'status': result.get('status'),
                'decision': decision,
                'error_code': _safe_code(result.get('error_code')),
                'model_calls': outcome.get('model_calls'),
                'elapsed_seconds': outcome.get('elapsed_seconds'),
                'model_call_telemetry': _safe_telemetry(outcome.get('model_call_telemetry')),
                'validation_error': _safe_validation_error(outcome.get('validation_error')),
                'validated_result_sha256': _digest(result),
                'analyzer_version': outcome.get('analyzer_version'),
            }
            _append_jsonl(cases_path, record)
            manifest['completed_cases'] = position
            _replace_json(manifest_path, manifest)
            print(f"{position}/{EXPECTED_CASES} {row['case_id'][:8]} -> {decision or '-'} "
                  f"({record['status']}, calls={record['model_calls']}, "
                  f"{record['elapsed_seconds']:.1f}s)", flush=True)
            if record['status'] == 'unavailable':
                unavailable = record['error_code'] or 'model_unavailable'
                break
    except (Exception, KeyboardInterrupt) as error:
        manifest.update(state='incomplete', completed_at=_now(),
                        error_code=f'runner_exception:{type(error).__name__}',
                        cases_sha256=file_digest(cases_path))
        _replace_json(manifest_path, manifest)
        raise
    if unavailable:
        manifest.update(state='incomplete', completed_at=_now(), error_code=unavailable,
                        cases_sha256=file_digest(cases_path))
        _replace_json(manifest_path, manifest)
        raise RuntimeError(f'model became unavailable: {unavailable}')
    manifest.update(state='complete', completed_at=_now(), error_code=None,
                    cases_sha256=file_digest(cases_path))
    _replace_json(manifest_path, manifest)
    return manifest


def score(*, input_dir: Path, run_dir: Path, output: Path) -> dict:
    """Open the scoring key only after a complete run and write a safe public summary."""
    if output.exists():
        raise FileExistsError(f'output already exists: {output}')
    run_manifest = _read_json(run_dir / 'run.json')
    if run_manifest.get('schema') != RUN_SCHEMA or run_manifest.get('state') != 'complete':
        raise ValueError('run is not complete')
    if file_digest(run_dir / 'cases.jsonl') != run_manifest.get('cases_sha256'):
        raise ValueError('run cases hash mismatch')
    lock, inputs = _validate_frozen_inputs(input_dir)
    inputs_lock_sha256 = file_digest(input_dir / 'inputs.lock.json')
    if run_manifest.get('inputs_lock_sha256') != inputs_lock_sha256:
        raise ValueError('run input lock does not match the scoring input lock')
    freeze_manifest = _read_json(input_dir / 'freeze.json')
    if (freeze_manifest.get('schema') != FREEZE_SCHEMA or freeze_manifest.get('state') != 'complete'
            or freeze_manifest.get('inputs_lock_sha256') != file_digest(input_dir / 'inputs.lock.json')
            or freeze_manifest.get('scoring_sha256') != file_digest(input_dir / 'scoring.jsonl')):
        raise ValueError('scoring key does not match the completed freeze')
    scoring = _read_jsonl(input_dir / 'scoring.jsonl')
    cases = _read_jsonl(run_dir / 'cases.jsonl')
    expected_ids = [row['case_id'] for row in inputs]
    if [row.get('case_id') for row in scoring] != expected_ids or [row.get('case_id') for row in cases] != expected_ids:
        raise ValueError('run, scoring, and input orders differ')
    if any(case.get('input_sha256') != row['input_sha256'] for case, row in zip(cases, inputs)):
        raise ValueError('run case input hashes do not match the frozen inputs')
    labels = {row['case_id']: row['label'] for row in scoring}
    if dict(Counter(labels.values())) != EXPECTED_LABELS:
        raise ValueError('scoring labels do not match 23/22/4')
    decisions = {'BOLA': 'bola', '정상': 'normal', '보류': 'pending', None: 'error'}
    matrix: dict[str, Counter] = {key: Counter() for key in ('bola', 'normal', 'pending')}
    public_rows = []
    for case in cases:
        gold = labels[case['case_id']]
        predicted = ('error' if case.get('status') != 'ok'
                     else decisions.get(case.get('decision'), 'error'))
        matrix[gold][predicted] += 1
        # Older run directories may predate error filtering.
        public_rows.append({
            **case, 'gold': gold, 'predicted': predicted,
            'error_code': _safe_code(case.get('error_code')),
            'validation_error': _safe_validation_error(case.get('validation_error')),
            'model_call_telemetry': _safe_telemetry(case.get('model_call_telemetry')),
        })
    input_groups = Counter(row['input_sha256'] for row in inputs)
    correct = sum(matrix[label][label] for label in matrix)
    model_calls = sum(int(case.get('model_calls') or 0) for case in cases)
    decisive = sum(row['predicted'] in ('bola', 'normal') for row in public_rows)
    decisive_correct = sum(row['predicted'] == row['gold'] and row['predicted'] in ('bola', 'normal')
                           for row in public_rows)
    bola_tp, bola_fp, bola_fn = matrix['bola']['bola'], matrix['normal']['bola'] + matrix['pending']['bola'], \
        matrix['bola']['normal'] + matrix['bola']['pending'] + matrix['bola']['error']
    bola_precision = bola_tp / (bola_tp + bola_fp) if bola_tp + bola_fp else 0.0
    bola_recall = bola_tp / (bola_tp + bola_fn) if bola_tp + bola_fn else 0.0
    summary = {
        'schema': SCORE_SCHEMA,
        'cohort_id': lock['cohort_id'],
        'case_count': EXPECTED_CASES,
        'unique_input_sha256': len(input_groups),
        'duplicate_input_groups': sum(count > 1 for count in input_groups.values()),
        'analyzer_invocations': run_manifest['analyzer_invocations'],
        'model_calls': model_calls,
        'zero_model_call_cases': sum(not case.get('model_calls') for case in cases),
        'one_model_call_cases': sum(case.get('model_calls') == 1 for case in cases),
        'internal_retry_calls': sum(max(0, int(case.get('model_calls') or 0) - 1) for case in cases),
        'analyzer_elapsed_seconds': round(sum(float(case.get('elapsed_seconds') or 0) for case in cases), 3),
        'model_call_elapsed_seconds': round(sum(float(call.get('elapsed_seconds') or 0)
                                                  for case in cases for call in case['model_call_telemetry']), 3),
        'status': dict(Counter(case.get('status') for case in cases)),
        'decision': dict(Counter(row['predicted'] for row in public_rows)),
        'confusion_matrix': {gold: dict(matrix[gold]) for gold in matrix},
        'exact_match': correct,
        'exact_match_rate': round(correct / EXPECTED_CASES, 6),
        'decisive_cases': decisive,
        'decisive_coverage': round(decisive / EXPECTED_CASES, 6),
        'decisive_correct': decisive_correct,
        'decisive_precision': round(decisive_correct / decisive, 6) if decisive else 0.0,
        'bola_precision': round(bola_precision, 6),
        'bola_recall': round(bola_recall, 6),
        'bola_f1': round(2 * bola_precision * bola_recall / (bola_precision + bola_recall), 6)
        if bola_precision + bola_recall else 0.0,
        'cases_sha256': run_manifest['cases_sha256'],
        'model': run_manifest['model'],
        'model_digest': run_manifest['model_digest'],
        'analyzer_version': run_manifest['analyzer_version'],
        'cases': public_rows,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    _write_json(output, summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    freeze_parser = commands.add_parser('freeze')
    freeze_parser.add_argument('--private-bulk', type=Path, required=True)
    freeze_parser.add_argument('--output-dir', type=Path, required=True)
    freeze_parser.add_argument('--cohort-lock', type=Path, default=DEFAULT_COHORT)
    freeze_parser.add_argument('--ground-truth', type=Path, default=DEFAULT_GT)
    freeze_parser.add_argument('--ownership', type=Path, default=DEFAULT_OWNERSHIP)
    run_parser = commands.add_parser('run')
    run_parser.add_argument('--input-dir', type=Path, required=True)
    run_parser.add_argument('--output-dir', type=Path, required=True)
    run_parser.add_argument('--endpoint', default=MODEL_ENDPOINT)
    run_parser.add_argument('--model', default=MODEL_NAME)
    run_parser.add_argument('--model-digest', default=MODEL_DIGEST)
    score_parser = commands.add_parser('score')
    score_parser.add_argument('--input-dir', type=Path, required=True)
    score_parser.add_argument('--run-dir', type=Path, required=True)
    score_parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        result = freeze(private_bulk=args.private_bulk, output_dir=args.output_dir,
                        cohort_path=args.cohort_lock, ground_truth_path=args.ground_truth,
                        ownership_path=args.ownership)
    elif args.command == 'run':
        result = run(input_dir=args.input_dir, output_dir=args.output_dir, endpoint=args.endpoint,
                     model=args.model, model_digest=args.model_digest)
    else:
        result = score(input_dir=args.input_dir, run_dir=args.run_dir, output=args.output)
    print(json.dumps({key: value for key, value in result.items() if key != 'cases'},
                     ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
