"""Owner field suggestions on the dashboard and the saved ownership configuration (#286).

The command-line tool (screening/owner_suggest.py, #235) ranks response fields that could hold the
owner of an object. This module runs the same ranking for the dashboard and keeps the configuration
a person picked from it in ops_records (kind 'ownership'), one version per save, per environment.

Saving does not apply anything: the first stage still reads AP_EYE_OWNERSHIP at startup, and the
integrated service's gateway (gateway/evidence.js) reads its own copy. Applying a saved version
without a restart is #288. A wrong owner field silently swaps "mine" and "someone else's" (#235), so
nothing here is chosen automatically.

The suggestion needs response bodies. The log.js gateway keeps them (`logged: full`); the evidence.js
gateway of the integrated service drops them (`logged: derived`), so its log cannot be used and an
uploaded log.js log is needed. Logs are read in memory only and never stored; the output holds field
pointers, counts and scores, never values.
"""
from __future__ import annotations

import secrets
from datetime import timezone

from psycopg.types.json import Jsonb

from ap_eye.screening.owner_suggest import draft, suggest
from ap_eye.screening.ownership import Ownership

KIND = 'ownership'
SECTIONS = ('owners', 'logins')
LOCK = 41113  # pg_advisory_xact_lock key for ownership saves (rules use 41108)


class OwnershipError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def validate_config(config) -> dict:
    """The ownership configuration as saved: only `owners` and `logins`, each readable by Ownership."""
    if not isinstance(config, dict) or set(config) - set(SECTIONS):
        raise OwnershipError(400, '소유자 설정에는 owners와 logins만 넣을 수 있습니다')
    normalized = {name: {} if config.get(name) is None else config[name] for name in SECTIONS}
    if not all(isinstance(section, dict) for section in normalized.values()):
        raise OwnershipError(400, 'owners와 logins는 객체여야 합니다')
    try:
        Ownership(normalized)
    except (ValueError, TypeError, KeyError) as problem:
        raise OwnershipError(400, f'소유자 설정을 확인해야 합니다: {problem}') from None
    return normalized


def with_body(events: list[dict]) -> int:
    """Events whose response body was kept in the log (the suggestion reads nothing else)."""
    return sum(1 for event in events if (event.get('response') or {}).get('logged') == 'full')


def suggestions(events: list[dict], *, config: dict | None, templates=()) -> dict:
    """Ranked candidates per API, the draft the command line would write, and the APIs to review.

    `config` supplies the login rules (the login match is the strongest signal); its owners are
    not used for ranking. With no kept response body the result says so instead of ranking nothing.
    """
    kept = with_body(events)
    log = {'events': len(events), 'with_body': kept}
    if not kept:
        return {'status': 'no_body', 'log': log, 'apis': [], 'draft': None, 'review': []}
    results = suggest(events, ownership=config, templates=templates)
    configuration, review = draft(results, config)
    return {'status': 'ok', 'log': log, 'apis': results, 'draft': configuration, 'review': review}


def _scope(context: dict) -> tuple[str, tuple]:
    return ("payload->>'environment'=%s AND COALESCE(payload->>'source_name','')=%s",
            (context['environment'], context.get('source_name') or ''))


def latest(conn, context: dict) -> dict | None:
    """The newest saved version for this environment: {id, username, at, config}, or None."""
    where, params = _scope(context)
    row = conn.execute(f"SELECT id, username, payload, at FROM ops_records WHERE kind=%s AND {where} "
                       "ORDER BY at DESC, id DESC LIMIT 1", (KIND, *params)).fetchone()
    if not row:
        return None
    return {'id': row['id'], 'username': row['username'], 'at': row['at'].astimezone(timezone.utc).isoformat(),
            'config': row['payload']['config']}


def save(conn, context: dict, username: str, config, expected_revision: str | None, audit) -> dict:
    """Store a new version if nobody saved since `expected_revision` (the id the person started from)."""
    normalized = validate_config(config)
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK,))
        current = latest(conn, context)
        if expected_revision != (current or {}).get('id'):
            raise OwnershipError(409, '소유자 설정이 그사이 바뀌었습니다. 다시 불러와 확인한 뒤 저장하세요')
        key = secrets.token_hex(16)
        conn.execute('INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,%s,%s,%s)',
                     (key, KIND, username, Jsonb({'config': normalized, 'environment': context['environment'],
                                                  'source_name': context.get('source_name') or ''})))
        audit('ownership.save', key)
    return latest(conn, context)
