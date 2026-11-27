"""Per-request features for first-stage screening (#232).

Window features (features.window) score a 5-minute window per actor and API. They cannot score a
single request: one read of another user's object leaves the gap features missing, a behaviour can
be split across two windows, and a high window score does not say which request caused it.

This module gives every request its own feature row, built only from that request and the same
actor's earlier requests on the same API in the last LOOKBACK_SECONDS. Nothing later than the
request is used, so a row can be computed when the request arrives (request-time features) or when
its response completes (response-time features); FEATURES says which.

Rules (#174, #188, #189 and the 11/16 feedback): keys are always present, a value that cannot be
computed is -1 with a reason (never null), raw object numbers, IPs, User-Agents and tokens are never
kept, and ownership is never inferred from a status code. These rows are first-stage screening
input, not an authorization verdict.
"""
from __future__ import annotations

from collections import Counter, deque
from datetime import timedelta

from ap_eye.screening.features import (AUTOMATION_UA, LOOKBACK_SECONDS, MISSING, NON_AUTOMATION_UA,
                                       WARMUP_SECONDS, finite, stamp)

VERSION = "request-features/2"  # /2: owner_is_other (#233)
# A batch must start this long before the first request it scores so that every row is the same
# however the log was split: history looks back LOOKBACK_SECONDS, and `sequential` comes from
# collector_events, which needs WARMUP_SECONDS (#191 review).
REQUEST_WARMUP_SECONDS = WARMUP_SECONDS
# name -> (when it is available, unit)
FEATURES = {
    "recent_requests": ("request", "earlier requests, same actor and API, last 300 s"),
    "recent_distinct_objects": ("request", "distinct object IDs among those"),
    "recent_denied": ("request", "401/403 responses among those"),
    "recent_not_found": ("request", "404 responses among those"),
    "seconds_since_previous": ("request", "seconds since the previous one of those"),
    "object_seen_before": ("request", "1 if this object was among those, else 0"),
    "sequential": ("request", "record_sequential from collector_events (#189): 1, 0"),
    "ua_automation": ("request", "1 if the User-Agent kind looks automated (#188), else 0"),
    "response_denied": ("response", "1 if this response is 401/403, else 0"),
    "response_not_found": ("response", "1 if this response is 404, else 0"),
    "response_bytes": ("response", "bytes of this 2xx response; 0 for non-2xx (nothing received)"),
    "response_objects": ("response", "objects in this 2xx JSON response; 0 for non-2xx"),
    "owner_is_other": ("response", "1 if this 2xx response is owned by someone other than the login-linked "
                                   "requester (#233), 0 if the requester's own"),
}
HISTORY = ("recent_requests", "recent_distinct_objects", "recent_denied", "recent_not_found",
           "seconds_since_previous", "object_seen_before")


def request_rows(events: list[dict]) -> list[dict]:
    """One feature row per collector_events() event, in the input order.

    `events` must come from features.collector_events (pseudonymized actor and object IDs). Rows of
    anonymous requests keep every key; history features are -1 because there is no stable user.
    """
    lookback = timedelta(seconds=LOOKBACK_SECONDS)
    history: dict = {}  # (actor, api_id) -> deque of earlier events inside the lookback
    objects: dict = {}  # (actor, api_id) -> Counter of record_id inside the lookback
    rows: list = [None] * len(events)
    order = sorted(range(len(events)), key=lambda i: (stamp(events[i]["timestamp"]), i))
    for i in order:
        event = events[i]
        when = stamp(event["timestamp"])
        values, missing = {}, {}
        actor, record_id = event.get("actor"), event.get("record_id")
        if actor:
            key = (actor, event["api_id"])
            past, seen = history.setdefault(key, deque()), objects.setdefault(key, Counter())
            while past and stamp(past[0]["timestamp"]) <= when - lookback:  # forget the old ones
                old = past.popleft().get("record_id")
                if old is not None:
                    seen[old] -= 1
                    if not seen[old]:
                        del seen[old]
            values["recent_requests"] = len(past)
            values["recent_distinct_objects"] = len(seen)
            values["recent_denied"] = sum(e["status"] in (401, 403) for e in past)
            values["recent_not_found"] = sum(e["status"] == 404 for e in past)
            if past:
                values["seconds_since_previous"] = (when - stamp(past[-1]["timestamp"])).total_seconds()
            else:
                values["seconds_since_previous"], missing["seconds_since_previous"] = MISSING, "no_recent_request"
            if record_id is None:
                values["object_seen_before"], missing["object_seen_before"] = MISSING, "no_object_id"
            else:
                values["object_seen_before"] = int(record_id in seen)
            past.append(event)
            if record_id is not None:
                seen[record_id] += 1
        else:
            for name in HISTORY:
                values[name], missing[name] = MISSING, "anonymous"
        flag = event.get("record_sequential", MISSING)
        values["sequential"] = flag if flag in (0, 1) else MISSING
        if values["sequential"] == MISSING:
            missing["sequential"] = "not_computed" if "record_sequential" not in event else "no_sequential_flag"
        kind = event.get("ua_kind") or "unknown"
        if kind in AUTOMATION_UA or kind in NON_AUTOMATION_UA:
            values["ua_automation"] = int(kind in AUTOMATION_UA)
        else:
            values["ua_automation"], missing["ua_automation"] = MISSING, "origin_kind_unknown"
        status = event["status"]
        values["response_denied"] = int(status in (401, 403))
        values["response_not_found"] = int(status == 404)
        success = 200 <= status <= 299
        for name, source, ok in (("response_bytes", "response_body_bytes",
                                  lambda v: finite(v) and 0 <= v <= 1_000_000_000),
                                 ("response_objects", "response_object_count", lambda v: type(v) is int and v >= 0)):
            value = event.get(source)
            if not success:
                values[name] = 0  # an error page is not data the caller received (#174)
            elif ok(value):
                values[name] = value
            else:
                values[name], missing[name] = MISSING, "not_collected_or_invalid"
        # #233: one read of another user's object is the read-BOLA case, and this row can say so on its own
        # (a window needs the gap features too). Taken from collector_events, never inferred from the status.
        other = event.get("owner_is_other", MISSING)
        values["owner_is_other"] = other if other in (0, 1) else MISSING
        if values["owner_is_other"] == MISSING:
            status_reason = event.get("owner_status")
            missing["owner_is_other"] = ("not_computed" if "owner_is_other" not in event
                                         else status_reason if status_reason and status_reason != "ok"
                                         else "anonymous" if not actor else "requester_not_linked")
        rows[i] = {"feature_version": VERSION, "request_id": event.get("request_id") or "",
                   "timestamp": event["timestamp"], "api_id": event["api_id"], "actor": actor or "",
                   "values": {name: values[name] for name in FEATURES}, "missing": missing}
    return rows


def validate_row(row: dict) -> None:
    """Every key present, every value a finite number >= 0 or -1 with a reason, never null."""
    if row.get("feature_version") != VERSION or list(row.get("values", {})) != list(FEATURES):
        raise ValueError("unsupported request feature schema")
    for name, value in row["values"].items():
        if not finite(value) or (value < 0 and value != MISSING):
            raise ValueError(f"invalid request feature {name}")
        if value == MISSING and not row.get("missing", {}).get(name):
            raise ValueError("missing request feature requires a reason")
    if any(row.get(key) is None for key in ("request_id", "timestamp", "api_id", "actor")):
        raise ValueError("request feature row keys must not be null")
