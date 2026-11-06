"""Reproducible isolated-DB ingestion cost probe; never prints connection details.

Run from src/: python -m ap_eye.tests.benchmark_auto_ingest --repeats 30
This is a local fixture benchmark, not an operating throughput guarantee.
"""
from __future__ import annotations

from psycopg.conninfo import conninfo_to_dict
import argparse
import json
import platform
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ap_eye.inventory.store import connect, upsert_api
from ap_eye.ops import auth
from ap_eye.ops.auto_ingest import ingest_once
from ap_eye.tests.test_inventory_store import ADMIN_DSN


def validate_test_dsn(dsn: str) -> str:
    params = conninfo_to_dict(dsn)
    name = params.get('dbname', '')
    if not name.endswith('_test') or params.get('host') not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Benchmark requires a loopback database ending in _test')
    return name


def summarize_ms(values: list[float]) -> dict:
    if not values:
        raise ValueError('No samples')
    data = sorted(values)
    def percentile(p: float) -> float:
        pos = (len(data)-1)*p
        low = int(pos)
        return data[low] + (data[min(low+1, len(data)-1)]-data[low])*(pos-low)
    return {'count': len(data), 'p50_ms': round(percentile(.5), 3),
            'p95_ms': round(percentile(.95), 3), 'max_ms': round(data[-1], 3)}


def _line(timestamp: str, number: int) -> bytes:
    # Synthetic input only; never serialize real authentication material to reports.
    return (json.dumps({'time': timestamp, 'method': 'GET',
                        'path': f'/api/records/{number}', 'status': 200,
                        'request': {'headers': {'authorization': 'synthetic-benchmark-actor'}}}) + '\n').encode()


def _rows(conn) -> dict:
    rows = conn.execute("SELECT kind, pg_column_size(payload) AS bytes, xmin::text AS version, "
                        "payload->>'events_retained' AS retained FROM ops_records "
                        "WHERE kind IN ('traffic','ingest_cursor')").fetchall()
    return {row['kind']: row for row in rows}


def _probe_case(dsn: str, path: Path, size: int, mode: str, repeats: int) -> dict:
    with connect(dsn) as conn:
        conn.execute('TRUNCATE apis, api_changes, users, sessions, audit_log, ops_records')
        upsert_api(conn, 'GET', '/api/records/{id}', 'openapi')
    stamp = (datetime.now(timezone.utc)-timedelta(minutes=20)).replace(second=0, microsecond=0).isoformat()
    path.write_bytes(b''.join(_line(stamp, i) for i in range(size)))
    ingest_once(dsn, path, 'synthetic-benchmark', test_source='synthetic-benchmark')
    # Separate initial backfill from steady-state measurements.
    ingest_once(dsn, path, 'synthetic-benchmark', test_source='synthetic-benchmark')
    with connect(dsn) as conn:
        before = _rows(conn)
        before_size = conn.execute("SELECT pg_total_relation_size('ops_records') AS bytes").fetchone()['bytes']
        before_lsn = conn.execute('SELECT pg_current_wal_lsn() AS lsn').fetchone()['lsn']
    times, cursor_writes, traffic_writes, changed, pending = [], 0, 0, 0, 0
    for i in range(repeats):
        if mode == 'append_one':
            with path.open('ab') as output:
                output.write(_line(stamp, size+i))
        start = perf_counter()
        observed = ingest_once(dsn, path, 'synthetic-benchmark', test_source='synthetic-benchmark')
        times.append((perf_counter()-start)*1000)
        with connect(dsn) as conn:
            after = _rows(conn)
        cursor_writes += int(after['ingest_cursor']['version'] != before['ingest_cursor']['version'])
        traffic_writes += int(after.get('traffic', {}).get('version') != before.get('traffic', {}).get('version'))
        before = after
        changed += observed.get('evaluations_changed', 0)
        pending = observed['pending_bytes']
    with connect(dsn) as conn:
        final_size = conn.execute("SELECT pg_total_relation_size('ops_records') AS bytes").fetchone()['bytes']
        wal_bytes = conn.execute('SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s) AS bytes',
                                 (before_lsn,)).fetchone()['bytes']
    return {'seed_events': size, 'mode': mode, 'timing': summarize_ms(times),
            'cursor_updates': cursor_writes, 'traffic_updates': traffic_writes,
            'cursor_payload_bytes': before['ingest_cursor']['bytes'],
            'traffic_payload_bytes': before.get('traffic', {}).get('bytes', 0),
            'retained_events': int(before.get('traffic', {}).get('retained') or 0),
            'pending_bytes': pending, 'evaluations_changed': changed,
            'ops_records_size_delta_bytes': final_size-before_size,
            'cluster_wal_upper_bound_bytes': int(wal_bytes)}


def run_benchmark(*, repeats: int = 30, sizes: tuple[int, ...] = (0, 1000, 5000)) -> dict:
    if repeats < 1 or not sizes or any(size < 0 or size > 5000 for size in sizes):
        raise ValueError('Invalid sample count or retained-event size')
    admin = {**conninfo_to_dict(ADMIN_DSN), 'dbname': 'postgres'}
    if admin.get('host') not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Benchmark requires loopback PostgreSQL')
    dbname = 'apeye_bench_' + secrets.token_hex(6) + '_test'
    dsn = make_conninfo(**{**admin, 'dbname': dbname})
    validate_test_dsn(dsn)
    with psycopg.connect(make_conninfo(**admin), autocommit=True, connect_timeout=5) as conn:
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(dbname)))
    try:
        with connect(dsn) as conn:
            auth.ensure_schema(conn)
        results = []
        with tempfile.TemporaryDirectory() as directory:
            for size in sizes:
                for mode in ('idle', 'append_one'):
                    results.append(_probe_case(dsn, Path(directory)/f'access-{size}-{mode}.log',
                                               size, mode, repeats))
        return {'temporary_database': dbname, 'git_head': _git_head(),
                'postgres_version': _postgres_version(dsn), 'python_version': platform.python_version(),
                'repeats': repeats, 'cases': results,
                'limits': 'single local host, synthetic fixture; WAL is cluster-wide upper bound, not per-query attribution'}
    finally:
        with psycopg.connect(make_conninfo(**admin), autocommit=True, connect_timeout=5) as conn:
            conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(dbname)))


def _postgres_version(dsn: str) -> str:
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        return str(conn.execute('SHOW server_version').fetchone()[0])


def _git_head() -> str:
    import subprocess
    return subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeats', type=int, default=30)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output exists; choose a new path')
    results = run_benchmark(repeats=args.repeats)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('Synthetic isolated benchmark complete; temporary database removed. Output:', args.output)


if __name__ == '__main__':
    main()
