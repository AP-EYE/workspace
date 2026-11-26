"""Path/query object-ID conflict flag (Cloudflare-inspired candidate; traffic signal, not a BOLA verdict).

Cloudflare API Shield BOLA vulnerability detection looks for the same object identifier in an
expected path parameter and an unexpected query parameter with a different value, in a response
below 400. Some applications legitimately let a same-named query parameter override the path ID, so
this only applies to routes an operator lists explicitly in ``path_query_routes.json`` (empty by
default) and the shipped rule ``path_query_object_conflict`` is disabled.

Only a derived tri-state flag leaves this module, computed while the raw event is still in hand:

    1      the response was < 400 and the query carries a *different* value for the named parameter
    0      checked on an opted-in route: no conflict (or the response was >= 400)
    -1     opted in but undecidable: query not captured, bad status, repeated or malformed or masked
           or numerically ambiguous value, path segments that cannot be aligned
    None   the route is not opted in (the event gets no field at all)

Raw path or query values are never returned, logged or stored. The parameter name must equal one
template variable name exactly (case-sensitive), never the generic ``id``.
"""
from __future__ import annotations

import json
import logging
import os
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import unquote_to_bytes

logger = logging.getLogger(__name__)

FIELD = "path_query_conflict"
DEFAULT_ROUTES = Path(__file__).with_name("path_query_routes.json")
ENVIRONMENT = "AP_EYE_PATH_QUERY_ROUTES"
MAX_ROUTES = 256
MAX_QUERY = 16384
MAX_VALUE = 128

_API_ID = re.compile(r"([A-Z]+) (/\S*)\Z")
_VARIABLE = re.compile(r"\{([^{}/]+)\}\Z")
_PARAM = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}\Z")
_BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,%d}\Z" % MAX_VALUE)
_NUMBER = re.compile(r"-?[0-9]{1,40}(?:[eE]-?[0-9]{1,4})?\Z|0[xX][0-9a-fA-F]{1,32}\Z|0[oO][0-7]{1,40}\Z|0[bB][01]{1,128}\Z")
_MASKED = re.compile(r"\*\*\*\Z|hmac:[0-9a-f]+\Z")


def validate_routes(document) -> dict[str, str]:
    """Return {api_id: query parameter name}; reject anything ambiguous instead of guessing."""
    if (not isinstance(document, dict) or set(document) != {"version", "routes"}
            or type(document["version"]) is not int or document["version"] != 1
            or not isinstance(document["routes"], list) or len(document["routes"]) > MAX_ROUTES):
        raise ValueError("invalid path/query routes document")
    table: dict[str, str] = {}
    for entry in document["routes"]:
        if (not isinstance(entry, dict) or set(entry) != {"api_id", "param"}
                or not isinstance(entry["api_id"], str) or not isinstance(entry["param"], str)):
            raise ValueError("invalid path/query route")
        api_id, param = entry["api_id"], entry["param"]
        match = _API_ID.match(api_id)
        if not match or not _PARAM.match(param) or param.lower() == "id" or api_id in table:
            raise ValueError("invalid path/query route")
        names = []
        for segment in match.group(2).split("/"):
            if "{" in segment or "}" in segment:
                variable = _VARIABLE.match(segment)
                if not variable or not segment.startswith("{"):
                    raise ValueError("a path variable must be a whole segment")
                names.append(variable.group(1))
        if names.count(param) != 1:
            raise ValueError("parameter must equal exactly one path variable name")
        table[api_id] = param
    return table


def load_routes(path: Path | str | None = None) -> dict[str, str]:
    """Read the opt-in routes. A missing file means none; an invalid one disables the candidate."""
    source = Path(path or os.environ.get(ENVIRONMENT) or DEFAULT_ROUTES)
    try:
        return validate_routes(json.loads(source.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("path/query routes file is invalid or unreadable; candidate stays off")
        return {}


def _decode(text: str, plus: bool) -> str | None:
    if _BAD_PERCENT.search(text):
        return None
    if plus:
        text = text.replace("+", " ")
    try:
        return unquote_to_bytes(text).decode("utf-8")
    except UnicodeDecodeError:
        return None


def _number(value: str):
    if not _NUMBER.match(value):
        return None
    try:
        return Decimal(int(value, 0)) if value[:2].lower() in ("0x", "0o", "0b") else Decimal(value)
    except (InvalidOperation, ValueError):
        return None


def _compare(path_value: str, query_value: str) -> int:
    """1 different identifier, 0 same, -1 cannot tell."""
    if not query_value or _MASKED.match(query_value):
        return -1
    if query_value == path_value:
        return 0
    if not (_TOKEN.match(query_value) and _TOKEN.match(path_value)):
        return -1  # whitespace, signs, dots, non-ASCII digits, double encoding ...
    if query_value.casefold() == path_value.casefold():
        return -1  # same token in a different case: UUID/hex ids are often case-insensitive
    left, right = _number(path_value), _number(query_value)
    if left is not None and right is not None and left == right:
        return -1  # 007 vs 7, 7e0, 0x7: equal numbers, different spelling
    return 1


def _occurrences(query: str, param: str) -> list[str | None]:
    """Decoded values of ``param`` in order; None marks an occurrence that cannot be read."""
    values: list[str | None] = []
    for piece in query.split("&"):
        if not piece:
            continue
        for part in piece.split(";") if ";" in piece else [piece]:
            key, separator, value = part.partition("=")
            name = _decode(key, True)
            if name is None or (";" in piece and name == param):
                values.append(None)  # undecodable name, or a separator some servers split on
                continue
            if name != param or (";" in piece):
                continue
            decoded = _decode(value, True) if separator else None
            values.append(decoded if decoded else None)
    return values


def conflict_flag(api_id: str, path, query, status, routes: dict[str, str]) -> int | None:
    """Tri-state flag for one request; None when ``api_id`` is not an opted-in route."""
    param = routes.get(api_id) if routes else None
    if param is None:
        return None
    if type(status) is not int or not 100 <= status <= 599:
        return -1
    if status >= 400:
        return 0  # a failed response never contributes
    if not isinstance(query, str) or len(query) > MAX_QUERY:
        return -1
    values = _occurrences(query, param)
    if not values:
        return 0
    if not isinstance(path, str):
        return -1
    template = api_id.split(" ", 1)[1].split("/")
    actual = path.split("/")
    if len(template) != len(actual):
        return -1
    path_value = _decode(actual[template.index("{%s}" % param)], False)
    if path_value is None or not path_value:
        return -1
    verdicts = {-1 if value is None else _compare(path_value, value) for value in values}
    return verdicts.pop() if len(verdicts) == 1 else -1


def event_flag(api_id: str, event: dict, routes: dict[str, str]) -> int | None:
    """The flag for a raw collector event (``path``, ``query``, ``status``); never keeps them."""
    return conflict_flag(api_id, event.get("path"), event.get("query"), event.get("status"), routes)
