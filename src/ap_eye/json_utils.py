"""JSON helpers for persisted fingerprints and model responses."""
import hashlib
import json


def json_digest(value: object, *, ensure_ascii: bool) -> str:
    """Hash compact sorted JSON. Callers own signed-zero normalization and escaping."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=ensure_ascii, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class DuplicateJSONKey(ValueError):
    pass


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    """object_pairs_hook for rejecting duplicate keys at any nesting depth."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DuplicateJSONKey("duplicate JSON key")
    return result


def reject_constant(value: str) -> None:
    raise ValueError("non-JSON constant")
