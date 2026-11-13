"""Render the benchmark table from measured JSON, never from guessed values.

From src/: python -m ap_eye.tests.render_auto_ingest_benchmark \
  --results .runtime/benchmark-auto-ingest-20261106.json \
  --report ../docs/research/2026-11-06-auto-ingest-benchmark.md
"""
import argparse
import json
from pathlib import Path

START = '<!-- BENCHMARK_TABLE_START -->'
END = '<!-- BENCHMARK_TABLE_END -->'


def render_table(data: dict) -> str:
    repeats = data['repeats']
    cases = data['cases']
    if len(cases) != 6 or {(row['seed_events'], row['mode']) for row in cases} != {
            (size, mode) for size in (0, 1000, 5000) for mode in ('idle', 'append_one')}:
        raise ValueError('Missing or duplicate measurement cases')
    if any(row['timing']['count'] != repeats for row in cases):
        raise ValueError('Uneven sample counts')
    lines = [f'| 시작 보존 건수 | 입력 | p50 / p95 / 최대 (ms) | cursor / traffic 갱신({repeats}회) | 마지막 cursor / traffic payload (바이트) | ops_records 크기 증가 (바이트) |',
             '|---:|---|---:|---:|---:|---:|']
    for row in sorted(cases, key=lambda r: (r['seed_events'], r['mode'] != 'idle')):
        timing = row['timing']
        latency = ' / '.join(f'{timing[key]:.3f}' for key in ('p50_ms', 'p95_ms', 'max_ms'))
        lines.append(f"| {row['seed_events']:,} | {'idle' if row['mode'] == 'idle' else '매번 1건'} | {latency} | "
                     f"{row['cursor_updates']} / {row['traffic_updates']} | "
                     f"{row['cursor_payload_bytes']:,} / {row['traffic_payload_bytes']:,} | "
                     f"{row['ops_records_size_delta_bytes']:,} |")
    return '\n'.join(lines)


def insert_table(report: str, table: str) -> str:
    if report.count(START) != 1 or report.count(END) != 1 or report.index(START) >= report.index(END):
        raise ValueError('Expected one ordered benchmark table marker pair')
    left, rest = report.split(START, 1)
    _, right = rest.split(END, 1)
    return left + START + '\n' + table + '\n' + END + right


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.results.read_text(encoding='utf-8'))
    before = args.report.read_text(encoding='utf-8')
    after = insert_table(before, render_table(data))
    args.report.write_text(after, encoding='utf-8')
    print('Measured table updated:', args.report)


if __name__ == '__main__':
    main()
