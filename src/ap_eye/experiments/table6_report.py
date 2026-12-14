"""Create the final AP-EYE Table 6 report from a closed causal comparison run."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
from typing import Any


PROVIDERS = ('azure', 'qwen')
LABELS = ('bola', 'normal', 'hold')
FAILURE_KINDS = ('429', 'timeout', 'truncated', 'format_or_contract', 'call_failed')


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def _csv(path: Path) -> list[dict]:
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def _file_digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def _local_decision(evidence: dict[str, str]) -> str | None:
    identity = evidence.get('identity_state')
    relation = evidence.get('object_relation')
    expected = evidence.get('authorization_expected')
    access = evidence.get('access_result')
    if identity == 'anonymous' and access == 'blocked':
        return 'normal'
    if identity != 'confirmed' or relation not in ('self', 'other'):
        return None
    if expected == 'denied' and access == 'returned':
        return 'bola'
    if (expected, access) in (('allowed', 'returned'), ('denied', 'blocked')):
        return 'normal'
    return None


def _quality(rows: list[dict], provider: str, *, decision_kind: str) -> dict[str, Any]:
    confusion = {gold: Counter() for gold in LABELS}
    failures = Counter()
    for row in rows:
        gold = row['gold']
        outcome = row[f'{provider}_outcome']
        if outcome != 'ok':
            failures[gold] += 1
            continue
        confusion[gold][row[f'{provider}_{decision_kind}_decision']] += 1
    determined = sum(confusion[gold]['normal'] + confusion[gold]['bola'] for gold in LABELS)
    correct_determined = confusion['normal']['normal'] + confusion['bola']['bola']
    total = len(rows)
    return {
        'total': total,
        'confusion': {gold: dict(confusion[gold]) for gold in LABELS},
        'failures': sum(failures.values()),
        'coverage': determined / total if total else None,
        'determined_accuracy': correct_determined / determined if determined else None,
        'three_class_accuracy': sum(confusion[gold][gold] for gold in LABELS) / total if total else None,
    }


def _fmt(value: Any) -> str:
    return '해당 없음' if value is None else f'{float(value):.3f}'


def _failure_kind(row: dict) -> str:
    outcome = row.get('outcome')
    code = str(row.get('error_code') or '').lower()
    if outcome == 'ok':
        return 'none'
    if '429' in code:
        return '429'
    if 'timeout' in code:
        return 'timeout'
    if 'truncat' in code:
        return 'truncated'
    if any(word in code for word in ('json', 'schema', 'format', 'contract', 'response')):
        return 'format_or_contract'
    return 'call_failed'


def build_report(*, inputs_path: Path, run_dir: Path, manifest_path: Path,
                 replace_existing: bool = False) -> dict:
    summary = json.loads((run_dir / 'summary.json').read_text(encoding='utf-8'))
    if summary.get('comparison_status') != 'verified':
        raise ValueError('comparison is not verified')
    inputs = _jsonl(inputs_path)
    input_by_id = {row['case_id']: row for row in inputs}
    if len(input_by_id) != len(inputs):
        raise ValueError('duplicate case ID in causal input')
    quality = _csv(run_dir / 'quality-results.csv')
    timing = _csv(run_dir / 'timing-results.csv')
    quality_by_key = {(row['case_id'], row['provider']): row for row in quality}
    timing_by_key = {(row['case_id'], row['provider']): row for row in timing}
    if len(quality_by_key) != len(quality) or len(timing_by_key) != len(timing):
        raise ValueError('duplicate quality or timing row')
    if (set(quality_by_key) != {(case_id, provider) for case_id in input_by_id for provider in PROVIDERS}
            or set(timing_by_key) != set(quality_by_key)):
        raise ValueError('closed run rows do not match the causal cohort')
    causal_manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if causal_manifest.get('cohort_id') != summary.get('cohort_id'):
        raise ValueError('causal manifest and run cohort differ')
    expected_inputs_sha = (causal_manifest.get('outputs') or {}).get('inputs_jsonl_sha256')
    if expected_inputs_sha != _file_digest(inputs_path):
        raise ValueError('causal input file hash mismatch')

    case_rows = []
    for case_id, source in input_by_id.items():
        local = source['local_authorization_evidence']
        local_decision = _local_decision(local)
        row = {
            'case_id': case_id,
            'gold': quality_by_key[(case_id, 'azure')]['gold'],
            'evidence_complete': all(value != 'unknown' for value in local.values()),
            **local,
            'local_decision': local_decision or 'needs_model',
            'local_derivation_seconds': source['local_derivation_seconds'],
            'shared_input_sha256': source['shared_input_sha256'],
        }
        for provider in PROVIDERS:
            q = quality_by_key[(case_id, provider)]
            t = timing_by_key[(case_id, provider)]
            if q['source_summary_sha256'] != source['shared_input_sha256']:
                raise ValueError(f'input hash mismatch for {case_id}/{provider}')
            provider_decision = q['decision'] if q['outcome'] == 'ok' else 'failure'
            final_decision = local_decision or provider_decision
            row.update({
                f'{provider}_outcome': q['outcome'],
                f'{provider}_forced_decision': provider_decision,
                f'{provider}_final_decision': final_decision,
                f'{provider}_quality_seconds': q['wall_seconds'],
                f'{provider}_warm_median_seconds': t['case_warm_median_seconds'],
                f'{provider}_input_tokens': q['input_tokens'],
                f'{provider}_output_tokens': q['output_tokens'],
                f'{provider}_model_version': q['model_version'],
            })
        case_rows.append(row)

    output_csv = run_dir / 'case-results.csv'
    if output_csv.exists() and not replace_existing:
        raise FileExistsError(output_csv)
    with output_csv.open('w' if replace_existing else 'x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(case_rows[0]))
        writer.writeheader()
        writer.writerows(case_rows)

    completeness = {gold: Counter() for gold in LABELS}
    for row in case_rows:
        completeness[row['gold']]['complete' if row['evidence_complete'] else 'incomplete'] += 1
    system_quality = {provider: _quality(case_rows, provider, decision_kind='final') for provider in PROVIDERS}
    forced_quality = {provider: _quality(case_rows, provider, decision_kind='forced') for provider in PROVIDERS}
    quality_calls = [row for row in _jsonl(run_dir / 'calls.jsonl') if row.get('purpose') == 'quality']
    failure_types = {}
    for provider in PROVIDERS:
        counts = Counter(_failure_kind(row) for row in quality_calls
                         if row.get('provider') == provider and _failure_kind(row) != 'none')
        failure_types[provider] = {kind: counts[kind] for kind in FAILURE_KINDS}
    final = {
        'comparison_status': 'verified',
        'cohort_id': summary['cohort_id'],
        'cases': len(case_rows),
        'local_decided': sum(row['local_decision'] != 'needs_model' for row in case_rows),
        'model_required': sum(row['local_decision'] == 'needs_model' for row in case_rows),
        'completeness_by_gold': {gold: dict(completeness[gold]) for gold in LABELS},
        'system_quality': system_quality,
        'forced_model_quality': forced_quality,
        'failure_types': failure_types,
        'local_derivation_seconds': causal_manifest['local_derivation_seconds'],
        'forced_model_timing': summary['timing'],
        'paired_timing': summary['paired_timing'],
        'hashes': {'inputs': causal_manifest['outputs']['inputs_jsonl_sha256'],
                   'lock': causal_manifest['outputs']['inputs_lock_sha256'],
                   'calls': summary['calls_sha256'], 'scoring': summary['scoring_sha256'],
                   'ownership_revision': causal_manifest['ownership']['revision']},
    }
    summary_path = run_dir / 'final-summary.json'
    table_path = run_dir / 'table-6-final.md'
    if (summary_path.exists() or table_path.exists()) and not replace_existing:
        raise FileExistsError('final report already exists')
    summary_path.write_text(json.dumps(final, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')

    lines = [
        '# 표 6 최종. AP-EYE 로컬 인가 근거와 2차 모델 비교', '',
        '비교 상태: **verified**', '',
        f"동일 코호트 {len(case_rows)}건에서 네 범주를 anchor 시점까지만 복구했다. "
        f"로컬 규칙이 {final['local_decided']}건을 종결했고 {final['model_required']}건은 2차 모델 판단이 필요했다.", '',
        '## A. 네 범주 완전성', '',
        '| 정답 | 완전 | 불완전 |', '|---|---:|---:|',
    ]
    names = {'bola': 'BOLA', 'normal': '정상', 'hold': '보류'}
    for gold in LABELS:
        lines.append(f"| {names[gold]} | {completeness[gold]['complete']} | {completeness[gold]['incomplete']} |")
    lines += ['', '## B. AP-EYE 전체 판정', '',
              '| 2차 모델 | BOLA 탐지 | BOLA→정상 | BOLA→보류 | 정상 BOLA 오탐 | 정상 정답 | 정상→보류 | 보류 유지 | Coverage | 확정 정확도 | 3범주 일치 | 실패 |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for provider in PROVIDERS:
        q = system_quality[provider]
        c = q['confusion']
        lines.append(
            f"| {provider} | {c['bola'].get('bola', 0)} | {c['bola'].get('normal', 0)} | "
            f"{c['bola'].get('hold', 0)} | {c['normal'].get('bola', 0)} | "
            f"{c['normal'].get('normal', 0)} | {c['normal'].get('hold', 0)} | "
            f"{c['hold'].get('hold', 0)} | {_fmt(q['coverage'])} | "
            f"{_fmt(q['determined_accuracy'])} | {_fmt(q['three_class_accuracy'])} | {q['failures']} |")
    lines += ['', '## C. 강제 2차 모델 비교', '',
              '공정한 모델 비교를 위해 로컬에서 종결된 사례를 포함한 30건 모두를 두 모델에 입력했다. '
              '이번 실행에서는 로컬 종결 8건을 두 모델도 모두 BOLA로 판정해 B.와 수치가 같지만, 시스템 성능과 모델 단독 성능은 별도 실험이다.', '',
              '| 모델 | BOLA 탐지 | BOLA→정상 | BOLA→보류 | 정상 BOLA 오탐 | 정상 정답 | 정상→보류 | 보류 유지 | Coverage | 확정 정확도 | 3범주 일치 | 실패 |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for provider in PROVIDERS:
        q = forced_quality[provider]
        c = q['confusion']
        lines.append(
            f"| {provider} | {c['bola'].get('bola', 0)} | {c['bola'].get('normal', 0)} | "
            f"{c['bola'].get('hold', 0)} | {c['normal'].get('bola', 0)} | "
            f"{c['normal'].get('normal', 0)} | {c['normal'].get('hold', 0)} | "
            f"{c['hold'].get('hold', 0)} | {_fmt(q['coverage'])} | "
            f"{_fmt(q['determined_accuracy'])} | {_fmt(q['three_class_accuracy'])} | {q['failures']} |")
    lines += ['', '## D. 실패 유형', '',
              '| 모델 | 429 | timeout | 잘림 | 형식·계약 | 호출 실패 |',
              '|---|---:|---:|---:|---:|---:|']
    for provider in PROVIDERS:
        failures = failure_types[provider]
        lines.append(f"| {provider} | {failures['429']} | {failures['timeout']} | "
                     f"{failures['truncated']} | {failures['format_or_contract']} | "
                     f"{failures['call_failed']} |")
    lines += ['', '## E. 처리 시간', '',
              '| 단계 | P50(초) | P95(초) | 최대(초) | 비고 |',
              '|---|---:|---:|---:|---|',
              f"| 로컬 네 범주 resolver | {_fmt(final['local_derivation_seconds']['p50'])} | "
              f"{_fmt(final['local_derivation_seconds']['p95'])} | "
              f"{_fmt(final['local_derivation_seconds']['max'])} | 30건 전체 |"]
    for provider in PROVIDERS:
        timing_row = summary['timing'][provider]
        note = ('7초 pacing 별도, 단독 처리량 '
                f"{_fmt(timing_row['standalone_paced_calls_per_minute'])} calls/min"
                if provider == 'azure' else
                f"단독 처리량 {_fmt(timing_row['standalone_paced_calls_per_minute'])} calls/min")
        lines.append(f"| {provider} 강제 모델 호출 | {_fmt(timing_row['median_seconds'])} | "
                     f"{_fmt(timing_row['p95_seconds'])} | {_fmt(timing_row['max_seconds'])} | {note} |")
    lines += ['',
              '로컬에서 결론 난 8건은 운영 경로에서 모델을 호출하지 않는다. 모델 시간은 공정한 비교를 위해 30건 모두 강제 호출한 값이며, 전체 운영 지연시간으로 합산하지 않았다.', '',
              '## F. 해석', '',
              f"- 네 범주가 완전한 BOLA {completeness['bola']['complete']}건 중 Azure는 "
              f"{forced_quality['azure']['confusion']['bola'].get('bola', 0)}건, Qwen은 "
              f"{forced_quality['qwen']['confusion']['bola'].get('bola', 0)}건을 탐지했다.",
              f"- BOLA 정답 중 Azure는 {forced_quality['azure']['confusion']['bola'].get('hold', 0)}건을 보류했고 "
              f"Qwen은 {forced_quality['qwen']['confusion']['bola'].get('normal', 0)}건을 정상으로 판정했다.",
              f"- 정상 BOLA 오탐은 Azure {forced_quality['azure']['confusion']['normal'].get('bola', 0)}건, "
              f"Qwen {forced_quality['qwen']['confusion']['normal'].get('bola', 0)}건이었다.",
              f"- 보류 정답 유지 수는 Azure {forced_quality['azure']['confusion']['hold'].get('hold', 0)}건, "
              f"Qwen {forced_quality['qwen']['confusion']['hold'].get('hold', 0)}건이었다.",
              f"- 최종 실행의 기술 실패 합계는 Azure {sum(failure_types['azure'].values())}건, "
              f"Qwen {sum(failure_types['qwen'].values())}건이었다.",
              '- 품질은 사례별 첫 응답 1회만 집계했고, 시간 반복 2회는 독립 표본으로 세지 않았다.', '']
    table_path.write_text('\n'.join(lines), encoding='utf-8')
    return final


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--causal-manifest', type=Path, required=True)
    parser.add_argument('--replace-existing', action='store_true')
    args = parser.parse_args(argv)
    result = build_report(inputs_path=args.inputs.resolve(), run_dir=args.run_dir.resolve(),
                          manifest_path=args.causal_manifest.resolve(),
                          replace_existing=args.replace_existing)
    print(json.dumps({'status': result['comparison_status'], 'cases': result['cases'],
                      'local_decided': result['local_decided'],
                      'model_required': result['model_required']}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
