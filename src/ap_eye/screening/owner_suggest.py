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
  needs the login rules and, on real logs, #222). -1 when no read could be linked to a login.
- S4 ID shape: numbers, UUIDs or long hex get 1, anything else 0.5.

score = 0.5*S3 + 0.2*S1 + 0.2*S2 + 0.1*S4 with S3, else 0.4*S1 + 0.4*S2 + 0.2*S4.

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

from ap_eye.inventory.traffic import ID_SEGMENT, normalize_path
from ap_eye.screening.features import MISSING, stamp
from ap_eye.screening.ownership import Ownership, _scalar, login_identity

MIN_ACTORS = 2  # requesters with at least MIN_PER_ACTOR successful reads
MIN_PER_ACTOR = 3
MIN_TOTAL = 10  # successful reads on the API
MIN_COVERAGE = 0.8  # share of items (or responses) that carry the field
TOP = 3
CONFIDENT = 0.8  # a lower first score is reported as "low_confidence"
CLOSE = 0.05  # candidates this close in score are marked "close_to_next"
MAX_DEPTH = 4  # nesting levels searched inside one object
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# A path segment normalize_path keeps but that holds a person's identifier (#292 review): an email, also
# %40-encoded, or a phone-like run of digits. It becomes {id} so the API name never carries the value.
PERSONAL_SEGMENT = re.compile(r"[^/]*(?:@|%40)[^/]*|\+?\d[\d.\-]{6,}\d")


PARAM = re.compile(r"\{[^/{}]+\}")


def _api_template(path: str, templates) -> str:
    """The API path of a GET read: the spec template, else normalize_path with personal segments as {id}.

    One path alone cannot tell a username segment (/users/alice) from a fixed one (/users/me);
    _value_segments() and _group() find the ones the responses show to be a value.
    """
    template = normalize_path(path, templates, "GET")
    return "/".join("{id}" if PERSONAL_SEGMENT.fullmatch(part) else part for part in template.split("/"))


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
    """Which observed paths are one API, without a spec: ({template: grouped or None}, {grouped: left out}).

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
                hidden[grouped] = hidden.get(grouped, 0) + 1
    return mapping, hidden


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


def _lists(node: dict, prefix: str = "", depth: int = 0):
    """(pointer, list of objects) for lists of objects inside a JSON object (e.g. Memos `/data`)."""
    for name, value in node.items():
        pointer = f"{prefix}/{_token(str(name))}"
        if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            yield pointer, value
        elif isinstance(value, dict) and depth + 1 < MAX_DEPTH:
            yield from _lists(value, pointer, depth + 1)


def _usable(value: object) -> str | None:
    """Text of a value that could be an ID; gateway-masked secrets and long free text are not."""
    text = _scalar(value)
    if text is None or text.startswith("hmac:") or text == "***" or len(text) > 128 or any(c.isspace() for c in text):
        return None
    return text


def _id_shaped(text: str) -> bool:
    return bool(ID_SEGMENT.fullmatch(text) or UUID.fullmatch(text))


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


@dataclass
class _Api:
    reads: dict = field(default_factory=dict)  # actor -> successful reads with a JSON object body
    slots: dict = field(default_factory=dict)  # items pointer -> number of objects seen there
    candidates: dict = field(default_factory=dict)  # (items, owner) -> _Candidate


def _path_id(template: str, path: str) -> str | None:
    """The single `{...}` path segment's value, when the template has exactly one."""
    segments, actual = template.split("/"), path.split("/")
    spots = [i for i, part in enumerate(segments) if part.startswith("{") and part.endswith("}")]
    return actual[spots[0]] if len(spots) == 1 and len(segments) == len(actual) else None


def suggest(events: list[dict], *, ownership: Ownership | dict | None = None, templates=()) -> list[dict]:
    """Rank owner field candidates per GET API from read_gateway_log() events.

    `ownership` supplies the login rules for S3 (its `owners` are ignored). Returns one entry per API,
    sorted by API: {"api_id", "status", "actors", "reads", "hidden_paths", "candidates": [...]} where status
    is "ok", "low_confidence" (first score under CONFIDENT), "insufficient_traffic" or "no_candidates", and
    hidden_paths counts paths of another response structure left out of the API (_group).
    """
    if not isinstance(ownership, Ownership):
        ownership = Ownership(ownership)
    key = secrets.token_bytes(32)

    def fingerprint(text: str) -> str:
        return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()

    def readable(event: dict) -> dict | None:
        response = event.get("response") or {}
        body = response.get("content") if response.get("logged") == "full" else None
        if event["method"] != "GET" or not event.get("actor") or not 200 <= event["status"] <= 299:
            return None
        return body if isinstance(body, dict) else None

    # A literal segment seen as a value in any of its own responses is {id} for every read of that path.
    patterns = [pattern for pattern, _, _ in templates]
    valued: dict = {}
    seen: dict = {}  # template -> response structure and reads, for paths no spec template matched
    for event in events:
        body = readable(event)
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
        login = login_identity(event, ownership.login_rule(event["method"], event["path"]))
        if login is not None:
            identity[fingerprint(login[0])] = fingerprint(login[1])
        body = readable(event)
        if body is None:
            continue
        actor = event.get("actor")
        template = _api_template(event["path"], templates)
        template = grouped.get(template, template)
        if template is None:
            continue  # left out of its group: another response structure (see _group)
        api = apis.setdefault(f"GET {template}", _Api())
        actor = fingerprint(actor)
        api.reads[actor] = api.reads.get(actor, 0) + 1
        own = identity.get(actor)
        path_id = _path_id(template, event["path"])
        groups = [("", [body])] + list(_lists(body))
        for items, objects in groups:
            api.slots[items] = api.slots.get(items, 0) + len(objects)
            for item in objects:
                for owner, raw in _leaves(item):
                    text = _usable(raw)
                    if text is None:
                        continue
                    candidate = api.candidates.setdefault((items, owner), _Candidate(items, owner))
                    value = fingerprint(text)
                    counts = candidate.per_actor.setdefault(actor, {})
                    counts[value] = counts.get(value, 0) + 1
                    candidate.present += 1
                    candidate.id_shaped &= _id_shaped(text)
                    if own is not None:
                        candidate.linked += 1
                        candidate.matched += value == own
                    if not items and path_id is not None:
                        candidate.path_checked += 1
                        candidate.path_equal += text == path_id
    return [_rank(api_id, apis[api_id], hidden.get(api_id.partition(" ")[2], 0)) for api_id in sorted(apis)]


def _rank(api_id: str, api: _Api, hidden: int = 0) -> dict:
    total = sum(api.reads.values())
    qualified = sum(1 for count in api.reads.values() if count >= MIN_PER_ACTOR)
    # hidden_paths: paths in the same place left out for another response structure; the rule still covers them
    result = {"api_id": api_id, "status": "ok", "actors": len(api.reads), "reads": total, "hidden_paths": hidden,
              "candidates": []}
    if qualified < MIN_ACTORS or total < MIN_TOTAL:
        result["status"] = "insufficient_traffic"  # counts above say why
        return result
    ranked = []
    for candidate in api.candidates.values():
        if candidate.present < MIN_COVERAGE * api.slots[candidate.items]:
            continue  # optional fields cannot mark every read
        modes = {actor: max(counts, key=counts.get) for actor, counts in candidate.per_actor.items()}
        s1 = sum(counts[modes[actor]] for actor, counts in candidate.per_actor.items()) / candidate.present
        # A value that changes on every item (memo ID, timestamp) also gives every requester a
        # different "usual" value; distinctness only counts as far as those usual values are real.
        s2 = s1 * (len(set(modes.values())) - 1) / (len(modes) - 1) if len(modes) > 1 else 0.0
        s3 = candidate.matched / candidate.linked if candidate.linked else MISSING
        s4 = 1.0 if candidate.id_shaped else 0.5
        score = 0.5 * s3 + 0.2 * s1 + 0.2 * s2 + 0.1 * s4 if s3 != MISSING else 0.4 * s1 + 0.4 * s2 + 0.2 * s4
        notes = []
        if s3 == MISSING:
            notes.append("no_login_link")
        if len(modes) > 1 and len(set(modes.values())) == 1:
            notes.append("same_for_all_requesters")  # workspaceId, tenantId, visibility ...
        if candidate.path_checked and candidate.path_equal >= MIN_COVERAGE * candidate.path_checked:
            notes.append("equals_path_id")  # usually the object ID; the owner only for user objects
        rule = {"owner": candidate.owner, **({"items": candidate.items} if candidate.items else {})}
        ranked.append({"rule": rule, "score": round(score, 3),
                       "signals": {"consistency": round(s1, 3), "distinctness": round(s2, 3),
                                   "login_match": round(s3, 3), "id_shape": s4},
                       "notes": notes})
    ranked.sort(key=lambda c: (-c["score"], c["rule"].get("items", ""), c["rule"]["owner"]))
    for upper, lower in zip(ranked, ranked[1:]):
        if round(upper["score"] - lower["score"], 3) < CLOSE:  # patterns cannot choose; a person must
            for candidate in (upper, lower):
                if "close_to_next" not in candidate["notes"]:
                    candidate["notes"].append("close_to_next")
    result["candidates"] = ranked[:TOP]
    if not ranked:
        result["status"] = "no_candidates"
    elif ranked[0]["score"] < CONFIDENT:
        result["status"] = "low_confidence"  # e.g. traffic that is mostly reads of others' objects
    return result


def draft(results: list[dict], config: dict | None = None) -> tuple[dict, list[dict]]:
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
    """
    reasons = {}
    for api in results:
        top = api["candidates"][0] if api["candidates"] else None
        notes = top["notes"] if top else []
        if api["status"] != "ok" or not top:
            reasons[api["api_id"]] = api["status"]
        elif "close_to_next" in notes or "no_login_link" in notes:
            reasons[api["api_id"]] = "close_to_next" if "close_to_next" in notes else "no_login_link"
        elif api.get("hidden_paths"):
            reasons[api["api_id"]] = "mixed_paths"
    covers = {api["api_id"]: [other["api_id"] for other in results
                              if other["api_id"] != api["api_id"] and _covers(api["api_id"], other["api_id"])]
              for api in results}
    changed = True
    while changed:  # dropping a rule can leave another API's route covering it
        changed = False
        for api in results:
            name = api["api_id"]
            if name not in reasons and any(other in reasons for other in covers[name]):
                reasons[name], changed = "covers_other_api", True
    owners, review = {}, []
    for api in results:
        name = api["api_id"]
        if name not in reasons:
            owners[name] = api["candidates"][0]["rule"]
            continue
        # The top candidates (up to TOP, as many as suggest() kept) go with the reason, so a person can
        # decide without searching the full output; ties of three are common.
        item = {"api_id": name, "status": api["status"], "reason": reasons[name],
                "candidates": [{"rule": c["rule"], "score": c["score"]} for c in api["candidates"][:TOP]]}
        if reasons[name] == "covers_other_api":
            item["covers"] = [other for other in covers[name] if other in reasons]
        elif reasons[name] == "mixed_paths":
            item["hidden_paths"] = api["hidden_paths"]
        review.append(item)
    # The first matching rule is used (first stage, gateway): fixed routes first, as a save orders them.
    owners = dict(sorted(owners.items(), key=lambda item: -_literal_parts(item[0])))
    configuration = {"owners": owners, "logins": dict((config or {}).get("logins") or {})}
    if (config or {}).get("selves"):
        configuration["selves"] = dict(config["selves"])
    return configuration, review


def _literal_parts(api_id: str) -> int:
    return sum(1 for part in api_id.partition(" ")[2].split("/") if part and not PARAM.fullmatch(part))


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
    results = suggest(events, ownership=config)
    json.dump(results, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    if args.draft:
        configuration, review = draft(results, config)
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
                + (f": {item['hidden_paths']} path(s) of another structure" if item.get("hidden_paths") else "")
            print(f"review: {item['api_id']} ({why})" + (f" -> {shown}" if shown else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
