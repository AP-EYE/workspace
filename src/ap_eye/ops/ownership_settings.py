"""Owner field suggestions on the dashboard and the saved ownership configuration (#286).

The command-line tool (screening/owner_suggest.py, #235) ranks response fields that could hold the
owner of an object. This module runs the same ranking for the dashboard and keeps the configuration
a person picked from it in ops_records (kind 'ownership'), one version per save, per environment.

Saving alone does not apply anything (#288). An administrator turns on the ownership switch (off by
default); while it is on, the first stage uses the newest saved version, without a restart, from the
next ingested request on. Otherwise it keeps using AP_EYE_OWNERSHIP, read at startup, or no owner rule.
`Active` decides which one, and `publish` hands the saved version to the integrated service's gateway
(gateway/evidence.js) through a shared file. A wrong owner field silently swaps "mine" and "someone
else's" (#235), so nothing here is chosen automatically, and `check` warns after it is applied.

The suggestion needs response bodies. The log.js gateway keeps them (`logged: full`); the evidence.js
gateway of the integrated service drops them (`logged: derived`), so its log cannot be used and an
uploaded log.js log is needed. Logs are read in memory only and never stored; the output holds field
pointers, counts and scores, never values.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
from datetime import timezone
from pathlib import Path

from psycopg.types.json import Jsonb

from ap_eye.screening.owner_suggest import draft, inferred_logins, rank, suggest_logins
from ap_eye.screening.owner_suggest import fixed_first as _fixed_first  # one order for a save and the draft
from ap_eye.screening.ownership import Ownership

KIND = 'ownership'
SWITCH = 'ownership_switch'  # #288: one record per change, the newest decides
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
KEYS = {'owners': ('owner', 'query', 'items', 'visibility', 'public', 'owner_only', 'read_access'),
        'logins': ('user', 'token', 'cookie'),
        'selves': ('user', 'query_absent')}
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
        if 'owner_only' in rule and 'read_access' in rule:
            return 'owner_only와 read_access는 함께 넣을 수 없습니다'
        if rule.get('read_access') not in (None, 'owner_only', 'authenticated'):
            return 'read_access는 owner_only 또는 authenticated여야 합니다'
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
    elif section == 'selves' and not isinstance(rule.get('query_absent', False), bool):
        return 'query_absent는 true 또는 false여야 합니다'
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
    if source == 'none' and (inferred := inferred_logins(events, templates, found=suggested)) is not None:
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
    """The newest saved version for this environment: {id, number, username, at, config}, or None.

    `number` counts the saves in this environment (1 = the first): the dashboard names a version "3번째 저장본"
    instead of its random id (#288).
    """
    where, params = _scope(context)
    row = conn.execute(f"SELECT id, username, payload, at, count(*) OVER () AS number FROM ops_records "
                       f"WHERE kind=%s AND {where} ORDER BY at DESC, id DESC LIMIT 1", (KIND, *params)).fetchone()
    if not row:
        return None
    return {'id': row['id'], 'number': row['number'], 'username': row['username'],
            'at': row['at'].astimezone(timezone.utc).isoformat(),
            'config': _in_order(row['payload']['config'], row['payload'].get('order'))}


# #317 review: the gateway (evidence.js, OWNERSHIP_FILE_LIMIT) ignores a shared file longer than this and makes no
# owner evidence, while the dashboard would show the version as applied. So a larger configuration is never saved.
# Counted in UTF-8 bytes, which are never fewer than the UTF-16 units the gateway's `text.length` counts.
SHARE_LIMIT = 65536


def share_text(config: dict, revision: str | None = None) -> str:
    """The configuration as the gateway's shared file holds it (#288), with its `revision` (#317 review).

    The gateway copies the revision's first characters (config_mark) into every evidence line it derives with this
    file, so the collector can tell which rules made a line it reads later (`evidence_config` in normalize_events).
    """
    if revision is None:
        revision = Ownership(config).revision
    return json.dumps({'revision': revision, **config}, ensure_ascii=False, separators=(',', ':'))


def share_size(config: dict) -> int:
    return len(share_text(config).encode('utf-8'))


def check_size(config: dict) -> dict:
    """`config` if the gateway can read it from the shared file, else OwnershipError (#317 review)."""
    size = share_size(config)
    if size > SHARE_LIMIT:
        raise OwnershipError(400, f'소유자 설정이 너무 큽니다 ({size:,}바이트). 게이트웨이는 {SHARE_LIMIT:,}바이트까지 '
                                  '읽을 수 있으니 규칙을 줄여 주세요')
    return config


def save(conn, context: dict, username: str, config, expected_revision: str | None, audit) -> dict:
    """Store a new version if nobody saved since `expected_revision` (the id the person started from)."""
    normalized = check_size(validate_config(config))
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


# ---- #288: applying a saved version without a restart ----

def switch(conn, context: dict) -> dict:
    """The ownership switch for this environment: {enabled, username, at}. Off until an administrator turns it on."""
    where, params = _scope(context)
    row = conn.execute(f"SELECT username, payload, at FROM ops_records WHERE kind=%s AND {where} "
                       "ORDER BY at DESC, id DESC LIMIT 1", (SWITCH, *params)).fetchone()
    if not row:
        return {'enabled': False, 'username': None, 'at': None}
    return {'enabled': row['payload'].get('enabled') is True, 'username': row['username'],
            'at': row['at'].astimezone(timezone.utc).isoformat()}


def set_switch(conn, context: dict, username: str, enabled: bool, audit) -> dict:
    """Turn the ownership switch on or off; every change is a new record and an audit entry."""
    if not isinstance(enabled, bool):
        raise OwnershipError(400, 'enabled는 true 또는 false여야 합니다')
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK,))  # one order with saves
        key = secrets.token_hex(16)
        conn.execute('INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,%s,%s,%s)',
                     (key, SWITCH, username, Jsonb({'enabled': enabled, 'environment': context['environment'],
                                                    'source_name': context.get('source_name') or ''})))
        audit('ownership.enable' if enabled else 'ownership.disable', key)
    return switch(conn, context)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


NONE = {'source': 'none', 'version': None, 'revision': None, 'logins': None, 'evidence': ()}


def provenance(info: dict) -> dict:
    """What an import or evaluation records about the configuration it used: source, saved version, revision."""
    return {key: info[key] for key in ('source', 'version', 'revision') if info.get(key) is not None}


def evidence_marks(info: dict) -> tuple[str | None, ...]:
    """Gateway marks accepted for the same policy, live or frozen in a queued job."""
    source = info.get('source')
    if source not in ('saved', 'env'):
        return ()
    mark = config_mark(info['revision'])
    return (mark, None) if source == 'env' else (mark,)


class Active:
    """Which ownership configuration the first stage uses now (#288, decision 3).

    Switch on and a saved version: the newest saved version. Otherwise the AP_EYE_OWNERSHIP file read at
    startup (an operator turned it on on purpose, so it keeps working as before), or nothing. Asked again for
    every import, ingest read and evaluation, so a change applies to the next ingested request without a
    restart. Stored events are not recomputed (decision 2).

    `info` says where the configuration came from: `source` (saved, env, none), the saved `version`, the
    `revision` of the parsed rules (stored events carry its `config_mark`) and `logins` (a digest of the login
    and self rules: the auto-ingest worker drops the requester links it carries between reads when this changes).
    `evidence` holds the marks the integrated service's gateway puts on lines it derived with the same rules (#317
    review): the rules' `config_mark` (the shared file's revision), and for AP_EYE_OWNERSHIP also None, the
    gateway's own copy of that file, which carries no mark. normalize_events uses only evidence lines with these.
    """

    def __init__(self, context: dict, env_config: dict | None, share: str | os.PathLike | None = None):
        self.context = context
        self.env_config = env_config
        self.env = Ownership(env_config) if env_config is not None else None
        self.share = Path(share) if share else None
        self._saved: tuple = (None, None)  # (version, Ownership): parsed once per saved version
        self._published: object = object()  # text last written to the share (None = removed)
        # The gateway's state after the last publish: no share configured, written, or a write error.
        self.gateway = {'shared': self.share is not None, 'error': None}

    def _pick(self, conn) -> tuple:
        state = switch(conn, self.context)
        saved = latest(conn, self.context) if state['enabled'] else None
        if saved is not None:
            cached = self._saved
            if cached[0] != saved['id']:
                cached = (saved['id'], Ownership(saved['config']))
                self._saved = cached
            config, ownership = saved['config'], cached[1]
            info = {'source': 'saved', 'version': saved['id']}
        elif self.env is not None:
            config, ownership = self.env_config, self.env
            info = {'source': 'env', 'version': None}
        else:
            return None, dict(NONE), None
        info['revision'] = ownership.revision
        info['evidence'] = evidence_marks(info)
        info['logins'] = _digest({name: config.get(name) or {} for name in ('logins', 'selves')})
        return ownership, info, config

    def resolve(self, conn) -> tuple:
        """(Ownership or None, info) in use now."""
        ownership, info, _ = self._pick(conn)
        return ownership, info

    def resolve_provenance(self, conn, expected: dict | None) -> tuple:
        """Resolve the exact reviewed rules recorded on an analysis, not today's active rules.

        Saved versions are immutable rows.  The environment configuration is fixed
        for this server process.  A mismatch fails closed instead of silently
        summarizing an old analysis with a newer policy.
        """
        if not isinstance(expected, dict):
            raise ValueError('analysis has no ownership provenance')
        source = expected.get('source')
        if source == 'none':
            if set(expected) != {'source'}:
                raise ValueError('invalid empty ownership provenance')
            return None, dict(NONE)
        revision = expected.get('revision')
        if not isinstance(revision, str) or not re.fullmatch(r'[0-9a-f]{64}', revision):
            raise ValueError('invalid ownership revision')
        if source == 'env':
            if self.env is None or self.env.revision != revision or expected.get('version') is not None:
                raise ValueError('ownership environment revision is unavailable')
            info = {'source': 'env', 'version': None, 'revision': revision}
            return self.env, info
        if source != 'saved' or not isinstance(expected.get('version'), str):
            raise ValueError('invalid ownership provenance')
        row = conn.execute('SELECT payload FROM ops_records WHERE kind=%s AND id=%s',
                           (KIND, expected['version'])).fetchone()
        if not row:
            raise ValueError('saved ownership revision is unavailable')
        payload = row['payload']
        if (payload.get('environment') != self.context['environment']
                or (payload.get('source_name') or '') != (self.context.get('source_name') or '')):
            raise ValueError('saved ownership revision belongs to another environment')
        config = _in_order(payload['config'], payload.get('order'))
        ownership = Ownership(config)
        if ownership.revision != revision:
            raise ValueError('saved ownership revision mismatch')
        info = {'source': 'saved', 'version': expected['version'], 'revision': revision}
        return ownership, info

    def publish(self, conn) -> dict:
        """Hand the configuration in use to the integrated service's gateway (decision 1); returns `gateway`.

        The gateway (evidence.js) reads AP_EYE_OWNERSHIP_FILE for every request and falls back to its own
        AP_EYE_OWNERSHIP when the file is missing. So the file holds the saved version while it is in use and
        is removed otherwise; the fallback is the same repo file the server reads. Written to a temporary file
        and renamed, so the gateway never reads half a file. Called after a switch change or a save, at
        startup and on every auto-ingest read, so a failed write is retried.

        A version over SHARE_LIMIT (saved before the limit existed) is not written: the gateway would ignore it
        silently. The file is left as it is and the dashboard shows the error (#317 review).
        """
        if self.share is None:
            return self.gateway
        _, info, config = self._pick(conn)
        text = share_text(config, info['revision']) if info['source'] == 'saved' else None
        if text is not None and len(text.encode('utf-8')) > SHARE_LIMIT:
            self._published = object()
            self.gateway = {'shared': True, 'error': f'소유자 설정이 게이트웨이가 읽을 수 있는 크기({SHARE_LIMIT:,}바이트)를 '
                                                     '넘어 게이트웨이에 넘기지 못했습니다'}
            return self.gateway
        if text == self._published and (text is None) != self.share.exists():
            return self.gateway
        try:
            if text is None:
                self.share.unlink(missing_ok=True)
            else:
                handle, temporary = tempfile.mkstemp(dir=self.share.parent, prefix='.ownership-', suffix='.json')
                try:
                    with os.fdopen(handle, 'w', encoding='utf-8') as out:
                        out.write(text)
                    os.chmod(temporary, 0o644)  # the gateway's nginx worker is another user
                    os.replace(temporary, self.share)
                except BaseException:
                    Path(temporary).unlink(missing_ok=True)
                    raise
        except OSError:
            self._published = object()
            self.gateway = {'shared': True, 'error': '게이트웨이 공유 파일을 쓰지 못했습니다'}
            return self.gateway
        self._published = text
        self.gateway = {'shared': True, 'error': None}
        return self.gateway


def config_mark(revision: str) -> str:
    """The `owner_config` a stored event carries: the first characters of the ownership revision (#288)."""
    return revision[:12]


# Post-apply check (decision 4). A wrong field shows only in real traffic after it is applied.
MIN_READS = 10        # reads before any warning
MIN_REQUESTERS = 2    # different requesters before the "someone else's" and "same owner" warnings
OTHER_LIMIT = 0.95    # share of "someone else's" among linked reads: probably an object ID (false alarms)
MISSING_LIMIT = 0.5   # share of "no owner value" among readable 2xx responses: probably the wrong place


def check(events: list[dict], revision: str | None) -> list[dict]:
    """Per API with an owner rule: how the stored reads made with the rules in use came out, and warnings.

    `events` are stored events (normalize_events rows); only those whose `owner_config` is this `revision`
    count, so reads stored before the change (or uploaded later with other rules) never mix in. Counts only,
    never owner values. 2xx reads are split into someone else's, mine and unknown (requester not linked,
    public, no body, no owner value).
    """
    if not revision:
        return []
    mark = config_mark(revision)
    groups: dict[str, list[dict]] = {}
    for event in events:
        if event.get('owner_config') != mark or event.get('owner_status') in (None, 'not_configured'):
            continue
        groups.setdefault(event['api_id'], []).append(event)
    out = []
    for api_id, rows in sorted(groups.items()):
        success = [row for row in rows if row['owner_status'] != 'no_success']
        known = [row for row in success if row.get('owner_is_other') in (0, 1)]
        found = [row for row in success if row['owner_status'] == 'ok']
        readable = [row for row in success if row['owner_status'] in ('ok', 'no_owner', 'public')]
        missing = sum(1 for row in readable if row['owner_status'] == 'no_owner')
        other = sum(row['owner_is_other'] for row in known)
        linked = {row['actor'] for row in known}
        warnings = []
        if len(known) >= MIN_READS and len(linked) >= MIN_REQUESTERS and other / len(known) >= OTHER_LIMIT:
            warnings.append('mostly_other')
        if (len(found) >= MIN_READS and len({row['actor'] for row in found}) >= MIN_REQUESTERS
                and len({owner for row in found for owner in row.get('owners') or ()}) == 1):
            warnings.append('same_owner')
        if len(readable) >= MIN_READS and missing / len(readable) >= MISSING_LIMIT:
            warnings.append('no_owner')
        out.append({'api_id': api_id, 'reads': len(rows), 'success': len(success), 'other': other,
                    'mine': len(known) - other, 'unknown': len(success) - len(known), 'no_owner': missing,
                    'requesters': len(linked), 'enough': len(success) >= MIN_READS, 'warnings': warnings})
    return out
