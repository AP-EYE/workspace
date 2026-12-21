"""Incremental gateway-log ingestion for #117; no dashboard GET has write effects.

A trusted operator sets a real log path and stable source ID. The cursor and sanitized
snapshot commit together; an incomplete final line is never acknowledged.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

from psycopg.types.json import Jsonb

from ap_eye.collector.gateway import read_gateway_log
from ap_eye.analyzers.security_features import summarize_security
from ap_eye.inventory.store import connect
from ap_eye.inventory.traffic import record_traffic
from .operations import (ANY_CONFIG, chart_events, inventory_signature, mask_unregistered_paths, normalize_events,
                         ownership_config, put, rule_snapshot, screening_config)
from .live_analysis import evaluate_import
from .ownership_settings import provenance

MAX_READ = 1_000_000
# #234: raw object numbers of the last 600 seconds per log, for the sequential flag. In memory only, by
# design never stored (feature definition, operations rule): after a restart the first requests are -1.
_SEQUENCES: dict[str, list] = {}
_SCREENING: dict[str, dict] = {}  # #312 per-cursor Jev memory (raw user IDs, recent raw requests), never stored
MAX_EVENTS = 5000
_FROM_ENV = object()  # ingest_once/run_worker callers that pass no ownership read AP_EYE_OWNERSHIP


def _cursor_id(path: Path, environment: str) -> str:
    return 'gateway-cursor-' + hashlib.sha256((environment + '\0' + str(path.resolve())).encode()).hexdigest()


def _file_source_id(path: Path, stat) -> str:
    return 'local:' + hashlib.sha256(
        f'{path.resolve()}:{stat.st_dev}:{stat.st_ino}'.encode('utf-8')).hexdigest()


def _recovery_token(path: Path, stat) -> str:
    return hashlib.sha256(f'{path.resolve()}:{stat.st_dev}:{stat.st_ino}:'
                          f'{stat.st_size}:{stat.st_mtime_ns}'.encode('utf-8')).hexdigest()


def recovery_token(path: Path) -> str:
    with path.open('rb') as stream:
        return _recovery_token(path, os.fstat(stream.fileno()))


def _tail_at_end(stream, offset: int) -> bytes:
    stream.seek(max(0, offset - 256))
    return stream.read(min(offset, 256))


def _invalid_record_gap(conn, key: str, previous: dict, environment: str,
                        source_id: str, identity: str, offset: int, reason: str,
                        failed: int = 1) -> dict:
    state = {**previous, 'environment': environment, 'source_name': source_id,
             'file_id': identity, 'offset': offset, 'state': 'gap',
             'reason': reason, 'failed': previous.get('failed', 0) + failed,
             'received': previous.get('received', 0), 'parsed': previous.get('parsed', 0),
             'checked_at': datetime.now(timezone.utc).isoformat()}
    conn.execute("INSERT INTO ops_records (id,kind,username,payload) VALUES (%s,'ingest_cursor','gateway-worker',%s) "
                 'ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload', (key, Jsonb(state)))
    return {'state': 'gap', 'parsed': 0, 'failed': failed,
            'pending_bytes': 0, 'evaluations_changed': 0}


def recover_gap(conn, path: Path, environment: str, token: str) -> dict:
    """Explicitly discard an uncertain tail at a checked EOF; start a new source generation."""
    key = _cursor_id(path, environment)
    conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (key,))
    row = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' AND id=%s FOR UPDATE",
                       (key,)).fetchone()
    if not row or row['payload'].get('state') != 'gap':
        raise ValueError('No ingestion gap is waiting for recovery')
    with path.open('rb') as stream:
        stat = os.fstat(stream.fileno())
        if not secrets.compare_digest(_recovery_token(path, stat), token):
            raise ValueError('Gateway log changed; inspect and request a fresh recovery token')
        if stat.st_size:
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b'\n':
                raise ValueError('Gateway log must end on a complete line before recovery')
        now = datetime.now(timezone.utc)
        seconds = rule_snapshot(conn)[0]['window_seconds']
        next_window = datetime.fromtimestamp((int(now.timestamp()) // seconds + 1) * seconds, timezone.utc)
        state = {**row['payload'], 'state': 'waiting', 'reason': 'lost requests acknowledged; awaiting new complete window',
                 'file_id': f'{stat.st_dev}:{stat.st_ino}', 'offset': stat.st_size,
                 'tail_digest': hashlib.sha256(b'' if not stat.st_size else _tail_at_end(stream, stat.st_size)).hexdigest(),
                 'generation': secrets.token_hex(12), 'events': [], 'chart_events': [],
                 'discarded_batch_id': row['payload'].get('batch_id'),
                 'security': {'evaluated': 0, 'alert_count': 0, 'unavailable': 0, 'alerts': []},
                 'batch_id': None, 'min_valid_start': next_window.isoformat(),
                 'checked_at': now.isoformat()}
        state['source_id'] = _file_source_id(path, stat) + ':' + state['generation']
        conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(state), key))
    # #246 review: requests were lost in the gap, so numbers from before it must not set flags in the new
    # generation. Dropping them even if this transaction rolls back only makes the first flags -1.
    _SEQUENCES.pop(key, None)
    _SCREENING.pop(key, None)
    return {'state': 'waiting', 'min_valid_start': state['min_valid_start']}


def ingest_once(dsn: str, path: Path, source_id: str, *, test_source: str | None = None,
                ownership=_FROM_ENV, screening=_FROM_ENV, progress=None) -> dict:
    """Read new whole lines once; persist a sanitized bounded snapshot and cursor atomically.

    `ownership` is the response owner configuration loaded at startup (#244 review). Without it this
    one call reads AP_EYE_OWNERSHIP itself; the worker never does that per tick.
    #288: the server passes its `ownership_settings.Active` instead. It is asked inside this read's
    transaction, so a saved version applies from this read on without a restart, and it hands the same
    version to the integrated service's gateway. The requester links kept between reads are dropped when
    the login rules change: they were made by the old rules.
    """
    if ownership is _FROM_ENV:
        ownership = ownership_config()
    active = ownership if hasattr(ownership, 'resolve') else None
    if screening is _FROM_ENV:
        screening = screening_config()
    if not source_id.strip() or len(source_id) > 200 or not path.is_file():
        raise ValueError('A configured real gateway source and readable log are required')
    environment = 'test' if test_source else 'observed'
    from psycopg.conninfo import conninfo_to_dict
    if test_source and not conninfo_to_dict(dsn).get('dbname', '').endswith('_test'):
        raise ValueError('Test input requires an isolated database')
    key = _cursor_id(path, environment)
    with connect(dsn) as conn:
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (key,))
            row = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' AND id=%s FOR UPDATE", (key,)).fetchone()
            previous = row['payload'] if row else {}
            applied = None
            if active is not None:
                active.publish(conn)
                ownership, applied = active.resolve(conn)
            if previous.get('state') == 'gap':
                return {'state': 'gap', 'parsed': 0, 'failed': 0, 'pending_bytes': 0}
            offset = previous.get('offset', 0)
            with path.open('rb') as stream:
                stat = os.fstat(stream.fileno())
                identity = f'{stat.st_dev}:{stat.st_ino}'
                file_source_id = _file_source_id(path, stat)
                if previous.get('generation'):
                    file_source_id += ':' + previous['generation']
                same_file = previous.get('file_id') == identity
                changed_tail = False
                if same_file and previous.get('tail_digest') and stat.st_size >= offset:
                    changed_tail = hashlib.sha256(_tail_at_end(stream, offset)).hexdigest() != previous['tail_digest']
                if previous.get('file_id') and (not same_file or stat.st_size < offset or changed_tail):
                    # Never silently restart at byte zero: unread rotated/truncated data may be lost.
                    state = {**previous, 'state': 'gap', 'reason': 'gateway log rotated or truncated; operator recovery required'}
                    conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(state), key))
                    return {'state': 'gap', 'parsed': 0, 'failed': 0, 'pending_bytes': 0}
                stream.seek(offset)
                raw = stream.read(MAX_READ)
                complete = raw.rfind(b'\n') + 1
                if len(raw) == MAX_READ and not complete:
                    return _invalid_record_gap(conn, key, previous, environment, source_id,
                                               identity, offset, 'gateway line exceeds read bound')
                pending = stat.st_size - offset - complete
                tail_digest = hashlib.sha256(_tail_at_end(stream, offset + complete)).hexdigest()
                if not complete:
                    changed = 0
                    if previous.get('batch_id'):
                        batch = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' AND id=%s",
                                             (previous['batch_id'],)).fetchone()
                        if batch:
                            rules, revision = rule_snapshot(conn)
                            # Recheck window closure and rule changes without advertising
                            # previously saved requests as new work on every idle poll.
                            changed = evaluate_import(conn, previous['batch_id'], batch['payload'],
                                                      'gateway-worker', rules, revision, origin='auto_window',
                                                      ownership=ownership)
                    state = {**previous, 'environment': environment, 'source_name': source_id,
                             'source_id': file_source_id, 'file_id': identity, 'offset': offset,
                             'tail_digest': tail_digest,
                             'state': 'running' if previous.get('batch_id') else 'waiting',
                             'checked_at': datetime.now(timezone.utc).isoformat(),
                             'received': previous.get('received', 0), 'parsed': previous.get('parsed', 0),
                             'failed': previous.get('failed', 0)}
                    state.pop('reason', None)
                    conn.execute("INSERT INTO ops_records (id,kind,username,payload) VALUES (%s,'ingest_cursor','gateway-worker',%s) "
                                 'ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload', (key, Jsonb(state)))
                    return {'state': state['state'], 'parsed': 0, 'failed': 0,
                            'pending_bytes': pending, 'evaluations_changed': changed}
                try:
                    lines = raw[:complete].decode('utf-8').splitlines()
                except UnicodeError:
                    return _invalid_record_gap(conn, key, previous, environment, source_id,
                                               identity, offset, 'gateway log contains invalid encoding')
            events, counts = read_gateway_log(lines)
            if counts['failed']:
                # A malformed complete record makes coverage unknown. Do not
                # acknowledge even the preceding valid lines in this read.
                return _invalid_record_gap(conn, key, previous, environment, source_id,
                                           identity, offset, 'gateway log contains malformed records; operator recovery required',
                                           counts['failed'])
            previous_events = previous.get('events', [])
            previous_chart = previous.get('chart_events', [])
            current_security = summarize_security(events)
            prior_security = previous.get('security', {})
            security = {'evaluated': prior_security.get('evaluated', 0) + current_security['evaluated'],
                        'alert_count': prior_security.get('alert_count', 0) + current_security['alert_count'],
                        'unavailable': prior_security.get('unavailable', 0) + current_security['unavailable'],
                        'alerts': (prior_security.get('alerts', []) + current_security['alerts'])[-MAX_EVENTS:]}
            # An unknown route may contain a credential in any segment. Keep
            # only paths matched to a registered spec; never store raw paths.
            safe_events = mask_unregistered_paths(conn, events)
            # #233: logins seen in earlier reads link later reads; original paths only match owner rules.
            # Not `identity`: that name is the log file's device:inode below.
            owner_logins = dict(previous.get('owner_logins') or {})
            if applied is not None and 'owner_logins_rules' in previous and previous['owner_logins_rules'] != applied['logins']:
                owner_logins = {}  # #288 decision 2: links made by other login rules
            # #246 review: a copy, kept only after the commit below. A rolled-back read is read again and
            # must not meet its own numbers (step 0) in memory.
            sequence = list(_SEQUENCES.get(key, []))
            # ONE stateful derivation yields the rule rows AND the /2 request projections (same ownership
            # identity, same causal sequence state): they can never disagree.
            projected: list[dict] = []
            # #312: copies like `sequence`, kept only after the commit below.
            memory = _SCREENING.get(key, {'users': {}, 'history': {}})
            read_screening = None if screening is None else {
                **screening, 'users': dict(memory['users']),
                'history': {actor: list(items) for actor, items in memory['history'].items()}}
            pending_jev = {}
            normalized, anonymous = normalize_events(conn, safe_events, ownership=ownership,
                                                     identity=owner_logins, rule_paths=[event['path'] for event in events],
                                                     sequence=sequence, projected=projected, screening=read_screening,
                                                     pending_jev=pending_jev,
                                                     # #317 review: gateway lines made with other rules are not used
                                                     evidence_config=applied['evidence'] if applied is not None else ANY_CONFIG)
            for event in normalized:
                if event['record_id'] is not None:
                    event['record_id'] = hashlib.sha256(
                        (file_source_id + '\0' + event['api_id'] + '\0' + event['record_id']).encode()).hexdigest()
            # Per-request ML projection: request identity is source-scoped like record_id; a legacy cursor
            # without it yields a count mismatch later, which makes those windows ML-unavailable (not clear).
            for item in projected:
                item['request_key'] = hashlib.sha256((file_source_id + '\0' + item['request_key']).encode()).hexdigest()[:32]
            combined = previous_events + normalized
            ml_retained = (previous.get('ml_requests', []) + projected)[-MAX_EVENTS:]
            record_traffic(conn, safe_events)
            latest_chart = chart_events(conn, safe_events)
            charts = previous_chart + latest_chart
            retained = combined[-MAX_EVENTS:]
            retained_chart = charts[-MAX_EVENTS:]
            cutoff = previous.get('min_valid_start')
            if len(combined) > MAX_EVENTS:
                seconds = rule_snapshot(conn)[0]['window_seconds']
                discarded = combined[:-MAX_EVENTS]
                end = max(datetime.fromisoformat(event['timestamp'].replace('Z', '+00:00')).timestamp()
                          for event in discarded)
                next_start = datetime.fromtimestamp((int(end) // seconds + 1) * seconds, timezone.utc).isoformat()
                cutoff = max(cutoff or next_start, next_start)
            payload = {**counts, 'anonymous': anonymous, 'analyzable': len(normalized),
                       'security': security,
                       'events_retained': len(retained),
                       'events': retained, 'ml_requests': ml_retained, 'chart_events': retained_chart,
                       'source_name': source_id, 'source_id': file_source_id,
                       'confirmed_real': not bool(test_source),
                       'environment': environment, 'inventory_signature': inventory_signature(conn),
                       'min_valid_start': cutoff,
                       'last_seen': max((event['time'] for event in events), default=previous.get('last_seen'))}
            if applied is not None:
                payload['ownership'] = provenance(applied)
            previous_batch = previous.get('batch_id')
            batch = previous_batch or secrets.token_hex(16)
            rules, revision = rule_snapshot(conn)
            changed = evaluate_import(conn, batch, payload, 'gateway-worker', rules, revision, origin='auto_window',
                                      pending_jev=pending_jev, ownership=ownership, progress=progress)
            if previous_batch:
                updated = conn.execute("UPDATE ops_records SET payload=%s, at=now() WHERE id=%s AND kind='traffic' RETURNING id",
                                       (Jsonb(payload), batch)).fetchone()
                if not updated:
                    raise ValueError('Acknowledged traffic snapshot is missing')
            else:
                put(conn, 'traffic', {'username': 'gateway-worker'}, payload, record_id=batch)
            state = {'environment': environment, 'source_name': source_id,
                     'source_id': file_source_id, 'batch_id': batch,
                     'generation': previous.get('generation'),
                     'file_id': identity, 'offset': offset + complete,
                     'tail_digest': tail_digest,
                     'events': retained, 'ml_requests': ml_retained, 'chart_events': retained_chart, 'security': security,
                     'owner_logins': owner_logins,  # #233 token fingerprint -> user fingerprint, pseudonyms only
                     **({'owner_logins_rules': applied['logins']} if applied is not None else {}),
                     'min_valid_start': cutoff,
                     'last_seen': payload['last_seen'], 'state': 'running',
                     'checked_at': datetime.now(timezone.utc).isoformat(),
                     'received': previous.get('received', 0) + counts['received'],
                     'parsed': previous.get('parsed', 0) + counts['parsed'],
                     'failed': previous.get('failed', 0) + counts['failed']}
            conn.execute("INSERT INTO ops_records (id, kind, username, payload) VALUES (%s,'ingest_cursor','gateway-worker',%s) "
                         'ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload', (key, Jsonb(state)))
        _SEQUENCES[key] = sequence  # committed: the cursor moved past these lines
        if read_screening is not None:
            _SCREENING[key] = {'users': read_screening['users'], 'history': read_screening['history']}
        return {'state': 'running', 'parsed': counts['parsed'], 'failed': counts['failed'],
                'pending_bytes': pending, 'evaluations_changed': changed}


def _record_failure(dsn: str, path: Path, source_id: str, environment: str, reason: str) -> None:
    key = _cursor_id(path, environment)
    with connect(dsn) as conn:
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (key,))
            row = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' AND id=%s FOR UPDATE",
                               (key,)).fetchone()
            state = row['payload'] if row else {'source_name': source_id, 'environment': environment,
                                               'received': 0, 'parsed': 0, 'failed': 0}
            if state.get('state') == 'gap':
                return
            state = {**state, 'state': 'stopped' if reason == 'stopped' else 'error',
                     'reason': reason, 'checked_at': datetime.now(timezone.utc).isoformat()}
            conn.execute("INSERT INTO ops_records (id,kind,username,payload) VALUES (%s,'ingest_cursor','gateway-worker',%s) "
                         'ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload', (key, Jsonb(state)))


def run_worker(dsn: str, path: Path, source_id: str, stopped: threading.Event, *,
               test_source: str | None = None, interval: float = 2.0, ownership=_FROM_ENV,
               screening=_FROM_ENV, progress=None) -> None:
    """Dedicated loop; chart requests never drive this worker or mutate the DB.

    The server passes its `ownership_settings.Active` (#288): the AP_EYE_OWNERSHIP file it loaded at startup,
    or the saved version while the ownership switch is on. The file is never read again per tick (#244
    review), so editing or moving it later does not stop ingestion.
    """
    environment = 'test' if test_source else 'observed'
    if ownership is _FROM_ENV:
        ownership = ownership_config()
    if screening is _FROM_ENV:
        screening = screening_config()
    try:
        while not stopped.is_set():
            try:
                ingest_once(dsn, path, source_id, test_source=test_source, ownership=ownership,
                            screening=screening, progress=progress)
            except (OSError, UnicodeError, ValueError) as error:
                reason = 'source_unavailable' if isinstance(error, OSError) else 'processing_failed'
                try:
                    _record_failure(dsn, path, source_id, environment, reason)
                except Exception:
                    pass  # Database unavailable: retry the same cursor at the next tick.
            except Exception:
                try:
                    _record_failure(dsn, path, source_id, environment, 'processing_failed')
                except Exception:
                    pass
            stopped.wait(interval)
    finally:
        try:
            _record_failure(dsn, path, source_id, environment, 'stopped')
        except Exception:
            pass
