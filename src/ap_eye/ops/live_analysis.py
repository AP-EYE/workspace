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

from .stage2_jobs import enqueue

from ap_eye.analyzers.behavior_rules import evaluate_events, observed_variables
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


def evaluate_import(conn, batch_id: str, batch: dict, username: str, default_rules: dict,
                    rules_revision: str | None,
                    *, origin: str = 'import_window') -> int:
    """Evaluate completed imported windows; a repeated import cannot reset a review state."""
    events = batch['events']
    rules = validate_rules(default_rules)
    seconds = rules['window_seconds']
    active_revision = rules_revision
    now = datetime.now(timezone.utc)
    groups: dict[tuple[str, str], list[dict]] = {}
    for event in events:
        groups.setdefault((event['api_id'], event['actor']), []).append(event)
    saved = 0
    for (api_id, actor), scoped in groups.items():
        starts = sorted({_stamp(datetime.fromtimestamp(int(_utc(event['timestamp']).timestamp()) // seconds * seconds,
                                                  timezone.utc)) for event in scoped})
        complete = [start for start in starts if _utc(start) + timedelta(seconds=seconds) <= now]
        if batch.get('min_valid_start'):
            complete = [start for start in complete if _utc(start) >= _utc(batch['min_valid_start'])]
        complete = complete[-1:]  # one explicit unevaluated status, not a wall of historical false negatives
        for start in complete:
            validate_input(build_event_input(scoped, api_id=api_id, actor=actor, observed_start=start))
            observed, decision, used = evaluate_events(scoped, api_id=api_id, actor=actor,
                start=start, seconds=seconds, config=rules, min_valid_start=batch.get('min_valid_start'))
            result = {**decision,
                      'observed': {'requests': observed['requests'], 'distinct_ids': observed['distinct_ids']}}
            result['observed_variables'] = observed_variables(observed, rules)

            # One review record per source/window. New evidence revises the same record,
            # rather than creating a second open alert beside a reviewed one.
            scope = {'environment': batch['environment'], 'source_id': batch['source_id'],
                     'api_id': api_id, 'actor': actor, 'start': start, 'seconds': seconds}
            key = _digest(scope)
            input_digest = _digest({'events': sorted(used, key=lambda event: json.dumps(event, sort_keys=True)),
                                    'min_valid_start': batch.get('min_valid_start')})
            if result['status'] == 'ok' and result['alert'] is False:
                # A past timestamp is not proof that every request in that window arrived.
                result = {**result, 'status': 'insufficient_data', 'alert': None,
                          'reason': 'import has no verified complete-window watermark'}
            payload = {'origin': origin, 'environment': batch['environment'],
                       'source_name': batch['source_name'], 'source_id': batch['source_id'],
                       'api_id': api_id, 'actor': actor,
                       'start': start, 'duration_seconds': seconds, 'batch_id': batch_id,
                       'rules_digest': _digest(rules), 'rule_info': rule_info(rules),
                       'rules_revision': active_revision,
                       'input_digest': input_digest, 'result': result, 'state': 'open', 'revised': False}
            with conn.transaction():
                created = conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis',%s,%s) "
                                       "ON CONFLICT (id) DO UPDATE SET payload = "
                                       "jsonb_set(jsonb_set(EXCLUDED.payload, '{state}', ops_records.payload->'state'), "
                                       "'{revised}', 'true'::jsonb) "
                                       "WHERE ops_records.payload->>'input_digest' IS DISTINCT FROM EXCLUDED.payload->>'input_digest' "
                                       "OR ops_records.payload->>'rules_digest' IS DISTINCT FROM EXCLUDED.payload->>'rules_digest' "
                                       "OR ops_records.payload->>'rules_revision' IS DISTINCT FROM EXCLUDED.payload->>'rules_revision' "
                                       "OR ops_records.payload->'result' IS DISTINCT FROM EXCLUDED.payload->'result' "
                                       "RETURNING id",
                                       (key, username, Jsonb(payload))).fetchone()
                if created is not None:
                    enqueue(conn, key, payload, username)
            saved += int(created is not None)
    return saved
