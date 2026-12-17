"""Validation shared by event collection, feature extraction and analysis."""
from datetime import datetime, timezone
from math import isfinite

MAX_BODY_BYTES = 1_000_000_000
MAX_DURATION_MS = 86_400_000
MAX_QUERY_PARAMS = 100_000
MAX_RESPONSE_OBJECTS = 1_000_000


def parse_utc(value: str, *, missing_timezone: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.utcoffset() is None:
        raise ValueError(missing_timezone)
    return moment.astimezone(timezone.utc)


def finite(value: object) -> bool:
    """Accept only numeric JSON values, excluding booleans and non-finite floats."""
    return type(value) in (int, float) and isfinite(value)


def bounded_count(value: object, maximum: int) -> int | None:
    """Counts must be integers, even when a float would have the same value."""
    return value if type(value) is int and 0 <= value <= maximum else None


def bounded_number(value: object, maximum: float) -> int | float | None:
    return value if finite(value) and 0 <= value <= maximum else None
