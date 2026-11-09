"""Import-triggered event rule evaluations for the operations dashboard (#97).

Only sanitized collector events enter this module. Baselines are explicitly chosen by
an operator, and a saved rule snapshot is used for each evaluation. This is not a
background scheduler or a BOLA authorization verdict.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from collections import Counter
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from ap_eye.analyzers.behavior_rules import aggregate_window, calibrate, evaluate, observed_variables
from ap_eye.analyzers.contract import build_event_input, validate_input
from ap_eye.analyzers.rule_config import rule_info, validate_rules


def _utc(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.utcoffset() is None:
        raise ValueError('window start needs a timezone')
    return moment.astimezone(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.isoformat().replace('+00:00', 'Z')


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def retained_input_start(first_time: str, events: list[dict], previous: dict | None) -> str:
    """Exclude the cut window and windows with lost evidence, not every prior window."""
    cutoff = _utc(first_time) + timedelta(microseconds=1)
    if previous:
        # Keep a known loss boundary when an unchanged partial tail is read again.
        if previous.get('min_valid_start'):
            cutoff = max(cutoff, _utc(previous['min_valid_start']))
        retained = Counter(_digest(event) for event in events)
        for event in previous['events']:
            key = _digest(event)
            if retained[key]:
                retained[key] -= 1
            else:
                # Event order can differ from append order, and duplicate requests
                # count separately. Only missing evidence advances this boundary.
                cutoff = max(cutoff, _utc(event['timestamp']) + timedelta(microseconds=1))
    return _stamp(cutoff)


def _baseline(conn, batch: dict, api_id: str, actor: str) -> dict | None:
    row = conn.execute("SELECT payload FROM ops_records WHERE kind='normal_baseline' AND "
                       "payload->>'environment'=%s AND payload->>'source_id'=%s AND "
                       "payload->>'api_id'=%s AND payload->>'actor'=%s ORDER BY at DESC, id DESC LIMIT 1",
                       (batch['environment'], batch['source_id'], api_id, actor)).fetchone()
    return row['payload'] if row else None


def select_baseline(conn, batch: dict, user: dict, api_id: str, actor: str,
                    normal_starts: list[str], config: dict, rules_revision: str | None) -> dict:
    """Pin prior, nonoverlapping normal windows from an imported, identified source."""
    events = batch['events']
    validate_input(build_event_input(events, api_id=api_id, actor=actor,
                                     normal_starts=normal_starts, observed_start=normal_starts[0]))
    rules = validate_rules(config)
    seconds = rules['window_seconds']
    starts = sorted({_utc(start) for start in normal_starts})
    if batch.get('min_valid_start') and any(start < _utc(batch['min_valid_start']) for start in starts):
        raise ValueError('normal window predates complete retained input')
    if not starts or len(starts) != len(normal_starts):
        raise ValueError('normal starts must be distinct')
    if any((right-left).total_seconds() < seconds for left, right in zip(starts, starts[1:])):
        raise ValueError('normal windows overlap')
    scoped = [event for event in events if event['api_id'] == api_id and event['actor'] == actor]
    if not scoped:
        raise ValueError('no matching events')
    windows = [aggregate_window(scoped, api_id, actor, _stamp(start), seconds, config=rules) for start in starts]
    profile = calibrate(windows, api_id=api_id, actor=actor, duration_seconds=seconds, config=rules)
    if profile['status'] != 'ok':
        raise ValueError(profile['reason'])
    latest = max(_utc(event['timestamp']) for event in scoped)
    if starts[-1] + timedelta(seconds=seconds) > latest:
        raise ValueError('normal windows must precede observed traffic')
    payload = {'environment': batch['environment'], 'source_name': batch['source_name'],
               'source_id': batch['source_id'],
               'api_id': api_id, 'actor': actor, 'normal_starts': [_stamp(start) for start in starts],
               'normal_windows': windows, 'rules': rules, 'rules_revision': rules_revision,
               'coverage_confirmed_by': user['username'],
               'duration_seconds': seconds,
               'latest_normal_end': _stamp(starts[-1] + timedelta(seconds=seconds))}
    key = secrets.token_hex(16)
    conn.execute('INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,%s,%s,%s)',
                 (key, 'normal_baseline', user['username'], Jsonb(payload)))
    return {'id': key, 'api_id': api_id, 'actor': actor, 'normal_starts': payload['normal_starts'],
            'duration_seconds': seconds}


def evaluate_import(conn, batch_id: str, batch: dict, username: str, default_rules: dict,
                    rules_revision: str | None,
                    *, origin: str = 'import_window') -> int:
    """Evaluate completed imported windows; a repeated import cannot reset a review state."""
    events = batch['events']
    rules = validate_rules(default_rules)
    active_revision = rules_revision
    now = datetime.now(timezone.utc)
    groups: dict[tuple[str, str], list[dict]] = {}
    for event in events:
        groups.setdefault((event['api_id'], event['actor']), []).append(event)
    saved = 0
    for (api_id, actor), scoped in groups.items():
        baseline = _baseline(conn, batch, api_id, actor)
        stale_baseline = bool(baseline and (baseline.get('rules_revision') != active_revision or
                                           _digest(baseline['rules']) != _digest(rules)))
        config = rules if stale_baseline or not baseline else baseline['rules']
        seconds = config['window_seconds']
        starts = sorted({_stamp(datetime.fromtimestamp(int(_utc(event['timestamp']).timestamp()) // seconds * seconds,
                                                  timezone.utc)) for event in scoped})
        complete = [start for start in starts if _utc(start) + timedelta(seconds=seconds) <= now]
        if batch.get('min_valid_start'):
            complete = [start for start in complete if _utc(start) >= _utc(batch['min_valid_start'])]
        if baseline:
            complete = [start for start in complete if _utc(start) >= _utc(baseline['latest_normal_end'])]
        else:
            complete = complete[-1:]  # one explicit unevaluated status, not a wall of historical false negatives
        for start in complete:
            validate_input(build_event_input(scoped, api_id=api_id, actor=actor,
                                             normal_starts=baseline['normal_starts'] if baseline else [],
                                             observed_start=start))
            observed = aggregate_window(scoped, api_id, actor, start, seconds, config=config,
                                        min_valid_start=batch.get('min_valid_start'))
            if stale_baseline:
                profile = calibrate([], api_id=api_id, actor=actor,
                                    duration_seconds=seconds, config=config)
                result = evaluate(observed, profile)
                if result['status'] == 'insufficient_baseline':
                    result['reason'] = 'active rules changed; baseline recalibration required'
            elif baseline:
                profile = calibrate(baseline['normal_windows'], api_id=api_id, actor=actor,
                                    duration_seconds=seconds, config=config)
                result = {**evaluate(observed, profile),
                          'normal_request_counts': [w['requests'] for w in baseline['normal_windows']],
                          'observed': {'requests': observed['requests'], 'distinct_ids': observed['distinct_ids']}}
            else:
                profile = calibrate([], api_id=api_id, actor=actor,
                                    duration_seconds=seconds, config=config)
                result = evaluate(observed, profile)
            if not baseline or stale_baseline:
                result = {**result, 'normal_request_counts': [],
                          'observed': {'requests': observed['requests'], 'distinct_ids': observed['distinct_ids']}}
            result['observed_variables'] = observed_variables(observed, config)
            used = [event for event in scoped if _utc(start) <= _utc(event['timestamp']) <
                    _utc(start) + timedelta(seconds=seconds)]
            # One review record per source/window. New evidence revises the same record,
            # rather than creating a second open alert beside a reviewed one.
            scope = {'environment': batch['environment'], 'source_id': batch['source_id'],
                     'api_id': api_id, 'actor': actor, 'start': start, 'seconds': seconds}
            key = _digest(scope)
            input_digest = _digest(sorted(used, key=lambda event: json.dumps(event, sort_keys=True)))
            if result['status'] == 'ok' and result['alert'] is False:
                # A past timestamp is not proof that every request in that window arrived.
                result = {**result, 'status': 'insufficient_data', 'alert': None,
                          'reason': 'import has no verified complete-window watermark'}
            payload = {'origin': origin, 'environment': batch['environment'],
                       'source_name': batch['source_name'], 'source_id': batch['source_id'],
                       'api_id': api_id, 'actor': actor,
                       'start': start, 'duration_seconds': seconds, 'batch_id': batch_id,
                       'rules_digest': _digest(config), 'rule_info': rule_info(config),
                       'rules_revision': active_revision,
                       'baseline_digest': _digest({name: baseline[name] for name in
                                                   ('normal_windows', 'rules', 'rules_revision')}
                                                  if baseline else None),
                       'input_digest': input_digest, 'result': result, 'state': 'open', 'revised': False}
            created = conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis',%s,%s) "
                                   "ON CONFLICT (id) DO UPDATE SET payload = "
                                   "jsonb_set(jsonb_set(EXCLUDED.payload, '{state}', ops_records.payload->'state'), "
                                   "'{revised}', 'true'::jsonb) "
                                   "WHERE ops_records.payload->>'input_digest' IS DISTINCT FROM EXCLUDED.payload->>'input_digest' "
                                   "OR ops_records.payload->>'rules_digest' IS DISTINCT FROM EXCLUDED.payload->>'rules_digest' "
                                   "OR ops_records.payload->>'rules_revision' IS DISTINCT FROM EXCLUDED.payload->>'rules_revision' "
                                   "OR ops_records.payload->>'baseline_digest' IS DISTINCT FROM EXCLUDED.payload->>'baseline_digest' "
                                   "OR ops_records.payload->'result' IS DISTINCT FROM EXCLUDED.payload->'result' "
                                   "RETURNING id",
                                   (key, username, Jsonb(payload))).fetchone()
            saved += int(created is not None)
    return saved
