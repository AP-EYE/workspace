"""Merge only failed SemIf retries, preserving both original attempt ledgers."""
import hashlib
import json
from pathlib import Path

from ap_eye.research.jev_artex import summarize


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def main():
    root = Path(__file__).resolve().parent
    first = rows(root / 'semif-first/results.jsonl')
    retry = rows(root / 'semif-retry/results.jsonl')
    failed = {r['request_id'] for r in first if r.get('status') == 'error'}
    assert failed == {r['request_id'] for r in retry}
    assert all(r.get('status') != 'error' for r in retry)
    merged = {r['request_id']: r for r in first if r.get('status') != 'error'}
    assert not (set(merged) & failed)
    merged.update({r['request_id']: r for r in retry})
    prepared = rows(root / 'prepared/requests.jsonl')
    assert set(merged) == {r['request_id'] for r in prepared}
    ordered = [merged[r['request_id']] for r in prepared]
    out = root / 'semif-final'
    out.mkdir(exist_ok=True)
    (out / 'results.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in ordered), encoding='utf-8')
    summary = summarize(ordered, rows(root / 'prepared/labels.jsonl'))
    summary['estimated_usage_usd'] = None
    summary['local_inference_no_api_charge'] = True
    (out / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    manifest = {'status': 'completed', 'completed': len(ordered), 'first_attempts': len(first),
                'first_errors': len(failed), 'retry_attempts': len(retry), 'final_errors': 0,
                'context_note': '4096 tokens first; failed input-length rows only retried at 8192 tokens; no truncation',
                'source_runs': {run: hashlib.sha256((root / run / 'results.jsonl').read_bytes()).hexdigest()
                                for run in ('semif-first', 'semif-retry')},
                'results_sha256': hashlib.sha256((out / 'results.jsonl').read_bytes()).hexdigest()}
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps(manifest, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
