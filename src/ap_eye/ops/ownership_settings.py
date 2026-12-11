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

import re
import secrets
from datetime import timezone

from psycopg.types.json import Jsonb

from ap_eye.screening.owner_suggest import draft, inferred_logins, rank, suggest_logins
from ap_eye.screening.owner_suggest import fixed_first as _fixed_first  # one order for a save and the draft
from ap_eye.screening.ownership import Ownership

KIND = 'ownership'
SECTIONS = ('owners', 'logins')  # always present in a saved configuration
OPTIONAL_SECTIONS = ('selves',)  # #282 self endpoints: kept when given, never added
LOCK = 41113  # pg_advisory_xact_lock key for ownership saves (rules use 41108)


class OwnershipError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


POINTER = re.compile(r'(?:/(?:[^~/]|~[01])*)+')  # RFC 6901, not the whole document ("")
COOKIE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")  # RFC 6265 cookie-name token
QUERY_KEY = re.compile(r'[^\s=&?#]+')  # a query parameter name, e.g. "username"
KEYS = {'owners': ('owner', 'query', 'items', 'visibility', 'public', 'owner_only'),  # query·owner_only: #282
        'logins': ('user', 'token', 'cookie'),
        'selves': ('user',)}
POINTERS = {'owners': ('owner', 'items', 'visibility'), 'logins': ('user', 'token'), 'selves': ('user',)}


def _pointer(value) -> bool:
    return isinstance(value, str) and POINTER.fullmatch(value) is not None


def _rule_problem(section: str, rule: dict) -> str | None:
    """Why a rule Ownership accepts would still fail or silently find nothing when applied (#292 review)."""
    allowed = KEYS[section]
    unknown = sorted(set(rule) - set(allowed))
    if unknown:
        return f"모르는 항목 {', '.join(unknown)} (넣을 수 있는 것: {', '.join(allowed)})"
    for name in POINTERS[section]:
        if name in rule and not _pointer(rule[name]):
            return f'{name}는 "/"로 시작하는 JSON Pointer 문자열이어야 합니다 (예: "/user/id")'
    if section == 'owners':
        if 'query' in rule and not (isinstance(rule['query'], str) and QUERY_KEY.fullmatch(rule['query'])):
            return 'query는 요청 주소의 쿼리 이름이어야 합니다 (예: "username")'
        if 'query' in rule and 'items' in rule:
            return 'query 규칙에는 items를 넣을 수 없습니다 (쿼리 값 하나가 소유자입니다)'
        public = rule.get('public')
        if public is not None and (not isinstance(public, list)
                                   or not all(isinstance(value, str) and value for value in public)):
            return 'public은 공개 값 문자열의 목록이어야 합니다 (예: ["PUBLIC"])'
        if bool(rule.get('visibility')) != bool(public):
            return 'visibility와 public은 함께 넣어야 합니다'
    elif section == 'logins' and 'cookie' in rule and not (isinstance(rule['cookie'], str) and COOKIE.fullmatch(rule['cookie'])):
        return 'cookie는 세션 쿠키 이름이어야 합니다 (예: "memos_session")'
    return None


def _in_order(config: dict, order: object) -> dict:
    """`config` read back from JSONB (which reorders object keys) in the order recorded at save time."""
    out = {}
    for name, section in config.items():
        keys = (order or {}).get(name) if isinstance(order, dict) else None
        if isinstance(section, dict) and isinstance(keys, list) and sorted(keys) == sorted(section):
            section = {key: section[key] for key in keys}
        out[name] = _fixed_first(section) if isinstance(section, dict) else section
    return out


def validate_config(config) -> dict:
    """The ownership configuration as saved or downloaded: `owners`, `logins` and, when given, `selves`
    (#282), each readable by Ownership, with pointers and value types the first stage can apply (#292
    review: a numeric `items` raised AttributeError on the first response, a pointer without "/" never
    found the owner). `selves` is kept as given so a configuration from AP_EYE_OWNERSHIP survives a save."""
    if not isinstance(config, dict) or set(config) - set(SECTIONS) - set(OPTIONAL_SECTIONS):
        raise OwnershipError(400, '소유자 설정에는 owners, logins, selves만 넣을 수 있습니다')
    normalized = {name: {} if config.get(name) is None else config[name] for name in SECTIONS}
    normalized.update({name: config[name] for name in OPTIONAL_SECTIONS if config.get(name) is not None})
    if not all(isinstance(section, dict) for section in normalized.values()):
        raise OwnershipError(400, 'owners, logins, selves는 객체여야 합니다')
    try:
        Ownership(normalized)
    except (ValueError, TypeError, KeyError) as problem:
        raise OwnershipError(400, f'소유자 설정을 확인해야 합니다: {problem}') from None
    for section in normalized:
        for key, rule in normalized[section].items():
            problem = _rule_problem(section, rule)
            if problem:
                raise OwnershipError(400, f'{section}의 {key}: {problem}')
    return {name: _fixed_first(section) for name, section in normalized.items()}


def with_body(events: list[dict]) -> int:
    """Events whose response body was kept in the log (the suggestion reads nothing else)."""
    return sum(1 for event in events if (event.get('response') or {}).get('logged') == 'full')


def suggestions(events: list[dict], *, config: dict | None, templates=()) -> dict:
    """Ranked candidates per API, the draft the command line would write, and the APIs to review.

    `config` supplies the login rules (the login match is the strongest signal); its owners are
    not used for ranking. With no login and no self-endpoint rule, the login locations the log itself shows
    (suggest_logins, #309) are used instead and returned in `logins`: {"source": "given", "inferred" or
    "none", "suggested": [...]}, so a person sees them and can copy them into the configuration. The draft
    then carries the inferred rules too. With no kept response body the result says so instead of ranking
    nothing.
    `hidden` counts the paths (and reads) left unnamed: no spec template, and too little traffic or a segment
    equal to a user's name in the log (`named_paths`, rank()).
    """
    kept = with_body(events)
    log = {'events': len(events), 'with_body': kept}
    if not kept:
        return {'status': 'no_body', 'log': log, 'apis': [], 'hidden': {'paths': 0, 'reads': 0, 'named_paths': 0},
                'draft': None, 'review': [], 'logins': {'source': 'none', 'suggested': []}}
    suggested = suggest_logins(events, templates)
    source = 'given' if (config or {}).get('logins') or (config or {}).get('selves') else 'none'
    if source == 'none' and (inferred := inferred_logins(events, templates)) is not None:
        config, source = {**(config or {}), **inferred}, 'inferred'
    report = rank(events, ownership=config, templates=templates)
    # The draft is checked against the same log by the first stage's own code (owner_suggest.draft).
    configuration, review = draft(report['apis'], config, events=events, templates=templates)
    return {'status': 'ok', 'log': log, 'apis': report['apis'], 'hidden': report['hidden'], 'draft': configuration,
            'review': review, 'logins': {'source': source, 'suggested': suggested}}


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
            'config': _in_order(row['payload']['config'], row['payload'].get('order'))}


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
                     (key, KIND, username, Jsonb({'config': normalized,
                                                  # JSONB reorders object keys; the rule order decides matches
                                                  'order': {name: list(section) for name, section in normalized.items()},
                                                  'environment': context['environment'],
                                                  'source_name': context.get('source_name') or ''})))
        audit('ownership.save', key)
    return latest(conn, context)
