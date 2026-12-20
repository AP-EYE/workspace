"""Owner field suggestions from gateway logs (#235).

#233 needs, per API, the JSON Pointer of the response owner (Memos `/creatorId`, VulnShop `/user/id`).
Field names differ per app, so this module ranks every scalar response field by patterns an owner
field shows and prints the top candidates for a person to confirm. Nothing is applied automatically:
a wrong field (e.g. a shared `workspaceId`) would silently swap "mine" and "someone else's".

Signals per candidate, each 0..1:

- S1 consistency: one requester mostly sees the same value (most reads are of their own objects).
- S2 distinctness: different requesters see different values, times S1 (a value that changes on
  every item also differs between requesters, but says nothing about owners).
- S3 login match: the value equals the requester's user ID from a login response (#233 stage 2;
  needs the login rules and, on real logs, #222) or, as in the first stage (ownership.mark_owners), from a
  self endpoint (#282 `selves`, e.g. crAPI's dashboard: its login response names no user, #309). -1 when no
  read could be linked.
- S4 ID shape: numbers, UUIDs or long hex get 1, anything else 0.5.
- S5 user ID (`user_id`, #309, shown only, not in the score): the share of values that are the user ID of
  anyone a login (or self endpoint) of the log named, the requester or not. -1 with fewer than MIN_ACTORS
  such users. It needs the same login rules as S3.

score = 0.5*S3 + 0.2*S1 + 0.2*S2 + 0.1*S4 with S3, else 0.4*S1 + 0.4*S2 + 0.2*S4.

An API where no field behaves like the requester's ID (every S3 under ECHO_PEER) while one field holds user IDs
(S5 at least MIN_COVERAGE, on at least MIN_TOTAL linked reads) is read mostly for others' objects: a board or
public profiles, where that is normal, or a log full of reads of others' objects (attacks). Its "others_owned"
names that field, which is marked "user_id_of_others", and the draft sends the API to review as
"reads_others": an owner rule there would make every normal read "someone else's" unless the public
exception (visibility/public) is set. S5 stays out of the score because it adds no data S3 lacks (both need
logins) and no log of ours shows it helping (#289 victims never log in); #308 may revisit it.

A field that echoes the requester (#309: VulnBank `/debug_info/looked_up_by_merchant/id`, the merchant who
looked the payment up) matches the requester on every read, so S3 ranks it above the real owner, which misses
on the reads of others' objects. Both behave like the requester's ID (S3 at least ECHO_PEER on linked reads),
so they are told apart on the reads where two such fields disagree: there the echo keeps the value its
requester usually sees (at least MIN_COVERAGE of those reads) and clearly more often than the other field
(ECHO_MARGIN). "Usually" is the requester's most frequent value, so reads no login linked count too (in #289
every attack read came from an unlinked token with one or two reads, and no victim ever logged in: the echo
kept its value on 102 of 102 disagreeing reads, `/merchant_id` on 54). When both keep their usual values (one
victim read again and again) nothing is decided. Such a
candidate is marked "echoes_requester", ranked after the others and never drafted. A log of own reads only has
no disagreeing read and cannot tell the two apart (docs section 12).

The same disagreement also fits an owner and a list of others' IDs (#326 review: /ownerId keeps the requester
on own documents while /edits[]/editorId names other editors in three responses), and the log cannot tell
which one it is. Disagreeing reads are counted by response, not by list item, but the choice stays a guess: the
field an echo was told apart from is marked "against_echo" and goes to review instead of into the draft.

Values are turned into keyed fingerprints (a fresh key per call) as soon as they are read; the output
has field pointers, counts and scores only, never values, user IDs or tokens. No null anywhere.
Decisions and limits: docs/research/2026-11-25-owner-field-suggestion/README.md.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import secrets
import sys
from dataclasses import dataclass, field
from urllib.parse import unquote

from ap_eye.inventory.traffic import ID_SEGMENT, normalize_path
from ap_eye.screening.features import MISSING, stamp
from ap_eye.screening.ownership import (Ownership, _scalar, login_identity, pointer_value, response_owners,
                                        self_identity)

MIN_ACTORS = 2  # requesters with at least MIN_PER_ACTOR successful reads
MIN_PER_ACTOR = 3
MIN_TOTAL = 10  # successful reads on the API
MIN_COVERAGE = 0.8  # share of items (or responses) that carry the field
MIN_FOREIGN = 3  # disagreeing responses before a field can be called an echo of the requester (#309)
ECHO_PEER = 0.5  # S3 of a field that behaves like the requester's ID
MIN_LOGINS = 2  # login responses whose credential later requests used, before a login location is suggested
LATER_READS = 50  # later reads of one credential searched for the user ID its login response named
ECHO_MARGIN = 0.3  # how much more often an echo keeps its usual value than the field it disagrees with
                   # (set on the #289 "tune" half: 1.0 against 0.53; check on the "report" half, #308)
TOP = 3
CONFIDENT = 0.8  # a lower first score is reported as "low_confidence"
CLOSE = 0.05  # candidates this close in score are marked "close_to_next"
MAX_DEPTH = 4  # nesting levels searched inside one object
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# A login response number read as a Unix time, not a user ID (#377): seconds from 2001-09-09 (1e9, the first
# ten-digit second) to a day after the login's log time, or the same in milliseconds. The lower end is not near
# the log time because an account's creation time can be years before the login. Small serial IDs sit below it,
# IDs of 14 digits and more (snowflakes have 18 or 19) above the millisecond range.
UNIX_FROM = 1_000_000_000
CLOCK_SLACK = 86_400  # seconds after the log time still read as a time (clock skew, time zones)
# A path segment normalize_path keeps but that holds a person's identifier (#292 review): an email, also
# %40-encoded, or a phone-like run of digits. It becomes {id} so the API name never carries the value.
PERSONAL_SEGMENT = re.compile(r"[^/]*(?:@|%40)[^/]*|\+?\d[\d.\-]{6,}\d")


PARAM = re.compile(r"\{[^/{}]+\}")


def _safe_route(path: str, templates, method: str) -> str:
    """A spec or normalized route with personal path segments replaced by {id}."""
    template = normalize_path(path, templates, method)
    return "/".join("{id}" if PERSONAL_SEGMENT.fullmatch(part) else part for part in template.split("/"))


def _api_template(path: str, templates) -> str:
    """The API path of a GET read: the spec template, else a safe normalized path.

    One path alone cannot tell a username segment (/users/alice) from a fixed one (/users/me);
    _value_segments() and _group() find the ones the responses show to be a value.
    """
    return _safe_route(path, templates, "GET")


def _scalar_texts(node: object, depth: int = 0, found: set | None = None) -> set:
    """Text of every ID-like scalar in a JSON body (through objects and lists, MAX_DEPTH levels)."""
    found = set() if found is None else found
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        if depth < MAX_DEPTH:
            for item in node[:1000]:
                _scalar_texts(item, depth + 1, found)
        return found
    text = _scalar(node)
    if text is not None:
        found.add(text)
    return found


def _value_segments(template: str, path: str, body: object) -> str:
    """`template` with each literal segment that is also a value in this response replaced by {id}.

    #292 review (DVAPI /api/user/<name>): normalize_path keeps a username segment, so the name reached
    the API name. When the response carries that same text (`"username": "Alice"`), the segment is the
    object's key, not a fixed route part; /api/memo, whose response has no value "memo", stays.
    """
    parts, raw = template.split("/"), path.split("/")
    if len(parts) != len(raw):
        return template
    values = None
    for i, (part, segment) in enumerate(zip(parts, raw)):
        if i and part and part == segment and not PARAM.fullmatch(part):
            values = _scalar_texts(body) if values is None else values
            if segment in values:
                parts[i] = "{id}"
    return "/".join(parts)


def _shape(body: dict) -> frozenset:
    """Where a response keeps its scalar fields: pointers, and `items[]field` inside lists of objects."""
    found = {pointer for pointer, _ in _leaves(body)}
    for items, objects in _lists(body):
        for item in objects[:50]:
            found.update(f"{items}[]{pointer}" for pointer, _ in _leaves(item))
    return frozenset(found)


def _alike(left: frozenset, right: frozenset) -> bool:
    """Same response structure: the shared fields are at least MIN_COVERAGE of the larger side."""
    return bool(left and right) and len(left & right) >= MIN_COVERAGE * max(len(left), len(right))


def _mainly(entry: dict) -> str | None:
    """The requester who made more than half of a path's reads, if any.

    A per-user path (/api/users/alice) is read mostly by its user; a route word (/api/memo) by everyone.
    """
    actors = entry["actors"]
    top = max(actors, key=actors.get) if actors else None
    return top if top is not None and actors[top] * 2 > entry["reads"] else None


def _place(parts: list, i: int) -> tuple:
    return len(parts), i, tuple(parts[:i] + parts[i + 1:])


def _group(seen: dict, valued: dict) -> tuple[dict, dict]:
    """Which observed paths are one API, without a spec: ({template: grouped or None},
    {grouped: (paths left out, their reads)}).

    `seen` is {template: {"shape", "reads", "actors"}} for reads no spec template matched, `valued` the places
    _value_segments() proved by a response. A literal segment is a value ({id}) where
    - a response proved that place (DVAPI /api/user/<name> answering "username": "<name>"), or
    - two or more different literals sit in the same place with the same response structure, each read
      mostly by a different requester (#292 review: /api/users/<name> answering only a numeric id kept
      the name in the API name). Route words such as /api/memo next to /api/note are read by everyone,
      and /api/users/{id} next to /api/admins/{id} with one serializer would otherwise become /api/{id}/{id}.
    The same place alone is not enough to be one API (#292 review: /api/users/me answering
    /account/ownerId was folded into /api/users/{id} and lost its owner field, or got /user/id). So a
    group keeps the paths whose response structure is like its anchor's (the proven or clustered path
    with the most reads) and leaves the others out of the suggestion, by count only: a left-out path can
    be a name, and naming it would show the value the grouping hides. A probe answered with an error
    body (/api/user/invalid_user_123) is left out the same way. /api/users/me next to numeric
    /api/users/{id}, where no literal was ever shown to be a value, stays an API of its own.
    """
    places, evidence = set(), set(valued)
    for template, grouped in valued.items():
        after = grouped.split("/")
        places.update(_place(after, i) for i, (old, new) in enumerate(zip(template.split("/"), after)) if old != new)
    literals: dict = {}
    for template in seen:
        parts = valued.get(template, template).split("/")
        for i, part in enumerate(parts):
            if i and part and not PARAM.fullmatch(part):
                literals.setdefault(_place(parts, i), {})[template] = part
    for place, members in literals.items():
        if place in places or len(set(members.values())) < 2:
            continue
        order = sorted(members, key=lambda t: (-seen[t]["reads"], t))
        clusters = ([m for m in order if _alike(seen[m]["shape"], seen[t]["shape"])] for t in order)
        cluster = max(clusters, key=lambda c: len({_mainly(seen[m]) for m in c} - {None}))
        if len({members[m] for m in cluster}) >= 2 and len({_mainly(seen[m]) for m in cluster} - {None}) >= 2:
            places.add(place)
            evidence.update(cluster)
    mapping: dict = {}
    for template in seen:
        parts = valued.get(template, template).split("/")
        named = [("{id}" if i and part and not PARAM.fullmatch(part) and _place(parts, i) in places else part)
                 for i, part in enumerate(parts)]
        mapping[template] = "/".join(named)
        if PARAM.search(template):
            evidence.add(template)  # an id normalize_path or a personal-segment rule already put there
    groups: dict = {}
    for template, grouped in mapping.items():
        groups.setdefault(grouped, []).append(template)
    hidden: dict = {}
    for grouped, members in groups.items():
        if len(members) < 2:
            continue
        anchor = max(members, key=lambda t: (t in evidence, seen[t]["reads"], t))
        for template in members:
            if template != anchor and not _alike(seen[template]["shape"], seen[anchor]["shape"]):
                mapping[template] = None
                paths, reads = hidden.get(grouped, (0, 0))
                hidden[grouped] = (paths + 1, reads + seen[template]["reads"])
    return mapping, hidden


# Response fields that say who a user is (#292 4th review follow-up), by exact name ignoring case, "_" and "-"
# (`filename`, `ownerType` do not count). USER_KEYS name a user on their own; NAME_KEYS only inside an object
# that also has a USER_KEYS text, so a tag or a health check ({"name": "api"}) is not taken for a user.
USER_KEYS = frozenset({"username", "login", "loginid", "loginname", "nickname", "nick", "handle", "screenname",
                       "email", "mail", "user", "owner", "ownername", "author", "authorname", "creator", "creatorname",
                       "accountname"})
NAME_KEYS = frozenset({"name", "displayname", "fullname", "realname"})
KEY_MARKS = re.compile(r"[_\-]")


def _same_text(text: str) -> str:
    return text.strip().casefold()


def _identity_values(events: list[dict], fingerprint) -> set:
    """Fingerprints of users' names and e-mails in any kept response of the log (logins too), case-folded.

    A path segment equal to one of them is a user's name, read by enough requesters or not: alice's
    login or profile answers "username": "alice" even when /api/users/alice answers a numeric id only.
    """
    found: set = set()

    def walk(node: object, depth: int) -> None:
        if isinstance(node, list) and depth <= MAX_DEPTH:
            for item in node[:1000]:
                walk(item, depth + 1)
        if not isinstance(node, dict) or depth > MAX_DEPTH:
            return
        texts = {KEY_MARKS.sub("", str(name)).lower(): value for name, value in node.items()
                 if isinstance(value, str) and 0 < len(value) <= 128}
        if any(key in USER_KEYS for key in texts):
            found.update(fingerprint(_same_text(value)) for key, value in texts.items() if key in USER_KEYS | NAME_KEYS)
        for value in node.values():
            if isinstance(value, (dict, list)):
                walk(value, depth + 1)

    for event in events:
        response = event.get("response") or {}
        if response.get("logged") == "full":
            walk(response.get("content"), 0)
    return found


def _literals(api_id: str) -> list[str]:
    """The fixed segments of an API path (not {params})."""
    return [part for part in api_id.partition(" ")[2].split("/") if part and not PARAM.fullmatch(part)]


def _named(api_id: str, names: set, fingerprint) -> bool:
    """Whether a fixed segment past the first one (/api is a prefix, not a name) is a user's name."""
    parts = api_id.partition(" ")[2].split("/")[2:]
    return any(fingerprint(_same_text(unquote(part))) in names for part in parts if part and not PARAM.fullmatch(part))


def _unnamed(path: str, names: set, fingerprint) -> str:
    """The path with each fixed segment past the first one that is a user's name (_named) replaced by {id}."""
    parts = path.split("/")
    return "/".join(part if i < 2 or not part or PARAM.fullmatch(part)
                    or fingerprint(_same_text(unquote(part))) not in names else "{id}"
                    for i, part in enumerate(parts))


def _token(name: str) -> str:
    return name.replace("~", "~0").replace("/", "~1")


def _leaves(node: dict, prefix: str = "", depth: int = 0):
    """(pointer, value) for scalar fields of a JSON object, through nested objects (not lists)."""
    for name, value in node.items():
        pointer = f"{prefix}/{_token(str(name))}"
        if isinstance(value, dict):
            if depth + 1 < MAX_DEPTH:
                yield from _leaves(value, pointer, depth + 1)
        elif not isinstance(value, list):
            yield pointer, value


def _lists(node: dict, prefix: str = "", depth: int = 0, *, empty: bool = False):
    """(pointer, list of objects) for lists of objects inside a JSON object (e.g. Memos `/data`).

    With `empty`, the pointers alone, of empty lists too (a reply with no memos still has `/data`).
    """
    for name, value in node.items():
        pointer = f"{prefix}/{_token(str(name))}"
        if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            yield pointer if empty else (pointer, value)
        elif empty and value == []:
            yield pointer
        elif isinstance(value, dict) and depth + 1 < MAX_DEPTH:
            yield from _lists(value, pointer, depth + 1, empty=empty)


def _usable(value: object) -> str | None:
    """Text of a value that could be an ID; gateway-masked secrets and long free text are not."""
    text = _scalar(value)
    if text is None or text.startswith("hmac:") or text == "***" or len(text) > 128 or any(c.isspace() for c in text):
        return None
    return text


def _id_shaped(text: str) -> bool:
    return bool(ID_SEGMENT.fullmatch(text) or UUID.fullmatch(text))


def _unix_time(text: str, moment: float) -> bool:
    """True when the digits read as a Unix time in seconds or milliseconds up to `moment` (a log time) (#377)."""
    if not (text.isascii() and text.isdigit()) or text.startswith("0"):  # "²" is a digit int() refuses
        return False
    number, latest = int(text), moment + CLOCK_SLACK
    return UNIX_FROM <= number <= latest or UNIX_FROM * 1000 <= number <= latest * 1000


@dataclass
class _Candidate:
    items: str  # "" for a single-object response
    owner: str
    per_actor: dict = field(default_factory=dict)  # actor -> {fingerprint: count}
    present: int = 0
    id_shaped: bool = True
    linked: int = 0
    matched: int = 0
    path_checked: int = 0
    path_equal: int = 0
    per_path: dict = field(default_factory=dict)  # observed path -> objects that carry the field


@dataclass
class _Api:
    reads: dict = field(default_factory=dict)  # actor -> successful reads with a JSON object body
    slots: dict = field(default_factory=dict)  # items pointer -> number of objects seen there
    candidates: dict = field(default_factory=dict)  # (items, owner) -> _Candidate
    path_slots: dict = field(default_factory=dict)  # (items, observed path) -> objects seen there
    paths: dict = field(default_factory=dict)  # observed path -> list pointers its responses had (empty too)
    inferred: bool = False  # a literal path segment became {id} by _group, not by a spec or normalize_path
    item_values: list = field(default_factory=list)  # (items, requester, {pointer: value}, response) per object (#309)
    spec: bool = False  # the API name is a spec template


def _kept_body(event: dict) -> object:
    """The JSON body of a successful response the gateway kept (`logged: full`), else None."""
    response = event.get("response") or {}
    body = response.get("content") if response.get("logged") == "full" else None
    return body if 200 <= event["status"] <= 299 and isinstance(body, (dict, list)) else None


def _readable(event: dict) -> dict | None:
    """The body suggest() learns from: a successful GET of a known requester answered with a JSON object."""
    body = _kept_body(event)
    return body if event["method"] == "GET" and event.get("actor") and isinstance(body, dict) else None


def _path_id(template: str, path: str) -> str | None:
    """The single `{...}` path segment's value, when the template has exactly one."""
    segments, actual = template.split("/"), path.split("/")
    spots = [i for i, part in enumerate(segments) if part.startswith("{") and part.endswith("}")]
    return actual[spots[0]] if len(spots) == 1 and len(segments) == len(actual) else None


def suggest(events: list[dict], *, ownership: Ownership | dict | None = None, templates=()) -> list[dict]:
    """The APIs of rank(): one entry per API that may be shown, sorted by API."""
    return rank(events, ownership=ownership, templates=templates)["apis"]


def rank(events: list[dict], *, ownership: Ownership | dict | None = None, templates=()) -> dict:
    """Rank owner field candidates per GET API from read_gateway_log() events.

    `ownership` supplies the login and self-endpoint rules for S3 (its `owners` are ignored). Returns {"apis": [...], "hidden":
    {"paths", "reads"}}. Each API entry is {"api_id", "status", "actors", "reads", "hidden_paths", "inferred",
    "candidates": [...]} where status is "ok", "low_confidence" (first score under CONFIDENT),
    "insufficient_traffic" or "no_candidates", hidden_paths counts paths of another response structure left
    out of the API (_group), and inferred says a literal path segment was taken for a value ({id}) without a
    spec. Each candidate counts in `missing_paths` the observed paths of the API that lack the field, and lists
    in `same_value` the rules of the fields with the same value on every object (_same_value, #309).

    Without a spec, a literal path segment may be a name (/api/users/alice) and nothing in one path tells it
    from a route word (/api/memo): the same log fits both (#292 4th review). So an API not named by a spec
    template is shown only when it has the traffic a suggestion needs (MIN_ACTORS requesters with
    MIN_PER_ACTOR reads, MIN_TOTAL reads): those are the only APIs a person could pick a candidate for. The
    others are counted in "hidden", by paths and reads, never named. One more sign hides an API whatever its
    traffic: a fixed segment equal to a user's identity anywhere in the log (_identity_values, e.g.
    "username": "alice" in a login response while /api/users/alice answers a numeric id only). What still
    shows: a name that MIN_ACTORS requesters each read MIN_PER_ACTOR times and that no response of the log
    carries as an identity; a spec template names it {id}.
    """
    if not isinstance(ownership, Ownership):
        ownership = Ownership(ownership)
    key = secrets.token_bytes(32)

    def fingerprint(text: str) -> str:
        return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()

    # A literal segment seen as a value in any of its own responses is {id} for every read of that path.
    patterns = [pattern for pattern, _, _ in templates]
    valued: dict = {}
    seen: dict = {}  # template -> response structure and reads, for paths no spec template matched
    for event in events:
        body = _readable(event)
        if body is None or any(pattern.fullmatch(event["path"]) for pattern in patterns):
            continue
        template = _api_template(event["path"], templates)
        entry = seen.setdefault(template, {"shape": frozenset(), "reads": 0, "actors": {}})
        entry["shape"] |= _shape(body)
        entry["reads"] += 1
        entry["actors"][event["actor"]] = entry["actors"].get(event["actor"], 0) + 1  # in memory only
        proven = _value_segments(valued.get(template, template), event["path"], body)
        if proven != template:
            valued[template] = proven  # places found by earlier reads of the same path are kept
    grouped, hidden = _group(seen, valued)

    identity: dict = {}  # requester fingerprint -> user fingerprint, from logins seen so far
    apis: dict = {}
    for index in sorted(range(len(events)), key=lambda i: (stamp(events[i]["time"]), i)):
        event = events[index]
        login = (login_identity(event, ownership.login_rule(event["method"], event["path"]))
                 or self_identity(event, ownership.self_rule(event["method"], event["path"])))
        if login is not None:
            identity[fingerprint(login[0])] = fingerprint(login[1])
        body = _readable(event)
        if body is None:
            continue
        actor = event.get("actor")
        observed = _api_template(event["path"], templates)  # the path before _group, for per-path checks
        template = grouped.get(observed, observed)
        if template is None:
            continue  # left out of its group: another response structure (see _group)
        api = apis.setdefault(f"GET {template}", _Api())
        api.spec |= any(pattern.fullmatch(event["path"]) for pattern in patterns)
        api.inferred |= template != observed
        actor = fingerprint(actor)
        api.reads[actor] = api.reads.get(actor, 0) + 1
        response = sum(api.reads.values())  # numbers this API's responses, for _same_value
        own = identity.get(actor)
        path_id = _path_id(template, event["path"])
        groups = [("", [body])] + list(_lists(body))
        api.paths.setdefault(observed, set()).update(_lists(body, empty=True))
        for items, objects in groups:
            api.slots[items] = api.slots.get(items, 0) + len(objects)
            api.path_slots[(items, observed)] = api.path_slots.get((items, observed), 0) + len(objects)
            for item in objects:
                fields = [(owner, text) for owner, raw in _leaves(item) if (text := _usable(raw)) is not None]
                values = {owner: fingerprint(text) for owner, text in fields}
                api.item_values.append((items, actor, values, response))  # fingerprints only, in memory (#309)
                for owner, text in fields:
                    candidate = api.candidates.setdefault((items, owner), _Candidate(items, owner))
                    value = values[owner]
                    counts = candidate.per_actor.setdefault(actor, {})
                    counts[value] = counts.get(value, 0) + 1
                    candidate.present += 1
                    candidate.per_path[observed] = candidate.per_path.get(observed, 0) + 1
                    candidate.id_shaped &= _id_shaped(text)
                    if own is not None:
                        candidate.linked += 1
                        candidate.matched += value == own
                    if not items and path_id is not None:
                        candidate.path_checked += 1
                        candidate.path_equal += text == path_id
    names = _identity_values(events, fingerprint)
    # "named_paths": hidden for a user's name, which more traffic will not change (only a spec does)
    shown, masked = [], {"paths": 0, "reads": 0, "named_paths": 0}
    for api_id in sorted(apis):
        left_out, left_reads = hidden.get(api_id.partition(" ")[2], (0, 0))
        result = _rank(api_id, apis[api_id], left_out, known=set(identity.values()))
        named = not apis[api_id].spec and _named(api_id, names, fingerprint)
        if apis[api_id].spec or (result["status"] != "insufficient_traffic" and not named):
            shown.append(result)
            continue
        masked["paths"] += len(apis[api_id].paths) + left_out
        masked["reads"] += result["reads"] + left_reads
        masked["named_paths"] += (len(apis[api_id].paths) + left_out) if named else 0
    return {"apis": shown, "hidden": masked}


def _same_value(api: _Api) -> dict:
    """Each shown field -> the rules of other fields with the same value on every object of the API (#309).

    Memos answers both /creatorId and /creator/id: the scores tie, so neither could be drafted, though either
    names the owner. Fields of one list present on the same objects with equal values there are one candidate,
    shown at the shallowest pointer (fewest parts, then shortest, then by name); the others are its
    "same_value" list. So is a list item field equal, on every item, to a field at the top of the same response
    (#289 VulnBank: /payments[]/merchant_id and /merchant_id): it goes under the top-level field, which also
    reads an owner when the list is empty. Fields left out of this map are such others. A log cannot tell
    such fields apart, whatever they mean: with own reads only, a field echoing the requester equals the owner
    field too (docs section 12).
    """
    signatures: dict = {}
    for index, (items, _actor, values, _response) in enumerate(api.item_values):
        for owner, value in values.items():
            signatures.setdefault((items, owner), []).append((index, value))
    groups: dict = {}
    for (items, owner), signature in signatures.items():
        groups.setdefault((items, tuple(signature)), []).append(owner)
    shown: dict = {}
    for (items, _signature), owners in groups.items():
        owners.sort(key=lambda owner: (owner.count("/"), len(owner), owner))
        shown[(items, owners[0])] = [{"owner": owner, **({"items": items} if items else {})} for owner in owners[1:]]
    top = {response: values for items, _actor, values, response in api.item_values if not items}
    tops = sorted((owner for items, owner in shown
                   if not items and api.candidates[(items, owner)].present >= MIN_COVERAGE * api.slots[items]),
                  key=lambda owner: (owner.count("/"), len(owner), owner))
    for items, owner in [key for key in shown if key[0]]:
        entries = [(values, response) for group, _actor, values, response in api.item_values if group == items]
        if not entries or any(owner not in values for values, _response in entries):
            continue
        match = next((name for name in tops if all(top.get(response, {}).get(name) == values[owner]
                                                   for values, response in entries)), None)
        if match is not None:
            shown[("", match)] += [{"owner": owner, "items": items}] + shown.pop((items, owner))
    return shown


def _rank(api_id: str, api: _Api, hidden: int = 0, known: set = frozenset()) -> dict:
    """One API of rank(); `known` holds the fingerprints of every user ID the log's logins named (S5)."""
    total = sum(api.reads.values())
    qualified = sum(1 for count in api.reads.values() if count >= MIN_PER_ACTOR)
    # hidden_paths: paths in the same place left out for another response structure; the rule still covers them
    result = {"api_id": api_id, "status": "ok", "actors": len(api.reads), "reads": total, "hidden_paths": hidden,
              "inferred": api.inferred, "candidates": [], "others_owned": [], "echoes": []}
    if qualified < MIN_ACTORS or total < MIN_TOTAL:
        result["status"] = "insufficient_traffic"  # counts above say why
        return result
    # Fields that behave like the requester's ID; where two of them disagree, the one still showing the
    # requester echoes them instead of naming the object's owner (#309).
    peers = {(c.items, c.owner): c for c in api.candidates.values()
             if c.linked >= MIN_FOREIGN and c.matched >= ECHO_PEER * c.linked}
    usual = {key: {actor: max(counts, key=counts.get) for actor, counts in c.per_actor.items()}
             for key, c in peers.items()}
    # A rival may sit elsewhere in the same response: the requester's ID at the top, the owner's inside a list
    # (#326 review). A list item is compared with its response's top level, the top level with every item.
    top = {response: values for group, _actor, values, response in api.item_values if not group}
    listed: dict = {}
    for group, _actor, values, response in api.item_values:
        if group:
            listed.setdefault(response, []).append((group, values))
    echoes, against = set(), set()  # against: the fields an echo was told apart from (#326 review)
    for key in peers:
        items, owner = key
        # rival -> response -> [kept on every disagreeing pair, rival kept on any]: a response counts once however
        # many of its items disagree (#326 review: three foreign editors in one response made the owner an echo)
        pair_stats: dict[tuple, dict[int, list[bool]]] = {}
        for group, actor, values, response in api.item_values:
            if group != items or owner not in values:
                continue
            others = [((items, name), value) for name, value in values.items()]  # the same object first
            if items:
                others += [(("", name), value) for name, value in top.get(response, {}).items()]
            else:
                others += [((inner, name), value) for inner, item in listed.get(response, ()) for name, value in item.items()]
            for rival, value in others:
                if rival != key and rival in peers and value != values[owner]:
                    stats = pair_stats.setdefault(rival, {}).setdefault(response, [True, False])
                    stats[0] &= values[owner] == usual[key].get(actor)
                    stats[1] |= value == usual[rival].get(actor)
        for rival, responses in pair_stats.items():
            disagreeing = len(responses)
            kept = sum(own_kept for own_kept, _ in responses.values())
            rival_kept = sum(other_kept for _, other_kept in responses.values())
            if (disagreeing >= MIN_FOREIGN and kept >= MIN_COVERAGE * disagreeing
                    and kept - rival_kept >= ECHO_MARGIN * disagreeing):
                echoes.add(key)
                against.add(rival)
    alternatives = _same_value(api)
    ranked = []
    for candidate in api.candidates.values():
        if candidate.present < MIN_COVERAGE * api.slots[candidate.items]:
            continue  # optional fields cannot mark every read
        if (candidate.items, candidate.owner) not in alternatives:
            continue  # the same values as a field shown instead of it (_same_value)
        modes = {actor: max(counts, key=counts.get) for actor, counts in candidate.per_actor.items()}
        s1 = sum(counts[modes[actor]] for actor, counts in candidate.per_actor.items()) / candidate.present
        # A value that changes on every item (memo ID, timestamp) also gives every requester a
        # different "usual" value; distinctness only counts as far as those usual values are real.
        s2 = s1 * (len(set(modes.values())) - 1) / (len(modes) - 1) if len(modes) > 1 else 0.0
        s3 = candidate.matched / candidate.linked if candidate.linked else MISSING
        s4 = 1.0 if candidate.id_shaped else 0.5
        s5 = (sum(count for counts in candidate.per_actor.values() for value, count in counts.items() if value in known)
              / candidate.present) if len(known) >= MIN_ACTORS else MISSING
        score = 0.5 * s3 + 0.2 * s1 + 0.2 * s2 + 0.1 * s4 if s3 != MISSING else 0.4 * s1 + 0.4 * s2 + 0.2 * s4
        notes = []
        if s3 == MISSING:
            notes.append("no_login_link")
        if len(modes) > 1 and len(set(modes.values())) == 1:
            notes.append("same_for_all_requesters")  # workspaceId, tenantId, visibility ...
        if candidate.path_checked and candidate.path_equal >= MIN_COVERAGE * candidate.path_checked:
            notes.append("equals_path_id")  # usually the object ID; the owner only for user objects
        # #292 4th review: an API grouped from several paths must have the field on each of them, or the rule
        # reads no owner there (/api/users/me answering /ownerId inside /api/users/{id} answering /id).
        # A path whose lists were all empty says nothing either way; one without the list at all lacks it.
        missing = sum(1 for path, lists in api.paths.items()
                      if (candidate.items and candidate.items not in lists)
                      or candidate.per_path.get(path, 0) < MIN_COVERAGE * api.path_slots.get((candidate.items, path), 0))
        if missing:
            notes.append("missing_on_paths")
        if (candidate.items, candidate.owner) in echoes:
            notes.append("echoes_requester")  # the requester's own ID, not the object's owner (#309)
        elif (candidate.items, candidate.owner) in against:
            # The same disagreement fits the owner kept by own reads next to an editor list (#326 review): a
            # person decides, the draft does not (module docstring).
            notes.append("against_echo")
        rule = {"owner": candidate.owner, **({"items": candidate.items} if candidate.items else {})}
        ranked.append({"rule": rule, "score": round(score, 3),
                       "signals": {"consistency": round(s1, 3), "distinctness": round(s2, 3),
                                   "login_match": round(s3, 3), "id_shape": s4, "user_id": round(s5, 3)},
                       "notes": notes, "missing_paths": missing,
                       "same_value": alternatives[(candidate.items, candidate.owner)], "linked": candidate.linked})
    # No field is the requester's own ID, but one holds user IDs: others' objects are read (module docstring).
    own = [c for c in ranked if c["signals"]["login_match"] >= ECHO_PEER]
    others = [c for c in ranked if c["signals"]["user_id"] >= MIN_COVERAGE and c["linked"] >= MIN_TOTAL]
    if others and not own:
        best = max(others, key=lambda c: (c["signals"]["user_id"], c["score"]))
        best["notes"].append("user_id_of_others")
        result["others_owned"] = [best["rule"]]
    for candidate in ranked:
        del candidate["linked"]  # used above only
    ranked.sort(key=lambda c: ("echoes_requester" in c["notes"], -c["score"], c["rule"].get("items", ""),
                               c["rule"]["owner"]))
    for upper, lower in zip(ranked, ranked[1:]):
        if ("echoes_requester" in upper["notes"]) != ("echoes_requester" in lower["notes"]):
            continue  # an echo ranks after every other candidate whatever its score (#309)
        if round(upper["score"] - lower["score"], 3) < CLOSE:  # patterns cannot choose; a person must
            for candidate in (upper, lower):
                if "close_to_next" not in candidate["notes"]:
                    candidate["notes"].append("close_to_next")
    result["candidates"] = ranked[:TOP]
    # every field taken for the requester's ID, named even past TOP: with "against_echo" one may be the owner
    result["echoes"] = [c["rule"] for c in ranked if "echoes_requester" in c["notes"]]
    if not ranked:
        result["status"] = "no_candidates"
    elif ranked[0]["score"] < CONFIDENT:
        result["status"] = "low_confidence"  # e.g. traffic that is mostly reads of others' objects
    return result


def suggest_logins(events: list[dict], templates=()) -> list[dict]:
    """Login rules (`logins`) read from the log itself, for when nobody wrote them (#309).

    The gateway fingerprints a login response's token and later Authorization headers by the same rule (#222),
    and a session cookie it set by name (#213), so a successful POST that hands out a value later requests carry
    as their credential is a login. Its user ID is the field of that response whose value comes back in the
    responses those requests got (the user's own records name them), with at least MIN_LOGINS different
    values (a constant such as "ok" or a role names nobody). A login response usually holds several such fields
    (id, e-mail, user name, creation time: one value per user, each coming back in the user's own records), and
    the values cannot tell them apart. Picking one by its name order made the #289 VulnBank log link requesters
    by /merchant/created_at, which only an echo of the requester carries, and the owner suggestion confidently
    chose that echo. So among the fields that come back as often (within CLOSE), the ID-shaped ones (numbers,
    UUIDs, long hex, as S4) go first, and when that leaves more than one, none is picked: "user" is left out,
    "user_ambiguous" is true, and a person picks from "user_candidates". A number that reads as a Unix time
    (_unix_time) is not ID-shaped here: Memos answers /data/id with /data/createdTs and /data/updatedTs, all
    numbers, one value per user, each back in the user's memos, and the three tied (#377). Returns, most logins first:
    {"route", "rule": {"token": pointer} or {"cookie": name}, plus "user" when one was picked, "logins",
    "user_ambiguous", "user_candidates": [{"user", "share", "id_shape"}]}. Pointers and counts only; values
    are keyed fingerprints held in memory for this call.

    A route segment equal to a user's name anywhere in the log (_identity_values, as rank() hides such GET paths)
    becomes {id}: POST /api/auth/staff5test answering "username": "staff5test" is shown as POST /api/auth/{id}
    (#326 review), which is also the rule that reads every user's login on that route. So does a segment that
    changes with the user logging in when no response names it (_per_user_segments).
    """
    key = secrets.token_bytes(32)

    def fingerprint(text: str) -> str:
        return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()

    names = _identity_values(events, fingerprint)
    order = sorted(range(len(events)), key=lambda i: (stamp(events[i]["time"]), i))
    position = {index: place for place, index in enumerate(order)}
    requests: dict = {}  # credential (the event actor) -> its requests, in time order
    for index in order:
        if events[index].get("actor"):
            requests.setdefault(events[index]["actor"], []).append(index)
    logins = []  # (event index, route parts, rule place, later requests of the credential)
    for index in order:
        event = events[index]
        body = _kept_body(event)
        if event["method"] != "POST" or not 200 <= event["status"] <= 299:
            continue
        issued = []  # (rule kind and place, the credential later requests would carry)
        if isinstance(body, dict):
            issued += [(("token", pointer), raw) for pointer, raw in _leaves(body)
                       if isinstance(raw, str) and raw.startswith("hmac:")]
        cookies = (event.get("response") or {}).get("set_cookie") or {}
        if isinstance(cookies, dict):
            issued += [(("cookie", name), f"{name}={value}") for name, value in cookies.items()
                       if isinstance(value, str) and value.startswith("hmac:")]
        for place, credential in issued:
            later = [i for i in requests.get(credential, ()) if position[i] > position[index]][:LATER_READS]
            if later:
                parts = _unnamed(_safe_route(event["path"], templates, "POST"), names, fingerprint).split("/")
                logins.append((index, parts, place, later))
    per_user = _per_user_segments(logins, events, fingerprint)
    routes: dict = {}
    for index, parts, place, later in logins:
        body = _kept_body(events[index])
        route = "/".join("{id}" if (place, _place(parts, i)) in per_user else part for i, part in enumerate(parts))
        entry = routes.setdefault(("POST " + route, place), {"logins": 0, "users": {}})
        entry["logins"] += 1
        seen: set = set()
        for i in later:
            if (read := _readable(events[i])) is not None:
                _scalar_texts(read, found=seen)
        seen = {fingerprint(text) for text in seen}
        moment = stamp(events[index]["time"]).timestamp()
        for pointer, raw in _leaves(body) if isinstance(body, dict) else ():
            if (text := _usable(raw)) is None:
                continue
            user = entry["users"].setdefault(pointer, {"back": 0, "values": set(), "shaped": True})
            user["values"].add(fingerprint(text))
            user["shaped"] &= _id_shaped(text) and not _unix_time(text, moment)
            user["back"] += fingerprint(text) in seen
    out = []
    for (route, (kind, where)), entry in routes.items():
        users = sorted(((round(user["back"] / entry["logins"], 3), user["shaped"], pointer)
                        for pointer, user in entry["users"].items()
                        if len(user["values"]) >= MIN_LOGINS and user["back"] >= MIN_COVERAGE * entry["logins"]),
                       key=lambda item: (-item[0], not item[1], item[2]))
        # A route with no user ID candidate is not shown (#326 review): no rule can be made of it, and one user's
        # logins, or responses giving a token and a login time, cannot tell a name in the path from a route word
        # (_per_user_segments needs a user ID that stays the same per segment).
        if entry["logins"] < MIN_LOGINS or not users:
            continue
        # the fields as good as the first by how often they come back, then by shape (see above)
        tied = [item for item in users if users[0][0] - item[0] < CLOSE]
        tied = [item for item in tied if item[1]] or tied
        rule = {kind: where, **({"user": tied[0][2]} if len(tied) == 1 else {})}
        out.append({"route": route, "rule": rule, "logins": entry["logins"], "user_ambiguous": len(tied) > 1,
                    "user_candidates": [{"user": pointer, "share": share, "id_shape": 1.0 if shaped else 0.5}
                                        for share, shaped, pointer in users[:TOP]]})
    out.sort(key=lambda item: (-item["logins"], item["route"]))
    return out


def _per_user_segments(logins: list[tuple], events: list[dict], fingerprint) -> set:
    """(rule place, segment place) of login route segments that name the user logging in (#326 review).

    _unnamed() hides a segment some response shows as a user's name; a login answering only a token and a
    numeric ID shows none, and one path cannot tell /api/auth/staff5test from /api/auth/local. Like _group() for
    GET paths, a segment is a value when two or more literals sit in the same place of logins handing out the
    credential at the same place, and one field of the login response (the user ID) has a single value per
    literal and a different one for each literal. /api/auth/local and /api/auth/google, each used by many users,
    stay. Where no such field exists (one user per route, or no user ID in the responses) the two cannot be told
    apart, and suggest_logins() leaves out a route with no user ID candidate: a hidden route word costs a wider
    rule or a login place a person writes, a shown name leaks a person.
    """
    places: dict = {}  # (rule place, segment place) -> literal -> fields of each login: {pointer: fingerprint}
    for index, parts, place, _later in logins:
        body = _kept_body(events[index])
        fields = {pointer: fingerprint(text) for pointer, raw in (_leaves(body) if isinstance(body, dict) else ())
                  if (text := _usable(raw)) is not None}
        for i, part in enumerate(parts):
            if i >= 2 and part and not PARAM.fullmatch(part):  # past the first segment, as _named()
                places.setdefault((place, _place(parts, i)), {}).setdefault(part, []).append(fields)
    found = set()
    for key, literals in places.items():
        if len(literals) < 2:
            continue
        logged = [fields for each in literals.values() for fields in each]
        for pointer in set.intersection(*(set(fields) for fields in logged)):
            values = [{fields[pointer] for fields in each} for each in literals.values()]
            if all(len(value) == 1 for value in values) and len(set().union(*values)) == len(values):
                found.add(key)
                break
    return found


def inferred_logins(events: list[dict], templates=(), *, found: list[dict] | None = None) -> dict | None:
    """The `logins` section suggest_logins() would fill: each route's best rule that names a user, or None.

    `found` is suggest_logins()'s result when the caller already has it, so the log is read once (#326 review).
    The rules come in the order a save keeps (fixed_first): the first rule whose route matches reads a login, so
    POST /api/auth/{id} before POST /api/auth/local (more logins) would read local logins until a save
    reordered them, and the suggestions would change with it (#326 review).
    """
    rules = {}
    for item in (suggest_logins(events, templates) if found is None else found):
        if "user" in item["rule"] and item["route"] not in rules:
            rules[item["route"]] = item["rule"]
    return {"logins": fixed_first(rules)} if rules else None


def draft(results: list[dict], config: dict | None = None, *, events: list[dict] | None,
          templates=()) -> tuple[dict, list[dict]]:
    """An ownership configuration draft from confident suggestions, and the APIs a person must decide.

    Only an API whose status is "ok" (first score at least CONFIDENT) and whose first candidate is
    neither "close_to_next" nor "no_login_link" goes into the draft; every other API is listed for
    review with the reason. Without the login match (S3) the score rests on patterns alone, and a
    per-user numeric field (card or phone number) outscores a string owner ID by the ID-shape weight
    (0.1, more than CLOSE), so it is not trusted for the draft. The draft is a file for a person to
    check and copy into AP_EYE_OWNERSHIP, never applied by itself: a wrong field silently swaps
    "mine" and "someone else's" (#235). The login and self-endpoint rules (#282 `selves`) given with
    --config are kept so the draft is a complete configuration.

    A rule applies to every path its route matches, not only the reads it was ranked on (#292 review), so
    two more cases go to review: "mixed_paths", when suggest() left paths of another response structure out
    of the API (they would be read with this pointer), and "covers_other_api", when the route also matches
    another API in the results that gets no rule of its own (GET /api/users/{id} also matches
    /api/users/me; a fixed route's own rule goes first, so with one the wider rule is fine).

    #292 4th review: those cases were found one example at a time, so the draft is now checked against the
    log itself. "missing_on_paths" and "inferred_path" send an API to review when its first candidate lacks
    the field on one of the API's paths, or when the API joined literal path segments into {id} with no spec
    (a guess that they are one API, even when a response showed the segment to be a value). And `events`
    (the log the results came from; None only to skip the check, as unit tests of the reasons above do):
    every draft rule is applied, in the order a save keeps, to every read the first stage compares with its
    requester (_gateway_reads) by the first stage's own code (ownership.response_owners). A rule that reads
    an owner (or a public item) on less than MIN_COVERAGE of one path's reads goes to review as
    "fails_on_paths"; one that reads paths of another API, shown or hidden (rank() leaves low-traffic and
    named paths unnamed), goes as "covers_other_api" with "covered_paths", a count.
    """
    reasons, failed, covered = {}, {}, {}
    rules = {api["api_id"]: api["candidates"][0]["rule"] for api in results if api["candidates"]}
    order = list(fixed_first(rules))
    matches = _matches(order, rules, _gateway_reads(events, templates)) if events is not None else None
    for api in results:
        top = api["candidates"][0] if api["candidates"] else None
        notes = top["notes"] if top else []
        if api.get("others_owned") and api["status"] in ("ok", "low_confidence"):
            reasons[api["api_id"]] = "reads_others"  # others' objects are read, not just "low_confidence" (#309)
        elif api["status"] != "ok" or not top:
            reasons[api["api_id"]] = api["status"]
        elif "echoes_requester" in notes:  # every candidate echoes the requester (#309)
            reasons[api["api_id"]] = "echoes_requester"
        elif "against_echo" in notes:  # first only because another field was taken for an echo (#326 review)
            reasons[api["api_id"]] = "against_echo"
        elif "close_to_next" in notes or "no_login_link" in notes:
            reasons[api["api_id"]] = "close_to_next" if "close_to_next" in notes else "no_login_link"
        elif api.get("hidden_paths"):
            reasons[api["api_id"]] = "mixed_paths"
        elif "missing_on_paths" in notes:
            reasons[api["api_id"]] = "missing_on_paths"
        elif api.get("inferred"):
            reasons[api["api_id"]] = "inferred_path"
    covers = {api["api_id"]: [other["api_id"] for other in results
                              if other["api_id"] != api["api_id"] and _covers(api["api_id"], other["api_id"])]
              for api in results}
    while True:
        changed = True
        while changed:  # dropping a rule can leave another API's route covering it
            changed = False
            for api in results:
                name = api["api_id"]
                if name not in reasons and any(other in reasons for other in covers[name]):
                    reasons[name], changed = "covers_other_api", True
        if matches is None:
            break
        failing, foreign = _check([name not in reasons for name in order], order, matches)
        if not failing and not foreign:
            break
        # dropping one rule changes which rule reads the others' paths, so check again
        for name, paths in failing.items():
            reasons[name], failed[name] = "fails_on_paths", paths
        for name, paths in foreign.items():
            if name not in reasons:
                reasons[name], covered[name] = "covers_other_api", paths
    owners, review = {}, []
    for api in results:
        name = api["api_id"]
        if name not in reasons:
            owners[name] = rules[name]
            continue
        # The top candidates (up to TOP, as many as suggest() kept) go with the reason, so a person can
        # decide without searching the full output; ties of three are common.
        item = {"api_id": name, "status": api["status"], "reason": reasons[name],
                "candidates": [{"rule": c["rule"], "score": c["score"]} for c in api["candidates"][:TOP]]}
        if reasons[name] == "covers_other_api":
            item["covers"] = [other for other in covers[name] if other in reasons]
            if covered.get(name):
                item["covered_paths"] = covered[name]  # by count: a hidden path may hold a name
        elif reasons[name] == "mixed_paths":
            item["hidden_paths"] = api["hidden_paths"]
        elif reasons[name] == "missing_on_paths":
            item["missing_paths"] = api["candidates"][0]["missing_paths"]
        elif reasons[name] == "fails_on_paths":
            item["failed_paths"] = failed[name]
        elif reasons[name] == "reads_others":
            item["others_owned"] = api["others_owned"]
        elif reasons[name] == "against_echo":
            item["echoes"] = api.get("echoes", [])
        review.append(item)
    configuration = {"owners": fixed_first(owners), "logins": dict((config or {}).get("logins") or {})}
    if (config or {}).get("selves"):
        configuration["selves"] = dict(config["selves"])
    return configuration, review


def fixed_first(owners: dict) -> dict:
    """Rules with more fixed path parts first, otherwise in the given order (#292 review).

    The first stage and the gateway use the first rule whose route matches, so with /api/users/profile and
    /api/users/{id} the order decides which pointer reads /api/users/profile. Fixed first is the OpenAPI
    rule (inventory.traffic.spec_templates does the same) and does not depend on how a file was written.
    A save (ops.ownership_settings) and the draft use this one order.
    """
    return dict(sorted(owners.items(), key=lambda item: -_literal_parts(item[0])))  # sorted() is stable


def _gateway_reads(events: list[dict], templates=()) -> list[tuple]:
    """(event, observed path) of every read whose owner the first stage compares with its requester: a
    successful GET of a known requester whose JSON body was kept, an object or a list (#292 4th review: a
    list body is not ranked, but the gateway reads it with the rule). Without a requester mark_owners leaves
    owner_is_other missing, so an anonymous read neither proves nor breaks a rule (one anonymous 200 on
    another path sent a good rule to review)."""
    return [(event, _api_template(event["path"], templates)) for event in events
            if event["method"] == "GET" and event.get("actor") and _kept_body(event) is not None]


def _matches(order: list[str], rules: dict, reads: list[tuple]) -> list[tuple]:
    """For each read, (event, observed path, [(index in `order`, OwnerRule, status)] of every rule whose route
    matches, in order). Computed once; _check then takes the first one still in the draft.

    A read whose list (`items`) is empty names no owner either way, so that rule's match is left out.
    """
    if not order:
        return []
    parsed = Ownership({"owners": {name: rules[name] for name in order}}).owners  # same order as `order`
    out = []
    for event, observed in reads:
        body = _kept_body(event)
        hits = []
        for index, (verb, pattern, rule) in enumerate(parsed):
            if verb != "GET" or not pattern.match(event["path"]):
                continue
            try:
                if rule.items and pointer_value(body, rule.items) == []:
                    hits.append((index, rule, None))
                    continue
            except LookupError:
                pass
            hits.append((index, rule, response_owners(event, rule)[1]))
        if hits:
            out.append((event, observed, hits))
    return out


def _check(drafted: list[bool], order: list[str], matches: list[tuple]) -> tuple[dict, dict]:
    """Apply the drafted rules (`drafted[i]` for `order[i]`) to the reads: ({key: paths it reads an owner on
    less than MIN_COVERAGE of the reads}, {key: paths of another API it reads}).

    Paths are observed paths (normalize_path, so /api/users/5 and /api/users/6 are one). A drafted API never
    joined paths by a guess (those go to review as "inferred_path"), so its own reads have its own path; any
    other path its rule reads belongs to another API that has no earlier rule.
    """
    counts: dict = {}  # (key, path) -> [good, reads]
    for event, observed, hits in matches:
        hit = next(((index, status) for index, _, status in hits if drafted[index]), None)
        if hit is None or hit[1] is None:
            continue
        count = counts.setdefault((order[hit[0]], observed), [0, 0])
        count[0] += hit[1] in ("ok", "public")
        count[1] += 1
    failing, foreign = {}, {}
    for (key, path), (good, total) in counts.items():
        if good < MIN_COVERAGE * total:
            failing[key] = failing.get(key, 0) + 1
        if path != key.partition(" ")[2]:
            foreign[key] = foreign.get(key, 0) + 1
    return failing, foreign


def _literal_parts(api_id: str) -> int:
    return len(_literals(api_id))


def _covers(api_id: str, other: str) -> bool:
    """Whether a rule keyed `api_id` would also read `other`'s paths (ownership._route matching)."""
    method, _, path = api_id.partition(" ")
    other_method, _, other_path = other.partition(" ")
    if method != other_method or _literal_parts(other) <= _literal_parts(api_id):
        return False  # a rule with as many fixed parts or more is placed first and keeps its own paths
    pattern = "".join("[^/]+" if PARAM.fullmatch(part) else re.escape(part) for part in re.split(r"(\{[^{}/]+\})", path))
    return re.fullmatch(pattern, other_path) is not None


def _rule_text(rule: dict) -> str:
    """A candidate rule as one short pointer, e.g. /data[]/creatorId for a list item field."""
    return f"{rule['items']}[]{rule['owner']}" if rule.get("items") else rule["owner"]


def main(argv: list[str] | None = None) -> int:
    from ap_eye.collector.gateway import read_gateway_log
    parser = argparse.ArgumentParser(description="Suggest response owner fields from a gateway log (#235).")
    parser.add_argument("log", help="gateway access.log (JSON lines)")
    parser.add_argument("--config", help="ownership JSON with 'logins' rules, for the login-match signal")
    parser.add_argument("--draft", help="also write an ownership configuration draft of the confident APIs "
                                        "to this new file, for a person to check (never overwrites)")
    args = parser.parse_args(argv)
    config = None
    if args.config:
        with open(args.config, encoding="utf-8") as handle:
            config = json.load(handle)
    with open(args.log, encoding="utf-8") as handle:
        events, _ = read_gateway_log(handle)
    if not (config or {}).get("logins") and not (config or {}).get("selves"):
        found = suggest_logins(events)
        inferred = inferred_logins(events, found=found)  # #309: the login locations the log itself shows
        for item in found:
            if item["user_ambiguous"]:
                print(f"login {item['route']} found, but its user ID could be any of "
                      + ", ".join(c["user"] for c in item["user_candidates"]) + "; write the logins rule by hand",
                      file=sys.stderr)
        if inferred is not None:
            config = {**(config or {}), **inferred}
            print("logins found in the log (check before use): "
                  + json.dumps(inferred["logins"], ensure_ascii=False), file=sys.stderr)
    report = rank(events, ownership=config)
    results = report["apis"]
    json.dump(results, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    hidden = report["hidden"]
    if hidden["paths"]:
        print(f"hidden: {hidden['paths']} path(s), {hidden['reads']} read(s) without a spec template, not shown "
              f"because a segment may be a name: {hidden['paths'] - hidden['named_paths']} with too little traffic, "
              f"{hidden['named_paths']} with a segment equal to a user's name in the log", file=sys.stderr)
    if args.draft:
        configuration, review = draft(results, config, events=events)
        try:
            with open(args.draft, "x", encoding="utf-8") as handle:  # "x": an existing file is kept
                json.dump(configuration, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
        except FileExistsError:
            print(f"error: {args.draft} exists; choose a new file", file=sys.stderr)
            return 2
        print(f"draft: {len(configuration['owners'])} API(s) written to {args.draft}; check before use",
              file=sys.stderr)
        for item in review:
            shown = ", ".join(f"{_rule_text(c['rule'])} {c['score']:.3f}" for c in item["candidates"])
            why = item["reason"] + (f": also {', '.join(item['covers'])}" if item.get("covers") else "") \
                + (f": {item['hidden_paths']} path(s) of another structure" if item.get("hidden_paths") else "") \
                + (f": {item['missing_paths']} path(s) without the field" if item.get("missing_paths") else "") \
                + (f": no owner read on {item['failed_paths']} path(s)" if item.get("failed_paths") else "") \
                + (f": also reads {item['covered_paths']} path(s) of other APIs" if item.get("covered_paths") else "") \
                + (f": user IDs of others at {_rule_text(item['others_owned'][0])}" if item.get("others_owned") else "") \
                + (f": taken for the requester's ID {', '.join(map(_rule_text, item['echoes']))}" if item.get("echoes") else "")
            print(f"review: {item['api_id']} ({why})" + (f" -> {shown}" if shown else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
