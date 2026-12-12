"""Per-request rule prefilter before ML/Jev/LLM (#312, from #304 prefilter).

A request is dropped when it cannot be a read BOLA, using only observable facts:

0. `not_read`: not a GET (research scope is read BOLA; #304 measured GET requests only).
1. `non_2xx`: the server did not return success.
2. `public_or_self`: a reviewed list says anyone may read this path (`public`), the server always scopes it
   to the caller (`self`), or a reviewed conditional-self path has a confirmed owner match
   (`self_if_owner_matches` with `owner_is_other == 0`).
3. `no_object_data`: the full response body has no object data (only status/message/empty lists),
   unless the path is in `admin` (function-level, judged elsewhere).

Configuration (reviewed JSON; paths are full-match regexes, any method):

    {"public": ["/api/products(/.*)?"], "self": ["/api/profile"],
     "self_if_owner_matches": ["/api/cart"], "admin": ["/api/admin/.+"]}

Conditional-self paths fail closed: a missing, invalid, or non-matching ownership result keeps the request for
the next stage. The caller supplies `owner_is_other` from the same causal ownership derivation used by stage 1.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import unquote

STAGES = ("not_read", "non_2xx", "public_or_self", "no_object_data")
NOT_DATA = ("status", "message", "error", "details", "count", "total")


def has_data(value: object) -> bool:
    """True when the response carries object data, not only status/message/empty lists."""
    if isinstance(value, dict):
        return any(has_data(item) for key, item in value.items() if key not in NOT_DATA)
    if isinstance(value, list):
        return any(has_data(item) for item in value)
    return value not in (None, "", 0, False)


class Prefilter:
    def __init__(self, config: dict | None = None):
        config = config or {}
        self.lists = {}
        for name in ("public", "self", "self_if_owner_matches", "admin"):
            patterns = config.get(name) or []
            if not isinstance(patterns, list) or not all(isinstance(p, str) and p for p in patterns):
                raise ValueError(f"prefilter {name!r} must be a list of path regexes")
            self.lists[name] = [re.compile(p) for p in patterns]

    def _match(self, name: str, path: str) -> bool:
        return any(p.fullmatch(path) for p in self.lists[name])

    def drop_reason(self, event: dict, *, owner_is_other: object = None) -> str | None:
        """First rule that drops a collector event, or None when it goes on to the next stage."""
        if event.get("method", "GET") != "GET":
            return "not_read"
        if not 200 <= event["status"] <= 299:
            return "non_2xx"
        path = unquote(event["path"])
        unconditional = self._match("public", path) or self._match("self", path)
        confirmed_self = (self._match("self_if_owner_matches", path)
                          and type(owner_is_other) is int and owner_is_other == 0)
        if unconditional or confirmed_self:
            return "public_or_self"
        response = event.get("response") or {}
        if response.get("logged") == "full" and not self._match("admin", path) and not has_data(response.get("content")):
            return "no_object_data"
        return None


def load_prefilter_from_env() -> Prefilter | None:
    """Reviewed list from AP_EYE_PREFILTER (a JSON file path); None when unset (prefilter off)."""
    path = os.environ.get("AP_EYE_PREFILTER", "").strip()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
        if not isinstance(config, dict):
            raise ValueError("prefilter config must be an object")
        return Prefilter(config)
    except (OSError, ValueError, TypeError, re.error) as error:
        raise ValueError("invalid reviewed prefilter configuration") from error
