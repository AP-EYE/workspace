"""#295 prefix previews for password fields, shared by collection and session summaries."""
from __future__ import annotations

import os
import re
from urllib.parse import parse_qsl

PREFIX_FIELD = re.compile(r"(password|passwd|pwd|secret)$")
MAX_MASKED_FIELDS = 8
MAX_MASKED_DEPTH = 8
MAX_MASKED_PATH = 256
STAGE2_PREFIX_PREVIEWS_ENV = "AP_EYE_STAGE2_PREFIX_PREVIEWS"


def stage2_prefix_previews_enabled() -> bool:
    return os.environ.get(STAGE2_PREFIX_PREVIEWS_ENV) == "1"


def prepare_prefix_previews(session: dict, *, include_masked: bool) -> dict:
    """Apply today's preview format or remove previews from a stored session snapshot."""
    events = []
    for event in session["events"]:
        clean = dict(event)
        if not include_masked:
            clean.pop("masked_omitted", None)
        for side in ("req", "resp"):
            part = clean.get(side)
            if isinstance(part, dict) and ("masked" in part or "masked_truncated" in part):
                remaining = {key: value for key, value in part.items() if key not in ("masked", "masked_truncated")}
                if include_masked:
                    remaining.update(sanitize_previews(part))
                if remaining:
                    clean[side] = remaining
                else:
                    del clean[side]
        events.append(clean)
    return {**session, "events": events}


def prefix_field(name: str) -> bool:
    return bool(PREFIX_FIELD.search(name.lower().replace("-", "").replace("_", "")))


def mask_prefix(value) -> str:
    """Idempotent for gateway previews and legacy ***. Count Unicode code points like log.js."""
    if not isinstance(value, str):
        return "***"
    if not value:
        return ""
    # JSON may contain an unpaired surrogate. Never forward it to UTF-8 summary serialization.
    valid = not any(0xD800 <= ord(char) <= 0xDFFF or ord(char) == 0xFFFD for char in value)
    return value[:3] + "***" if len(value) > 3 and valid else "***"


def masked_headers(headers: dict) -> dict:
    return {name: mask_prefix(value) for name, value in headers.items()
            if isinstance(name, str) and prefix_field(name)}


def sanitize_previews(part: dict) -> dict:
    """Re-validate the evidence gateway's optional previews; never trust extra keys or raw values."""
    source = part.get("masked", {})
    if not isinstance(source, dict):
        return {}
    found = {}
    truncated = part.get("masked_truncated") is True
    for path, value in source.items():
        if not isinstance(path, str) or not re.match(r"^/(headers|body|query)/", path):
            continue
        leaf = path.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")
        if not prefix_field(leaf):
            continue
        if len(found) >= MAX_MASKED_FIELDS or len(path) > MAX_MASKED_PATH:
            truncated = True
            continue
        found[path] = mask_prefix(value)
    result = {"masked": found} if found else {}
    if truncated:
        result["masked_truncated"] = True
    return result


def summarize_masked(part: dict, query: str = "") -> dict:
    """Bounded previews with JSON-pointer paths; no full body or unrelated header is copied."""
    checked = sanitize_previews(part)
    found = checked.get("masked", {})
    truncated = checked.get("masked_truncated", False)

    def add(path, value):
        nonlocal truncated
        if len(found) >= MAX_MASKED_FIELDS or len(path) > MAX_MASKED_PATH:
            truncated = True
            return
        found[path] = mask_prefix(value)

    def walk(node, path, depth):
        nonlocal truncated
        if depth > MAX_MASKED_DEPTH:
            truncated = True
            return
        if isinstance(node, dict):
            for name, value in node.items():
                if not isinstance(name, str):
                    continue
                child = path + "/" + name.replace("~", "~0").replace("/", "~1")
                if prefix_field(name):
                    add(child, value)
                elif isinstance(value, (dict, list)):
                    walk(value, child, depth + 1)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, path + f"/{index}", depth + 1)

    walk(part.get("masked_headers", {}), "/headers", 0)
    content = part.get("content")
    if part.get("logged") == "full":
        if isinstance(content, str) and "x-www-form-urlencoded" in (part.get("content_type") or "").lower():
            for index, (name, value) in enumerate(parse_qsl(content, keep_blank_values=True)):
                walk({name: value}, f"/body/{index}", 0)
        else:
            walk(content, "/body", 0)
    for index, (name, value) in enumerate(parse_qsl(query, keep_blank_values=True)):
        walk({name: value}, f"/query/{index}", 0)
    result = {"masked": found} if found else {}
    if truncated:
        result["masked_truncated"] = True
    return result
