"""Secret-free configuration for approved local read-only targets."""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit


def identifier(value: object) -> str:
    """IDs are opaque strings or integers, never booleans or floats."""
    if type(value) not in (str, int) or not str(value) or len(str(value)) > 128:
        raise ValueError("Expected a string or integer identifier (1..128 characters)")
    return str(value)


def _text(value: object, label: str, pattern: str = r"[A-Za-z0-9_-]{1,80}") -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"Invalid {label}")
    return value


def _keys(data: object, required: set[str], optional: set[str], label: str) -> dict:
    if not isinstance(data, dict) or not required <= data.keys() or data.keys() - required - optional:
        raise ValueError(f"Invalid fields in {label}")
    return data


def _integer(value: object, minimum: int, maximum: int, label: str) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"Invalid {label}: expected {minimum}..{maximum}")
    return value


def _pointer(value: object) -> str:
    if not isinstance(value, str) or len(value) > 256 or (value and not value.startswith("/")):
        raise ValueError("Response selectors must be JSON Pointers (empty or starting with /)")
    if re.search(r"~(?![01])", value):
        raise ValueError("Invalid JSON Pointer escape")
    return value


@dataclass(frozen=True)
class Account:
    name: str
    principal: str
    auth_type: str
    auth_env: str
    role: str | None = None
    tenant_id: str | int | None = None
    groups: tuple[str | int, ...] | None = None
    assertion_ref: str | None = None


@dataclass(frozen=True)
class FactMapping:
    name: str
    pointer: str
    kind: str


def parse_fact_mappings(data: object) -> tuple[FactMapping, ...]:
    """Explicitly selected policy attributes, never a recursive response copy."""
    if not isinstance(data, dict) or len(data) > 16:
        raise ValueError("Configure at most 16 policy fact mappings")
    result = []
    for name, spec in data.items():
        _text(name, "fact name")
        _keys(spec, {"pointer", "kind"}, set(), "fact mapping")
        pointer = _pointer(spec["pointer"])
        if not pointer or spec["kind"] not in ("scalar", "identifier", "identifier_list"):
            raise ValueError("Fact mapping requires a field pointer and supported kind")
        result.append(FactMapping(name, pointer, spec["kind"]))
    return tuple(result)


def parse_presence_mappings(data: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(data, dict) or len(data) > 32:
        raise ValueError("Configure at most 32 response field presence mappings")
    return tuple((_text(name, "response field name"), _pointer(pointer)) for name, pointer in data.items())


@dataclass(frozen=True)
class Policy:
    owner: str
    visibility: str
    allowed_readers: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"owner": self.owner, "visibility": self.visibility,
                "allowed_readers": list(self.allowed_readers)}


@dataclass(frozen=True)
class ScanObject:
    object_id: str | int
    owner_account: str
    reader_accounts: tuple[str, ...]
    policy: Policy | None


@dataclass(frozen=True)
class API:
    key: str
    path: str
    query: tuple[tuple[str, str], ...]
    items_pointer: str
    id_pointer: str
    owner_pointer: str
    objects: tuple[ScanObject, ...]
    visibility_pointer: str | None = None
    facts: tuple[FactMapping, ...] = ()
    fields: tuple[tuple[str, str], ...] = ()
    object_type: str | None = None
    representation: str | None = None
    public_query_keys: tuple[str, ...] = ()

    @property
    def api_id(self) -> str:
        return f"GET {self.path}"

    def request_path(self, object_id: str | int) -> str:
        path = re.sub(r"\{[A-Za-z][A-Za-z0-9_]*\}", str(object_id), self.path)
        return path + ("?" + urlencode(self.query) if self.query else "")

    def evidence_fields(self) -> dict:
        """Display the exact approved collection scope before execution."""
        return {"items": self.items_pointer, "id": self.id_pointer, "owner": self.owner_pointer,
                "visibility": self.visibility_pointer,
                "facts": {f.name: {"pointer": f.pointer, "kind": f.kind} for f in self.facts},
                "fields": dict(self.fields)}


@dataclass(frozen=True)
class TargetConfig:
    name: str
    base_url: str
    host: str
    port: int
    https: bool
    max_requests: int
    timeout_seconds: int
    max_duration_seconds: int
    max_response_bytes: int
    accounts: tuple[Account, ...]
    apis: tuple[API, ...]
    target_revision: str | None = None

    request_interval_ms: int = 0

    @property
    def request_count(self) -> int:
        return sum(1 + len(obj.reader_accounts) for api in self.apis for obj in api.objects)

    def account(self, name: str) -> Account:
        return next(account for account in self.accounts if account.name == name)


def parse_config(data: dict) -> TargetConfig:
    """Validate the entire plan before resolving secrets or sending any request.

    #54 supports loopback test apps only. Numeric addresses (localhost is pinned
    to 127.0.0.1) avoid DNS changes and accidental production destinations.
    """
    _keys(data, {"version", "name", "base_url", "max_requests", "accounts", "apis"},
          {"timeout_seconds", "max_duration_seconds", "max_response_bytes", "request_interval_ms",
           "target_revision"}, "target")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported target configuration version")
    name = _text(data["name"], "target name")
    revision = data.get("target_revision")
    if revision is not None:
        revision = _text(revision, "target revision", r"[A-Za-z0-9_.:@/-]{1,128}")
    base_url = data["base_url"]
    if not isinstance(base_url, str) or re.search(r"[\s\\]", base_url):
        raise ValueError("Invalid base URL")
    url = urlsplit(base_url)
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.password is not None or url.path not in {"", "/"} or url.query or url.fragment):
        raise ValueError("Base URL must be an HTTP(S) origin without credentials, query or path")
    host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
    try:
        address = ipaddress.ip_address(host)
        if not address.is_loopback or (address.version == 6 and str(address) != "::1") or "%" in host:
            raise ValueError()
    except ValueError:
        raise ValueError("Only numeric loopback test targets or localhost are supported") from None
    port = url.port if url.port is not None else (443 if url.scheme == "https" else 80)
    _integer(port, 1, 65535, "port")
    max_requests = _integer(data["max_requests"], 1, 10000, "max_requests")
    timeout = _integer(data.get("timeout_seconds", 3), 1, 60, "timeout_seconds")
    duration = _integer(data.get("max_duration_seconds", 60), 1, 3600, "max_duration_seconds")
    max_bytes = _integer(data.get("max_response_bytes", 1048576), 128, 10485760, "max_response_bytes")
    if not isinstance(data["accounts"], list) or not 2 <= len(data["accounts"]) <= 20:
        raise ValueError("Configure 2..20 distinct authenticated test accounts")
    accounts = []
    for item in data["accounts"]:
        _keys(item, {"name", "principal", "auth"}, {"role", "tenant_id", "groups", "assertion_ref"}, "account")
        role = item.get("role")
        if role is not None:
            role = _text(role, "target account role")
        tenant_id = item.get("tenant_id")
        if tenant_id is not None:
            identifier(tenant_id)
        groups = item.get("groups")
        if groups is not None:
            if not isinstance(groups, list) or len(groups) > 128:
                raise ValueError("Account groups must be at most 128 identifiers")
            for group in groups:
                identifier(group)
        assertion_ref = item.get("assertion_ref")
        if assertion_ref is not None:
            assertion_ref = _text(assertion_ref, "operator assertion reference", r"[A-Za-z0-9_.:@/-]{1,128}")
        auth = _keys(item["auth"], {"type", "env"}, set(), "auth")
        if not isinstance(auth["type"], str) or auth["type"] not in {"bearer", "token", "cookie", "merchant_api_key"}:
            raise ValueError("Authentication type must be bearer, token, cookie or merchant_api_key")
        accounts.append(Account(_text(item["name"], "account name"), identifier(item["principal"]),
                                auth["type"], _text(auth["env"], "secret environment reference",
                                                      r"[A-Za-z_][A-Za-z0-9_]{0,127}"), role, tenant_id,
                                tuple(groups) if groups is not None else None, assertion_ref))
    if len({a.name for a in accounts}) != len(accounts) or len({a.principal for a in accounts}) != len(accounts):
        raise ValueError("Account names and principal IDs must be distinct")
    names = {a.name for a in accounts}
    if not isinstance(data["apis"], list) or not 1 <= len(data["apis"]) <= 100:
        raise ValueError("Configure 1..100 approved APIs")
    apis = []
    for item in data["apis"]:
        _keys(item, {"key", "method", "path", "response", "objects"}, {"query", "object_type", "representation", "public_query_keys"}, "API")
        object_type, representation = item.get("object_type"), item.get("representation")
        if object_type is not None:
            object_type = _text(object_type, "object type")
        if representation is not None:
            representation = _text(representation, "response representation")
        if item["method"] != "GET":
            raise ValueError("Only GET requests are supported")
        path = _text(item["path"], "API path", r"/[A-Za-z0-9_./{}~-]*")
        placeholders = re.findall(r"\{[A-Za-z][A-Za-z0-9_]*\}", path)
        plain_path = re.sub(r"\{[A-Za-z][A-Za-z0-9_]*\}", "", path)
        if (len(path) > 512 or any(p in {".", ".."} for p in path.split("/")) or "//" in path
                or len(placeholders) > 1 or re.search(r"[{}]", plain_path)):
            raise ValueError("API path permits one named object placeholder and no traversal")
        query = item.get("query", {})
        if not isinstance(query, dict) or len(query) > 20:
            raise ValueError("Query must be a fixed mapping of at most 20 parameters")
        for key, value in query.items():
            _text(key, "query parameter", r"[A-Za-z_][A-Za-z0-9_]{0,79}")
            if not isinstance(value, str) or len(value) > 512 or re.search(r"[\x00-\x1f\x7f]", value):
                raise ValueError("Invalid query value")
        public_keys = item.get("public_query_keys", [])
        if (not isinstance(public_keys, list) or any(not isinstance(k, str) or k not in query for k in public_keys)
                or len(set(public_keys)) != len(public_keys)):
            raise ValueError("Public query keys must be distinct configured query names")
        response = _keys(item["response"], {"id", "owner"}, {"items", "visibility", "facts", "fields"}, "response selectors")
        facts = parse_fact_mappings(response.get("facts", {}))
        fields = parse_presence_mappings(response.get("fields", {}))
        if not isinstance(item["objects"], list) or not 1 <= len(item["objects"]) <= 1000:
            raise ValueError("Configure 1..1000 objects per API")
        objects = []
        for obj in item["objects"]:
            _keys(obj, {"id", "owner_account", "reader_accounts"}, {"policy"}, "object")
            _text(identifier(obj["id"]), "object ID", r"[A-Za-z0-9_-]{1,128}")
            readers = obj["reader_accounts"]
            if (not isinstance(obj["owner_account"], str) or obj["owner_account"] not in names
                    or not isinstance(readers, list) or not readers
                    or any(not isinstance(r, str) or r not in names for r in readers)
                    or len(set(readers)) != len(readers) or obj["owner_account"] in readers):
                raise ValueError("Name an approved owner account and distinct reader accounts")
            policy = obj.get("policy")
            if policy is not None:
                _keys(policy, {"owner", "visibility", "allowed_readers"}, set(), "access policy")
                if not isinstance(policy["visibility"], str) or policy["visibility"] not in {"private", "shared", "public"}:
                    raise ValueError("Unknown policy visibility")
                if not isinstance(policy["allowed_readers"], list):
                    raise ValueError("Policy allowed_readers must be principal IDs")
                policy = Policy(identifier(policy["owner"]), policy["visibility"],
                                tuple(identifier(p) for p in policy["allowed_readers"]))
            objects.append(ScanObject(obj["id"], obj["owner_account"], tuple(readers), policy))
        if len({identifier(o.object_id) for o in objects}) != len(objects):
            raise ValueError("Duplicate object ID in API")
        apis.append(API(_text(item["key"], "API key"), path, tuple(query.items()),
                        _pointer(response.get("items", "")), _pointer(response["id"]),
                        _pointer(response["owner"]), tuple(objects),
                        _pointer(response["visibility"]) if "visibility" in response else None,
                        facts, fields, object_type, representation, tuple(public_keys)))
    if len({a.key for a in apis}) != len(apis):
        raise ValueError("Duplicate API key")
    config = TargetConfig(name, base_url.rstrip("/"), host, port, url.scheme == "https", max_requests,
                          timeout, duration, max_bytes, tuple(accounts), tuple(apis), target_revision=revision,
                          request_interval_ms=_integer(data.get("request_interval_ms", 0), 0, 60000, "request_interval_ms"))
    if config.request_count > config.max_requests:
        raise ValueError("Planned requests exceed max_requests")
    return config


def load_config(path: Path) -> TargetConfig:
    return parse_config(json.loads(path.read_text(encoding="utf-8-sig")))
