"""Response owners and the requester's own user ID (#233).

Sequential access (#189) and per-request features (#232) cannot tell the requester's own objects from
someone else's. The owner is the target app's value (e.g. Memos `creatorId`, VulnShop `user.id`);
this module reads it from the logged JSON response at a configured JSON Pointer and keeps only a
pseudonym. It also learns which user a requester is from login responses, so a later read can be
marked as "owner is someone else".

Configuration (a dict, e.g. loaded from JSON):

    {"owners": {"GET /api/users/{id}": {"owner": "/user/id"},
                "GET /api/memo": {"items": "/data", "owner": "/creatorId",
                                  "visibility": "/visibility", "public": ["PUBLIC"]}},
     "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"},
                "POST /api/auth/signin": {"cookie": "memos_session", "user": "/data/id"}}}

Keys are "METHOD /path" where a `{name}` segment matches any one path segment. A login rule names the
user ID pointer and where the issued credential is: `token` (a JSON Pointer into the response body) or
`cookie` (the name of the session cookie the response sets), not both.

Requester ID (#233, stage 2): a login response holds the issued token (the gateway turns the `token`
key into an `hmac:` fingerprint) and the user's ID. Once the Authorization header fingerprint equals
that token fingerprint (#222), the requester is linked to that user. Tokens that never appeared in a
login response (for example forged JWTs) stay unknown (-1); they are never taken as "own". JWT claims
are not read: with a weak signing key (VulnShop) they can be forged and a foreign read would look like
the requester's own.

Cookie sessions (Memos): the login response sets a session cookie instead of returning a token. The
gateway logs it as a fingerprint per cookie name (#213), the same fingerprint the later requests' Cookie
header carries, and collector.gateway keeps it as `response.set_cookie`. The requester of those requests
is "name=fingerprint" of their session cookies (collector.gateway._actor), so the login links when the
request carries that one session cookie. Requests that carry several session-named cookies, or whose
session cookie name the actor rule does not recognise next to other cookies, stay unknown (-1).

Self endpoints (#281): some apps issue tokens outside the logged traffic, so no login response links
them. A reviewed `selves` rule names an endpoint that answers "who am I" from the credential alone,
e.g. {"selves": {"GET /api/profile": {"user": "/user/username"}}}. Its 2xx response links the
requester's credential to that user: this is the server's own view of the token after validating it,
not a claim read from the token. `query_absent: true` additionally requires the entire query string to
be captured and empty. It is for endpoints such as a caller-scoped cart whose query form can select
another user; a missing query capture is not accepted as empty.

The integrated gateway can persist the same link as a credential fingerprint and user pseudonym. It is
accepted only with an explicitly allowed ownership configuration mark. The gateway stores query presence,
never the query value, and a missing presence flag fails `query_absent: true` closed.

Request owners (#281): when the response does not name the owner (DVAPI `GET /api/getNote` returns only
the note), an owner rule may take it from a request query key instead: {"query": "username"}.
Legacy `owner_only: true` and `read_access: "owner_only"` record that only the owner may read the
object. `read_access: "authenticated"` records a separately reviewed policy that any authenticated
user may read it. A missing read policy, including legacy `owner_only: false`, stays unknown.

Nothing here keeps raw owner values, user IDs, tokens or bodies; values are never null (11/16).
"""
from __future__ import annotations

import copy
import re
import json
import os
import hashlib
from dataclasses import dataclass, field
from urllib.parse import parse_qsl

from ap_eye.collector.gateway import EVIDENCE_SCHEMA
from ap_eye.screening.features import MISSING, stamp

OWNER_STATUSES = ("ok", "not_configured", "no_success", "no_body", "no_owner", "public")
READ_ACCESS_POLICIES = frozenset({"owner_only", "authenticated"})


ANY_CONFIG = object()  # callers that do not know which configuration produced gateway evidence


def other_evidence_config(event: dict, expected=ANY_CONFIG) -> bool:
    """Both stages reject gateway owner/login evidence made with another configuration.

    Body-only events are interpreted locally with the current rules. File settings may
    explicitly accept None (unmarked gateway evidence); saved settings accept only their mark.
    """
    evidence = event.get("evidence")
    return expected is not ANY_CONFIG and isinstance(evidence, dict) and evidence.get("config") not in expected


def _parse_ownership_config(config: object) -> 'Ownership':
    if not isinstance(config, dict):
        raise ValueError('ownership config must be an object')
    return Ownership(config)


def load_ownership_from_json(raw: str) -> 'Ownership':
    """Parse a JSON ownership string; raises ValueError when invalid."""
    try:
        return _parse_ownership_config(json.loads(raw))
    except (ValueError, TypeError, KeyError) as error:
        raise ValueError('invalid reviewed ownership configuration') from error


def load_ownership(path: str | os.PathLike | None = None) -> 'Ownership | None':
    """Load Ownership from an explicit JSON path or AP_EYE_OWNERSHIP; None when unset."""
    if path is None:
        return load_ownership_from_env()
    target = os.fspath(path)
    target_str = (target.decode() if isinstance(target, bytes) else target).strip()
    if not target_str:
        return None
    try:
        with open(target_str, encoding='utf-8') as handle:
            return _parse_ownership_config(json.load(handle))
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ValueError('invalid reviewed ownership configuration') from error


def load_ownership_from_env() -> 'Ownership | None':
    """The same reviewed config used by stage 1; recommendations are not auto-adopted."""
    path = os.environ.get('AP_EYE_OWNERSHIP', '').strip()
    if not path:
        return None
    try:
        with open(path, encoding='utf-8') as handle:
            return _parse_ownership_config(json.load(handle))
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ValueError('invalid reviewed ownership configuration') from error


def pointer_value(document: object, pointer: str) -> object:
    """RFC 6901 JSON Pointer (same rules as evidence._select). Raises LookupError when absent."""
    value = document
    for token in pointer.split("/")[1:] if pointer else []:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and token.isdigit() and str(int(token)) == token and int(token) < len(value):
            value = value[int(token)]
        else:
            raise LookupError(pointer)
    return value


def _scalar(value: object) -> str | None:
    """An ID value as text; bools, nulls, objects and lists are not IDs."""
    if isinstance(value, bool) or not isinstance(value, (int, str)) or value == "":
        return None
    return str(value)


def _route(key: str) -> tuple[str, re.Pattern]:
    method, _, path = key.partition(" ")
    if not method or not path.startswith("/"):
        raise ValueError(f"ownership route must be 'METHOD /path': {key!r}")
    pattern = "".join("[^/]+" if re.fullmatch(r"\{[^{}/]+\}", part) else re.escape(part)
                      for part in re.split(r"(\{[^{}/]+\})", path))
    return method.upper(), re.compile(f"^{pattern}$")


@dataclass(frozen=True)
class OwnerRule:
    owner: str | None  # response JSON Pointer; None when `query` names the owner
    items: str | None = None
    visibility: str | None = None
    public: frozenset = field(default_factory=frozenset)
    query: str | None = None
    owner_only: bool = False
    read_access: str | None = None
    path_template: str | None = None


@dataclass(frozen=True)
class SelfRule:
    user: str
    query_absent: bool = False


@dataclass(frozen=True)
class LoginRule:
    token: str | None
    user: str
    cookie: str | None = None  # session cookie name, for apps that log in with a cookie (#233)


class Ownership:
    """Parsed ownership configuration; see the module docstring for the format."""

    def __init__(self, config: dict | None = None):
        config = config or {}
        self.revision = hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.owners, self.logins, self.selves = [], [], []
        self._config: dict[str, dict] = {}
        if "owners" in config and config["owners"] is not None:
            self._config["owners"] = {}
        for key, rule in (config.get("owners") or {}).items():
            read_access = rule.get("read_access") if isinstance(rule, dict) else None
            legacy_owner_only = rule.get("owner_only", False) if isinstance(rule, dict) else False
            if isinstance(rule, dict) and read_access is not None and read_access not in READ_ACCESS_POLICIES:
                raise ValueError(f"owner rule for {key!r} has unknown read_access {read_access!r}")
            if isinstance(rule, dict) and "read_access" in rule and "owner_only" in rule:
                raise ValueError(f"owner rule for {key!r} cannot combine 'read_access' and 'owner_only'")
            if (not isinstance(rule, dict)
                    or [isinstance(rule.get(name), str) and bool(rule.get(name)) for name in ("owner", "query")].count(True) != 1
                    or not isinstance(legacy_owner_only, bool)):
                raise ValueError(f"owner rule for {key!r} needs either an 'owner' pointer or a 'query' key")
            effective_access = read_access or ("owner_only" if legacy_owner_only is True else None)
            method, pattern = _route(key)
            path_template = key.partition(" ")[2]
            self.owners.append((method, pattern, OwnerRule(
                rule.get("owner"), rule.get("items"), rule.get("visibility"),
                frozenset(rule.get("public") or ()), rule.get("query"),
                effective_access == "owner_only", effective_access, path_template,
            )))
            owner_entry: dict[str, object] = {}
            for field_name in ("owner", "query", "items", "visibility"):
                if rule.get(field_name):
                    owner_entry[field_name] = rule[field_name]
            if "public" in rule and rule["public"] is not None:
                owner_entry["public"] = list(rule["public"])
            if "owner_only" in rule:
                owner_entry["owner_only"] = rule["owner_only"]
            if "read_access" in rule:
                owner_entry["read_access"] = rule["read_access"]
            self._config["owners"][key] = owner_entry
        if "selves" in config and config["selves"] is not None:
            self._config["selves"] = {}
        for key, rule in (config.get("selves") or {}).items():
            if (not isinstance(rule, dict) or not isinstance(rule.get("user"), str) or not rule["user"]
                    or not isinstance(rule.get("query_absent", False), bool)):
                raise ValueError(f"self rule for {key!r} needs a 'user' pointer")
            self.selves.append((*_route(key), SelfRule(rule["user"], rule.get("query_absent", False))))
            self._config["selves"][key] = {"user": rule["user"]}
            if "query_absent" in rule:
                self._config["selves"][key]["query_absent"] = rule["query_absent"]
        if "logins" in config and config["logins"] is not None:
            self._config["logins"] = {}
        for key, rule in (config.get("logins") or {}).items():
            if (not isinstance(rule, dict) or not isinstance(rule.get("user"), str)
                    or [isinstance(rule.get(name), str) and bool(rule.get(name)) for name in ("token", "cookie")].count(True) != 1
                    or any(name in rule and not isinstance(rule[name], str) for name in ("token", "cookie"))):
                raise ValueError(f"login rule for {key!r} needs a 'user' pointer and either a 'token' pointer "
                                 "or a session 'cookie' name")
            self.logins.append((*_route(key), LoginRule(rule.get("token"), rule["user"], rule.get("cookie"))))
            login_entry: dict[str, object] = {}
            for field_name in ("token", "cookie"):
                if rule.get(field_name):
                    login_entry[field_name] = rule[field_name]
            login_entry["user"] = rule["user"]
            self._config["logins"][key] = login_entry

    def to_dict(self) -> dict:
        """Return a JSON-serializable deep copy of the validated ownership configuration."""
        return copy.deepcopy(self._config)

    @staticmethod
    def _find(rules: list, method: str, path: str):
        return next((rule for verb, pattern, rule in rules if verb == method and pattern.match(path)), None)

    def owner_rule(self, method: str, path: str) -> OwnerRule | None:
        return self._find(self.owners, method.upper(), path)

    def login_rule(self, method: str, path: str) -> LoginRule | None:
        return self._find(self.logins, method.upper(), path)

    def self_rule(self, method: str, path: str) -> SelfRule | None:
        return self._find(self.selves, method.upper(), path)


def _body(event: dict) -> object:
    response = event.get("response")
    if not isinstance(response, dict) or response.get("logged") != "full":
        return None
    return response.get("content")


def _evidence(event: dict) -> dict | None:
    """The gateway's versioned safe-evidence extension (collector.gateway._evidence output), if the event has one."""
    value = event.get("evidence")
    return value if isinstance(value, dict) and value.get("schema") == EVIDENCE_SCHEMA else None


def response_owners(event: dict, rule: OwnerRule | None) -> tuple[list[str], str]:
    """Raw owner IDs of a collector event's 2xx JSON response, and a status from OWNER_STATUSES.

    With gateway evidence the body is already gone: the owners are the gateway's pseudonyms (same domain as the
    login user pseudonym, so they compare equal when and only when the raw IDs did). This process's own
    ownership configuration still decides whether the route counts at all.
    """
    if rule is None:
        return [], "not_configured"
    if not 200 <= event["status"] <= 299:
        return [], "no_success"
    if rule.query is not None:
        query = event.get("query")
        values = [value for key, value in parse_qsl(query.lstrip("?")) if key == rule.query] if isinstance(query, str) else []
        owner = _scalar(values[0]) if len(values) == 1 and not values[0].startswith("hmac:") else None
        if owner is None:
            return [], "no_owner"
        if rule.visibility and rule.public:
            # The reviewed public exception still applies when the owner comes from the query (#282 review).
            # Without a readable body it cannot be ruled out, so the owner is not claimed.
            body = _body(event)
            if not isinstance(body, dict):
                return [], "no_body"
            try:
                if _scalar(pointer_value(body, rule.visibility)) in rule.public:
                    return [], "public"
            except LookupError:
                pass
        return [owner], "ok"
    evidence = _evidence(event)
    if evidence is not None:
        owners = evidence["owners"]
        return list(owners["ids"]), owners["status"]
    body = _body(event)
    if not isinstance(body, (dict, list)):
        return [], "no_body"
    try:
        items = pointer_value(body, rule.items) if rule.items else [body]
    except LookupError:
        return [], "no_owner"
    if not isinstance(items, list):
        return [], "no_owner"
    owners, public = [], 0
    for item in items:
        if rule.visibility and rule.public:
            try:
                if _scalar(pointer_value(item, rule.visibility)) in rule.public:
                    public += 1
                    continue
            except LookupError:
                pass
        try:
            owner = _scalar(pointer_value(item, rule.owner))
        except LookupError:
            owner = None
        if owner is not None:
            owners.append(owner)
    if owners:
        return owners, "ok"
    return [], "public" if public else "no_owner"


def login_identity(event: dict, rule: LoginRule | None) -> tuple[str, str] | None:
    """(credential as the later requests' actor, raw user ID) from a successful login response, or None.

    The credential is the token fingerprint, or "name=fingerprint" of the session cookie the response set.
    """
    if rule is None or not 200 <= event["status"] <= 299:
        return None
    evidence = _evidence(event)
    if evidence is not None:  # gateway already linked token and user (pseudonyms, same domain as response owners)
        login = evidence["login"]
        if not login:
            return None
        if rule.cookie is not None:  # the credential is a session cookie: the actor the collector builds from that Cookie
            return f"{rule.cookie}={login['token']}", login["user"]
        return login["token"], login["user"]
    body = _body(event)
    if not isinstance(body, dict):
        return None
    try:
        user = _scalar(pointer_value(body, rule.user))
        if rule.cookie is not None:
            issued = (event.get("response") or {}).get("set_cookie") or {}
            value = issued.get(rule.cookie) if isinstance(issued, dict) else None
            if not isinstance(value, str) or not value.startswith("hmac:") or user is None:
                return None
            return f"{rule.cookie}={value}", user  # collector.gateway._actor of a request with that cookie
        token = pointer_value(body, rule.token)
    except LookupError:
        return None
    if not isinstance(token, str) or not token.startswith("hmac:") or user is None:
        return None  # "***" means the gateway had no key: not a usable fingerprint
    return token, user


def self_identity(event: dict, rule: SelfRule | None, evidence_config=ANY_CONFIG) -> tuple[str, str] | None:
    """(requester credential, user ID) from a reviewed 2xx self endpoint.

    A full-body event is interpreted locally. Gateway-derived evidence is used only when its
    configuration mark is explicitly accepted by the caller. Historical callers that do not
    provide an evidence policy therefore keep the identity unknown.
    """
    actor = event.get("actor")
    if rule is None or not isinstance(actor, str) or not actor or not 200 <= event["status"] <= 299:
        return None
    evidence = _evidence(event)
    if evidence is not None and event.get("response", {}).get("logged") == "derived":
        if evidence_config is ANY_CONFIG or other_evidence_config(event, evidence_config):
            return None
        identity = evidence.get("self")
        if not isinstance(identity, dict) or identity.get("credential") != actor:
            return None
        query_present = evidence.get("request", {}).get("query_present")
        if rule.query_absent and query_present is not False:
            return None
        return identity["credential"], identity["user"]
    if rule.query_absent and event.get("query") != "":
        return None
    body = _body(event)
    if not isinstance(body, dict):
        return None
    try:
        user = _scalar(pointer_value(body, rule.user))
    except LookupError:
        return None
    return (actor, user) if user is not None and not user.startswith("hmac:") else None


def mark_owners(events: list[dict], safe: list[dict], ownership: Ownership, pseudonym) -> None:
    """Add owners / owner_status / owner_is_other to each collector_events() row, in time order.

    `events` are the raw collector events (with bodies) and `safe` the projected rows, same order.
    A requester is linked to a user only by a login response seen before or at that request, so a
    row never uses information from later in the log.
    """
    identity: dict = {}  # pseudonymized token fingerprint -> pseudonymized user ID
    order = sorted(range(len(events)), key=lambda i: (stamp(events[i]["time"]), i))
    for i in order:
        event, row = events[i], safe[i]
        login = (login_identity(event, ownership.login_rule(event["method"], event["path"]))
                 or self_identity(event, ownership.self_rule(event["method"], event["path"])))
        if login is not None:
            identity[pseudonym(login[0])] = pseudonym(login[1])
        owners, status = response_owners(event, ownership.owner_rule(event["method"], event["path"]))
        row["owners"] = sorted({pseudonym(owner) for owner in owners})
        row["owner_status"] = status
        own = identity.get(row["actor"]) if row["actor"] else None
        if not row["owners"] or own is None:
            row["owner_is_other"] = MISSING
        else:
            row["owner_is_other"] = int(any(owner != own for owner in row["owners"]))
