"""Query equality evidence. Keys belong to the server, never to target configs or reports."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
import re
from urllib.parse import unquote_plus


def observation_redactor(config, credential_redact):
    """Shared configured/ARTEX query protection for extracted scalar strings only."""
    protected = {value for api in config.apis for key, value in api.query
                 if value and key not in api.public_query_keys}

    def redact(value):
        # Do not apply query-value matching to independently configured context.
        if value in protected:
            return '[REDACTED]'
        query = value.partition('?')[2].split('#', 1)[0]
        decoded_query = unquote_plus(query)
        if query and any(secret in query or secret in decoded_query for secret in protected):
            return '[REDACTED]'
        return credential_redact(value)
    return redact


@dataclass(frozen=True)
class QueryKeys:
    active_id: str | None = None
    keys: tuple[tuple[str, bytes], ...] = field(default=(), repr=False)

    def __post_init__(self):
        if (type(self.keys) is not tuple or len(self.keys) > 16
                or any(type(pair) is not tuple or len(pair) != 2 for pair in self.keys)
                or any(not isinstance(k, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", k)
                       or type(v) is not bytes or len(v) != 32 for k, v in self.keys)
                or len({k for k, _ in self.keys}) != len(self.keys)
                or (self.active_id is not None and not isinstance(self.active_id, str))
                or (self.active_id is not None and self.active_id not in dict(self.keys))):
            raise ValueError("Invalid query evidence key configuration")

    @classmethod
    def from_environment(cls, environment=None):
        env = os.environ if environment is None else environment
        raw, active = env.get("AP_EYE_QUERY_EVIDENCE_KEYS"), env.get("AP_EYE_QUERY_EVIDENCE_ACTIVE")
        if raw is None and active is None:
            return cls()
        try:
            values = json.loads(raw)
            if not isinstance(values, dict) or not active:
                raise ValueError()
            if any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", v) for v in values.values()):
                raise ValueError()
            return cls(active, tuple((k, bytes.fromhex(v)) for k, v in values.items()))
        except (TypeError, ValueError):
            raise ValueError("Invalid query evidence key configuration") from None

    def proof(self, config, api, *, key_id=None):
        protected = [(k, v) for k, v in api.query if k not in api.public_query_keys]
        empty = {"state": "empty", "algorithm": "hmac-sha256", "key_id": None, "digest": None}
        if not protected:
            return empty
        chosen = self.active_id if key_id is None else key_id
        key = dict(self.keys).get(chosen)
        if key is None:
            return {**empty, "state": "unavailable"}
        # Preserve wire order, bind target/API/revision and public/protected classification.
        payload = ["ap-eye-query-evidence/1", chosen, config.base_url, config.target_revision,
                   api.key, api.api_id, list(api.query), sorted(api.public_query_keys)]
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        return {**empty, "state": "recorded", "key_id": chosen, "digest": hmac.new(key, raw, hashlib.sha256).hexdigest()}


def valid_query_proof(query, proof):
    if not isinstance(proof, dict) or set(proof) != {"state", "algorithm", "key_id", "digest"}:
        return False
    if proof["algorithm"] != "hmac-sha256":
        return False
    protected = any(v is None for _, v in query)
    if proof["state"] == "empty":
        return not protected and proof["key_id"] is None and proof["digest"] is None
    if proof["state"] == "unavailable":
        return protected and proof["key_id"] is None and proof["digest"] is None
    return (protected and proof["state"] == "recorded" and isinstance(proof["key_id"], str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", proof["key_id"]) is not None
            and isinstance(proof["digest"], str) and re.fullmatch(r"[0-9a-f]{64}", proof["digest"]) is not None)
