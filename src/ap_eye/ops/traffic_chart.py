"""Bounded log snapshots for dashboard charts. Reads never import data or scan targets."""
from collections import Counter
from datetime import datetime, timezone
from math import ceil
from pathlib import Path

from ap_eye.collector.gateway import read_gateway_log


def read_local(path: Path) -> tuple[list[dict], dict]:
    with path.open('rb') as source:
        source.seek(0, 2)
        size = source.tell()
        source.seek(max(0, size - 2_000_000))
        raw = source.read(2_000_000)
    lines = raw.splitlines()
    if size > 2_000_000:
        lines = lines[1:]
    events, counts = read_gateway_log(b'\n'.join(lines[-5000:]).decode('utf-8').splitlines())
    return events, {**counts, 'truncated': size > 2_000_000 or len(lines) > 5000}


def summarize(events: list[dict], minutes: int) -> dict:
    """Missing buckets are null, not measured zero; range ends at the latest log event."""
    if not events:
        return {'available': False, 'reason': '아직 표시할 요청 로그가 없습니다'}
    timed = [(datetime.fromisoformat(event['timestamp'].replace('Z', '+00:00')).timestamp(), event) for event in events]
    end = max(stamp for stamp, _ in timed)
    begin = end - minutes * 60 if minutes else min(stamp for stamp, _ in timed)
    selected = [(stamp, event) for stamp, event in timed if begin <= stamp <= end]
    interval = max(60, ceil(max(1, end - begin) / 60 / 60) * 60)
    first = int(begin // interval) * interval
    final = int(end // interval) * interval
    buckets = {}
    statuses, apis = Counter(), Counter()
    for stamp, event in selected:
        key = int(stamp // interval) * interval
        bucket = buckets.setdefault(key, {'requests': 0, 'client_errors': 0, 'server_errors': 0})
        bucket['requests'] += 1
        bucket['client_errors'] += 400 <= event['status'] < 500
        bucket['server_errors'] += event['status'] >= 500
        statuses[f"{event['status'] // 100}xx"] += 1
        apis[event['api_id']] += 1
    iso = lambda stamp: datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    timeline = [{'start': iso(stamp), **buckets.get(stamp, {'requests': None, 'client_errors': None, 'server_errors': None})}
                for stamp in range(first, final + 1, interval)]
    return {'available': True, 'total': len(selected), 'latest_at': iso(end), 'start': iso(begin),
            'end': iso(end), 'interval_seconds': interval, 'statuses': dict(statuses), 'timeline': timeline,
            'apis': [{'api_id': key, 'requests': count} for key, count in apis.most_common(10)],
            'api_count': len(apis)}
