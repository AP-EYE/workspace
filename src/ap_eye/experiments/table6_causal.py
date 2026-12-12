"""Freeze the existing Table 6 cohort from its raw ES export with causal evidence.

This builder never opens a scoring file.  It keeps the case IDs and order from
an earlier label-free lock, rebuilds each session through its anchor with the
production ``group_session`` code, and persists only categorical model input
plus hashes and the four local authorization categories.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

from ap_eye.collector.session import group_session
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import (ANALYZER_VERSION, AUTHORIZATION_EVIDENCE_VERSION, _azure_prompt,
                                 input_facts, local_authorization_evidence, prepare_input,
                                 session_budget)
from ap_eye.screening.ownership import Ownership


SCHEMA = 'ap-eye.table6-causal/1'
COHORT_ID = 'table6-es-balanced-corrected-v2-causal'
FIRST = {'status': 'ok', 'decision': 'suspect'}


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def file_digest(path: Path) -> str:
    hasher = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def _get(value: Any, path: str) -> Any:
    for key in path.split('.'):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _scalars(value: Any):
    if isinstance(value, dict):
        for item in value.values():
            yield from _scalars(item)
    elif isinstance(value, list):
        for item in value:
            yield from _scalars(item)
    else:
        yield value


def _term(source: dict, path: str, expected: Any) -> bool:
    value = _get(source, path)
    return value == expected or any(item == expected for item in _scalars(value))


def _ordered(value: Any) -> Any:
    if isinstance(value, str) and ('T' in value or value.endswith('Z')):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            pass
    return value


def _match(source: dict, clause: dict) -> bool:
    if not isinstance(clause, dict) or len(clause) != 1:
        raise ValueError('unsupported ES fixture clause')
    kind, body = next(iter(clause.items()))
    if kind == 'term':
        path, expected = next(iter(body.items()))
        return _term(source, path, expected)
    if kind == 'terms':
        path, expected = next(iter(body.items()))
        return any(_term(source, path, item) for item in expected)
    if kind == 'exists':
        return _get(source, body['field']) is not None
    if kind == 'range':
        path, limits = next(iter(body.items()))
        value = _get(source, path)
        if value is None:
            return False
        value = _ordered(value)
        checks = {'gt': lambda left, right: left > right, 'gte': lambda left, right: left >= right,
                  'lt': lambda left, right: left < right, 'lte': lambda left, right: left <= right}
        return all(checks[name](value, _ordered(bound)) for name, bound in limits.items())
    if kind == 'bool':
        required = [*body.get('filter', []), *body.get('must', [])]
        if not all(_match(source, item) for item in required):
            return False
        if any(_match(source, item) for item in body.get('must_not', [])):
            return False
        should = body.get('should', [])
        minimum = body.get('minimum_should_match', 1 if should else 0)
        return sum(_match(source, item) for item in should) >= minimum
    raise ValueError(f'unsupported ES fixture clause: {kind}')


class RawSearch:
    """Small exact evaluator for the fixed queries emitted by ``group_session``."""

    def __init__(self, sources: list[dict]):
        self.hits = []
        seen = set()
        for index, row in enumerate(sources):
            source = row['filebeat_source']
            identifier = row.get('origin_filebeat_doc_id') or f'raw-{index}'
            if identifier in seen:
                raise ValueError('duplicate raw ES document ID')
            seen.add(identifier)
            self.hits.append({'_id': identifier, '_source': source})

    def __call__(self, body: dict) -> list[dict]:
        query = body.get('query', {'bool': {}})
        selected = [hit for hit in self.hits if _match(hit['_source'], query)]
        for specification in reversed(body.get('sort', [])):
            path, direction = next(iter(specification.items()))
            selected.sort(key=lambda hit: (_get(hit['_source'], path) is None,
                                           _ordered(_get(hit['_source'], path))),
                          reverse=direction == 'desc')
        return selected[:int(body.get('size', 10))]


def read_bulk(path: Path) -> list[dict]:
    rows = []
    pending_action = False
    with path.open(encoding='utf-8-sig') as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not pending_action:
                if not isinstance(value, dict) or set(value) != {'index'}:
                    raise ValueError(f'invalid bulk action at line {number}')
                pending_action = True
            else:
                if not isinstance(value, dict) or not isinstance(value.get('filebeat_source'), dict):
                    raise ValueError(f'invalid bulk source at line {number}')
                rows.append(value)
                pending_action = False
    if pending_action or not rows:
        raise ValueError('incomplete raw ES bulk export')
    return rows


def _write_json(path: Path, value: Any) -> None:
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write('\n')


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open('xb') as stream:
        for row in rows:
            stream.write(canonical(row) + b'\n')


def _percentile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * probability
    low, high = math.floor(position), math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def build(*, raw_path: Path, source_manifest_path: Path, source_lock_path: Path,
          ownership_path: Path, output_dir: Path) -> dict:
    if output_dir.exists():
        raise FileExistsError(f'output already exists: {output_dir}')
    source_manifest_raw = source_manifest_path.read_bytes()
    source_manifest = json.loads(source_manifest_raw)
    raw_sha = file_digest(raw_path)
    if source_manifest.get('raw_sha256') != raw_sha:
        raise ValueError('raw ES export hash mismatch')
    source_lock_raw = source_lock_path.read_bytes()
    source_lock = json.loads(source_lock_raw)
    records = source_lock.get('records')
    if not isinstance(records, list) or not records:
        raise ValueError('source cohort lock has no records')
    case_ids = [record.get('case_id') for record in records]
    if not all(isinstance(case_id, str) and case_id for case_id in case_ids) or len(set(case_ids)) != len(case_ids):
        raise ValueError('source cohort case IDs are invalid')
    expected_manifest_sha = digest(source_manifest_raw)
    for record in records:
        source = record.get('source_manifest')
        if (not isinstance(source, dict) or source.get('raw_sha256') != raw_sha
                or source.get('manifest_sha256') != expected_manifest_sha):
            raise ValueError('source cohort and raw ES export differ')

    rows = read_bulk(raw_path)
    if source_manifest.get('parsed') != len(rows):
        raise ValueError('raw ES export count mismatch')
    anchors = {row.get('campaign_request_id'): row for row in rows if row.get('campaign_request_id') in set(case_ids)}
    if set(anchors) != set(case_ids):
        raise ValueError('one or more cohort anchors are absent from raw ES export')
    ownership = Ownership(json.loads(ownership_path.read_text(encoding='utf-8')))
    search = RawSearch(rows)
    budget = session_budget(FIRST)
    safe_source = {'batch': source_manifest.get('batch'), 'raw_sha256': raw_sha,
                   'manifest_sha256': expected_manifest_sha}
    input_rows, lock_rows, derivation_times = [], [], []
    completeness = Counter()

    for case_id in case_ids:
        anchor_request_id = _get(anchors[case_id]['filebeat_source'], 'http.request.id')
        if not isinstance(anchor_request_id, str) or not anchor_request_id:
            raise ValueError(f'anchor request ID is missing for {case_id}')
        started = perf_counter()
        events = group_session(search, anchor_request_id, through_anchor=True)
        summary = summarize_session(events, max_bytes=budget, ownership=ownership)
        local = local_authorization_evidence(summary)
        elapsed = perf_counter() - started
        if not any(event.get('anchor') and event.get('request_id') == anchor_request_id for event in events):
            raise ValueError(f'causal anchor mismatch for {case_id}')
        prepared = prepare_input(FIRST, session=summary)
        common_json, _ = _azure_prompt(prepared, input_facts(prepared))
        common = json.loads(common_json)
        shared_hash = digest(canonical(common))
        summary_hash = digest(canonical(summary))
        local_hash = digest(canonical(local))
        complete = all(value != 'unknown' for value in local.values())
        completeness['complete' if complete else 'incomplete'] += 1
        for name, value in local.items():
            completeness[f'{name}:{value}'] += 1
        derivation_times.append(elapsed)
        input_row = {
            'case_id': case_id,
            'causal_session_summary_sha256': summary_hash,
            'common_input': common,
            'local_authorization_evidence': local,
            'local_derivation_seconds': elapsed,
            'ownership_revision': ownership.revision,
            'shared_input_sha256': shared_hash,
            'source_manifest': safe_source,
            # Required by the comparison lock contract. It is now the rebuilt
            # causal summary digest, not a historical Stage 2 database digest.
            'stored_input_digest': summary_hash,
        }
        input_rows.append(input_row)
        lock_rows.append({key: input_row[key] for key in (
            'case_id', 'causal_session_summary_sha256', 'ownership_revision',
            'shared_input_sha256', 'source_manifest', 'stored_input_digest')}
                         | {'local_authorization_evidence_sha256': local_hash})

    output_dir.mkdir(parents=True)
    inputs_path = output_dir / 'inputs.jsonl'
    lock_path = output_dir / 'inputs.lock.json'
    manifest_path = output_dir / 'manifest.json'
    _write_jsonl(inputs_path, input_rows)
    _write_json(lock_path, {'cohort_id': COHORT_ID, 'records': lock_rows, 'schema_version': SCHEMA})
    manifest = {
        'cohort_id': COHORT_ID,
        'schema_version': SCHEMA,
        'cases': len(input_rows),
        'case_order_sha256': digest(canonical(case_ids)),
        'source_cohort': {'cohort_id': source_lock.get('cohort_id'),
                          'lock_sha256': digest(source_lock_raw)},
        'source': safe_source,
        'ownership': {'path': ownership_path.name, 'revision': ownership.revision},
        'resolver': {'analyzer_version': ANALYZER_VERSION,
                     'authorization_evidence_version': AUTHORIZATION_EVIDENCE_VERSION},
        'completeness': dict(sorted(completeness.items())),
        'local_derivation_seconds': {
            'p50': median(derivation_times), 'p95': _percentile(derivation_times, .95),
            'max': max(derivation_times), 'total': sum(derivation_times),
        },
        'outputs': {'inputs_jsonl_sha256': file_digest(inputs_path),
                    'inputs_lock_sha256': file_digest(lock_path)},
    }
    _write_json(manifest_path, manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--source-manifest', type=Path, required=True)
    parser.add_argument('--source-lock', type=Path, required=True)
    parser.add_argument('--ownership', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    manifest = build(raw_path=args.raw.resolve(), source_manifest_path=args.source_manifest.resolve(),
                     source_lock_path=args.source_lock.resolve(), ownership_path=args.ownership.resolve(),
                     output_dir=args.output_dir.resolve())
    print(json.dumps({'cohort_id': manifest['cohort_id'], 'cases': manifest['cases'],
                      'complete': manifest['completeness'].get('complete', 0),
                      'incomplete': manifest['completeness'].get('incomplete', 0)},
                     ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
