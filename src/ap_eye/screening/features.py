"""Common, time-bounded features from collector events; absent data stays absent."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from bisect import bisect_left, insort
from collections import deque
from datetime import datetime, timedelta
from statistics import mean, median
from urllib.parse import parse_qsl

from ap_eye.analyzers.security_features import filter_event
from ap_eye.analyzers.path_query_conflict import FIELD as CONFLICT_FIELD, event_flag, load_routes
from ap_eye.inventory.traffic import normalize_path
from ap_eye.json_utils import json_digest
from ap_eye.measurements import MAX_BODY_BYTES, MAX_DURATION_MS, bounded_number, finite, parse_utc

VERSION = "screening-features/7"  # /7: object ID from a reviewed owner query key (#318)
# /6: real DROP membership, with unknowns preserved (#257)
# /4: #189 sequential object access (record_sequential flag)
# /3: #188 request origin (IP·UA fingerprints and kinds)
# /2: #174 names, 2xx-only response size, object sum, other errors
# Keys are always present; a value that cannot be computed is -1 (never null). All features are >= 0.
MISSING = -1
# Sequential object access (#189). Only a flag is kept per request, never the number or the step:
# record_sequential is 1 (looks like enumeration), 0 (does not) or -1 (cannot tell); no null (11/16).
# A new number looks like enumeration when it is +-SEQUENTIAL_STEP from the nearest number this actor
# asked for in the last LOOKBACK_SECONDS, or repeats the previous step (a stride of 2..STRIDE_LIMIT).
# Revisits (step 0) never count and leave the stride alone, so going back and forth between own
# objects does not count. Looking back a fixed time (not "since the batch started") gives the same flag
# however the log is split into batches, as long as a batch starts WARMUP_SECONDS before the windows it
# is used for (#191 review). That is twice the lookback, not once: a flag may reuse the stride of a
# request up to LOOKBACK_SECONDS earlier, and that request's own step looked back LOOKBACK_SECONDS
# further (#191 review, h34hg0). A window needs MIN_SEQUENTIAL_STEPS known flags, or the ratio is -1
# (one step 5 -> 6 must not read as 1.0). How many flags the ratio used is reported in the window's
# "support", not as a feature: a count that is 0 in every baseline window would make the numerical
# guard flag any later window with one step (#191 review follow-up).
STRIDE_LIMIT = 10
SEQUENTIAL_STEP = 1
LOOKBACK_SECONDS = 300
WARMUP_SECONDS = 2 * LOOKBACK_SECONDS
MIN_SEQUENTIAL_STEPS = 3
NUMERIC_ID = re.compile(r"\d{1,18}")
FEATURES = {
    "request_count": "requests/window",
    "requests_per_second": "requests/second",
    "distinct_object_count": "objects/window",
    "sequential_object_ratio": "fraction (new object number +-1 from one seen in 5 min, or a repeated stride)",
    "sequential_owner_count": "owners/window among sequential (enumeration-like) 2xx responses (#233)",
    "owner_other_ratio": "fraction of 2xx responses owned by someone other than the requester (#233)",
    "median_gap_seconds": "seconds",
    "min_gap_seconds": "seconds",
    "auth_failure_ratio": "fraction (401 or 403)",
    "not_found_ratio": "fraction (404)",
    "other_error_ratio": "fraction (4xx/5xx except 401, 403, 404)",
    "response_bytes_mean": "bytes/2xx response",
    "response_bytes_max": "bytes/2xx response (window maximum)",
    "response_bytes_sum": "bytes/window (2xx responses)",
    "request_bytes_mean": "bytes/request",
    "duration_ms_mean": "milliseconds/request",
    "response_object_sum": "objects/window (2xx JSON bodies)",
    "ip_distinct_count": "IP fingerprints/window",
    "ua_distinct_count": "User-Agent values/window (no User-Agent counts as one value)",
    "ua_automation_ratio": "fraction (tool or scanner User-Agent, or none)",
    "ip_reputation": "fraction of requests whose public IP is in Spamhaus DROP (not a safety score)",
}
# User-Agent kinds (#188). Every kind in collector.gateway.UA_KINDS must be in exactly one of these
# (OriginKindListTests). A kind in neither, such as "unknown", makes ua_automation_ratio -1, never 0.
# "other" (unclassified, e.g. company SDKs) is not automation on purpose: counting it would flag
# legitimate non-browser clients; the cost is missing scripts that set their own User-Agent.
AUTOMATION_UA = {"tool", "scanner", "none"}
NON_AUTOMATION_UA = {"browser", "app", "other"}


def stamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp must be a string")
    return parse_utc(value, missing_timezone="timestamp needs timezone")


def present(value) -> bool:
    """A real measurement: finite, not the -1 missing marker."""
    return finite(value) and value != MISSING


def fingerprint(value) -> str:
    return json_digest(value, ensure_ascii=True)


def response_object_count(event: dict) -> int | None:
    """Count objects in a fully logged JSON response body without copying the body (#174).

    A top-level array counts its items and a top-level object counts as one. Anything not
    fully logged (non-JSON, over the gateway limit, absent) is unknown, not zero. A gateway evidence extension
    (evidence.js) carries the count measured on the ORIGINAL body; it is never recomputed from anything sanitized.
    """
    evidence = event.get("evidence")
    if isinstance(evidence, dict) and evidence.get("schema") == "ap-eye.request-evidence/1":
        count = evidence.get("response", {}).get("objects")
        return count if type(count) is int and count >= 0 else None
    response = event.get("response")
    if not isinstance(response, dict) or response.get("logged") != "full":
        return None
    content = response.get("content")
    if isinstance(content, list):
        return len(content)
    return 1 if isinstance(content, dict) else None


def request_object_id(event: dict, path: str, query_key: str | None = None) -> str | None:
    """The raw ID of the object a request reads, for in-memory use only (callers pseudonymize or drop it).

    It is the API template's one path variable (`path` is the template, `event["path"]` the actual path).
    A template without a path variable may still name its object in the query: when a reviewed ownership rule
    takes the owner from a query key (`{"query": "username"}`, #281), that key's single value is the object ID
    too (#318), e.g. DVAPI `GET /api/getNote?username=` or VulnShop `GET /api/cart?user_id=`. Several path
    variables, a missing or repeated query key, or an empty value give no ID (None), never a guess.
    """
    segments, actual = path.split("/"), event["path"].split("/")
    variables = [i for i, segment in enumerate(segments) if re.fullmatch(r"\{[^{}]+\}", segment)]
    if variables:
        return actual[variables[0]] if len(variables) == 1 and len(segments) == len(actual) else None
    query = event.get("query")
    if query_key is None or not isinstance(query, str):
        return None
    values = [value for key, value in parse_qsl(query.lstrip("?")) if key == query_key]
    return values[0] if len(values) == 1 else None


def collector_events(events: list[dict], *, pseudonym_key: bytes, templates=(), ownership=None,
                     path_query_routes=None) -> list[dict]:
    """Project #70 collector events; never copy bodies, queries, headers, IP or UA.

    Response owners (#233): with an `ownership` configuration (ownership.Ownership or its dict form),
    each row gets `owners` (pseudonymized owner IDs, [] when unknown), `owner_status`, and
    `owner_is_other` (1/0/-1) from the login responses seen so far. Without one, the keys are still
    present: [], "not_configured", -1.

    IP and User-Agent arrive as gateway fingerprints (#188) and are pseudonymized again here,
    like the actor. Only their kinds (private/public, browser/tool/...) are copied as-is.

    `record_id` is the pseudonymized request_object_id(): the path variable, or the query key of a reviewed
    owner rule (#318) when the template has no path variable.

    Opted-in routes (`path_query_routes`, default: the analyzers/path_query_routes.json file) get one more
    derived key, `path_query_conflict` (1/0/-1, see analyzers/path_query_conflict.py). The raw query and
    path values are compared transiently and never copied; other routes get no such key.

    Anonymous requests have no stable per-user identity and are not silently
    combined into an authenticated user's baseline. Callers report them separately.
    """
    if not isinstance(pseudonym_key, bytes) or len(pseudonym_key) < 16:
        raise ValueError("pseudonym key needs at least 16 bytes")

    def pseudonym(value):
        return hmac.new(pseudonym_key, str(value).encode(), hashlib.sha256).hexdigest()

    from ap_eye.screening.ownership import Ownership, mark_owners  # ownership imports this module
    if not isinstance(ownership, Ownership):
        ownership = Ownership(ownership)
    routes = load_routes() if path_query_routes is None else path_query_routes
    safe, raw_ids = [], []
    for event in events:
        filtered = filter_event(event)
        stamp(event["time"])
        if type(event["status"]) is not int or not 100 <= event["status"] <= 599:
            raise ValueError("invalid collector status")
        path = normalize_path(event["path"], templates, event["method"])
        rule = ownership.owner_rule(event["method"], event["path"])
        object_id = request_object_id(event, path, rule.query if rule is not None else None)
        raw_ids.append(object_id)
        safe.append({"timestamp": event["time"], "api_id": f"{event['method']} {path}",
                     # Gateway-assigned random ID (#232): lets a per-request score point back to the
                     # request. Not derived from user data; "" when the log has none (no null).
                     "request_id": event.get("request_id") or "",
                     "actor": pseudonym(event["actor"]) if event.get("actor") else None,
                     "record_id": pseudonym(object_id) if object_id is not None else None,
                     "ip": pseudonym(event["client_ip"]) if event.get("client_ip") else "",
                     "ip_kind": event.get("client_ip_kind") or "unknown",
                     "ip_reputation": event.get("ip_reputation", {}),
                     "ua": pseudonym(event["user_agent"]) if event.get("user_agent") else "",
                     "ua_kind": event.get("user_agent_kind") or "unknown",
                     "status": event["status"],
                     "response_object_count": response_object_count(event),
                     **{key: filtered["features"][key] for key in
                        ("response_body_bytes", "request_body_bytes", "duration_ms")}})
        conflict = event_flag(f"{event['method']} {path}", event, routes)
        if conflict is not None:
            safe[-1][CONFLICT_FIELD] = conflict
    _sequential_flags(safe, raw_ids)
    mark_owners(events, safe, ownership, pseudonym)
    return safe


def _sequential_flags(safe: list[dict], raw_ids: list) -> None:
    """Add record_sequential (1, 0 or -1), per actor and API in time order (#189).

    The step is the object number minus the nearest number this actor asked for on this API in the
    last LOOKBACK_SECONDS (0 for a revisit). Using the nearest seen number rather than the previous
    request keeps enumeration visible when normal reads are interleaved (101, 5, 102, 7, 103) or when
    gaps are filled in random order. The flag is -1 when nothing was seen in the lookback, for
    non-numeric IDs (UUIDs) and for anonymous requests (no stable user to follow).
    Raw numbers, steps and the seen lists stay in memory inside this function; only the flag leaves.
    """
    recent: dict = {}   # key -> deque of (time, number) inside the lookback
    sorted_numbers: dict = {}  # key -> sorted list of those numbers (duplicates allowed)
    last_step: dict = {}  # key -> (time, step) of the latest non-zero step
    order = sorted(range(len(safe)), key=lambda i: (stamp(safe[i]["timestamp"]), i))
    for i in order:
        safe[i]["record_sequential"] = MISSING
        current = raw_ids[i]
        if current is None or not safe[i]["actor"] or not NUMERIC_ID.fullmatch(current):
            continue
        key, number, when = (safe[i]["actor"], safe[i]["api_id"]), int(current), stamp(safe[i]["timestamp"])
        window_start = when - timedelta(seconds=LOOKBACK_SECONDS)
        queue, numbers = recent.setdefault(key, deque()), sorted_numbers.setdefault(key, [])
        while queue and queue[0][0] <= window_start:  # forget what is older than the lookback
            numbers.pop(bisect_left(numbers, queue.popleft()[1]))
        if numbers:
            at = bisect_left(numbers, number)
            near = [numbers[j] for j in (at - 1, at) if 0 <= j < len(numbers)]
            diff = number - min(near, key=lambda value: (abs(number - value), value))  # tie: lower number
            previous = last_step.get(key)
            stride = previous[1] if previous and previous[0] > window_start else None
            safe[i]["record_sequential"] = int(abs(diff) == SEQUENTIAL_STEP or
                                               (SEQUENTIAL_STEP < abs(diff) <= STRIDE_LIMIT and diff == stride))
            if diff:  # a revisit keeps the stride that was in progress (#191 review)
                last_step[key] = (when, diff)
        queue.append((when, number))
        insort(numbers, number)


def sequential_flags(rows: list[dict], raw_ids: list) -> None:
    """record_sequential for rows outside collector_events, e.g. the operations path (#234).

    Same rule as collector_events. `rows` need timestamp, actor and api_id; `raw_ids` are the raw object
    IDs in the same order. Callers own the raw IDs and must not store them.
    """
    _sequential_flags(rows, raw_ids)


def window(events: list[dict], *, api_id: str, actor: str, start: str, seconds: int,
           coverage_start: str, coverage_end: str) -> dict:
    """Use half-open windows only inside an explicitly declared capture interval."""
    if type(seconds) is not int or not 1 <= seconds <= 86400:
        raise ValueError("invalid window duration")
    if not isinstance(actor, str) or not actor or not isinstance(api_id, str) or not api_id:
        raise ValueError("a stable actor and API are required")
    begin, earliest, latest = stamp(start), stamp(coverage_start), stamp(coverage_end)
    end = begin + timedelta(seconds=seconds)
    if earliest > begin or end > latest:
        raise ValueError("window is outside declared capture coverage")
    rows = []
    for event in events:
        if event.get("api_id") != api_id or event.get("actor") != actor:
            continue
        when = stamp(event["timestamp"])
        if begin <= when < end:
            status = event.get("status")
            if type(status) is not int or not 100 <= status <= 599:
                raise ValueError("invalid event status")
            rows.append((when, event))
    rows.sort(key=lambda pair: pair[0])
    count = len(rows)
    gaps = [(rows[i][0] - rows[i - 1][0]).total_seconds() for i in range(1, count)]
    ids = [event.get("record_id") for _, event in rows]
    values = {"request_count": count, "requests_per_second": count / seconds,
              "distinct_object_count": len(set(ids)) if count and all(v is not None for v in ids) else None,
              "median_gap_seconds": median(gaps) if gaps else None,
              "min_gap_seconds": min(gaps) if gaps else None,
              "auth_failure_ratio": sum(e["status"] in (401, 403) for _, e in rows) / count if count else None,
              "not_found_ratio": sum(e["status"] == 404 for _, e in rows) / count if count else None,
              "other_error_ratio": sum(e["status"] >= 400 and e["status"] not in (401, 403, 404)
                                       for _, e in rows) / count if count else None}
    reasons = {name: "needs_two_requests" if name in ("median_gap_seconds", "min_gap_seconds") else
               "incomplete_object_ids" if name == "distinct_object_count" and count else "empty_window"
               for name, value in values.items() if value is None}
    # Sequential object access (#189): share of requests that look like enumeration among those with a
    # known flag. Unlike sizes, unknown flags (-1) are skipped instead of failing the window: the first
    # request of every chain has none, and a ratio over known flags has no fixed bias. Too few known
    # flags make the ratio -1; the count itself is always reported in "support" (0 when none).
    known = [event["record_sequential"] for _, event in rows if event.get("record_sequential") in (0, 1)]
    support = {"sequential_object_ratio": len(known)}
    # Response owners (#233). Counts go to "support", not to the scored features (see #191).
    # Stage 1 (PR #191 review): how many owners do the enumeration-like requests touch? One owner
    # looks like reading one's own objects; several look like enumerating other users' objects.
    sequential_owned = [event for _, event in rows if event.get("record_sequential") == 1 and event.get("owners")]
    support["sequential_owner_count"] = len(sequential_owned)
    values["sequential_owner_count"] = (len({owner for event in sequential_owned for owner in event["owners"]})
                                        if sequential_owned else None)
    # No ownership rule for any request of the window (#318): say so instead of blaming the requests.
    unconfigured = bool(rows) and all(e.get("owner_status") == "not_configured" for _, e in rows)
    if values["sequential_owner_count"] is None:
        reasons["sequential_owner_count"] = ("empty_window" if not count else
                                             "not_computed" if not any("owners" in e for _, e in rows) else
                                             "not_configured" if unconfigured else "no_sequential_owner")
    # Stage 2: share of responses owned by someone other than the requester (login-linked identity).
    judged = [event["owner_is_other"] for _, event in rows if event.get("owner_is_other") in (0, 1)]
    support["owner_other_ratio"] = len(judged)
    values["owner_other_ratio"] = sum(judged) / len(judged) if judged else None
    if values["owner_other_ratio"] is None:
        reasons["owner_other_ratio"] = ("empty_window" if not count else
                                        "not_computed" if not any("owner_is_other" in e for _, e in rows) else
                                        "not_configured" if unconfigured else "no_owner_identity")
    values["sequential_object_ratio"] = sum(known) / len(known) if len(known) >= MIN_SEQUENTIAL_STEPS else None
    if values["sequential_object_ratio"] is None:
        # "not_computed": the events never went through collector_events (e.g. the operations path
        # before #234 computes the flag), which is not the same as "no numeric object IDs" (#191 review).
        computed = any("record_sequential" in event for _, event in rows)
        reasons["sequential_object_ratio"] = ("empty_window" if not count else "not_computed" if not computed else
                                              "no_numeric_object_steps" if not known else "too_few_object_steps")
    for source, target in (("request_body_bytes", "request_bytes_mean"), ("duration_ms", "duration_ms_mean")):
        observed = [event.get(source) for _, event in rows]
        maximum = MAX_DURATION_MS if source == "duration_ms" else MAX_BODY_BYTES
        valid = bool(observed) and all(bounded_number(v, maximum) is not None for v in observed)
        values[target] = mean(observed) if valid else None
        if not valid:
            reasons[target] = "not_collected_or_invalid" if count else "empty_window"
    # Response size and object features use 2xx responses only (#174): an error page's size is
    # not data the caller received. A window with requests but no 2xx response received nothing (0).
    # One unknown 2xx value makes the whole feature unknown: a partial maximum is only a lower bound.
    success = [event for _, event in rows if 200 <= event["status"] <= 299]
    sizes = [event.get("response_body_bytes") for event in success]
    objects = [event.get("response_object_count") for event in success]
    size_ok = all(bounded_number(v, MAX_BODY_BYTES) is not None for v in sizes)
    object_ok = all(type(v) is int and v >= 0 for v in objects)
    for name, compute, ok in (("response_bytes_mean", lambda: mean(sizes) if sizes else 0, size_ok),
                              ("response_bytes_max", lambda: max(sizes) if sizes else 0, size_ok),
                              ("response_bytes_sum", lambda: sum(sizes), size_ok),
                              ("response_object_sum", lambda: sum(objects), object_ok)):
        values[name] = compute() if count and ok else None
        if values[name] is None:
            reasons[name] = ("empty_window" if not count else
                             "object_count_unknown" if name == "response_object_sum" else "not_collected_or_invalid")
    # Request origin (#188). One request with unknown IP/UA makes the feature unknown, as above.
    # Unknown fingerprints are "" and unknown kinds "unknown" (no null). A request without a
    # User-Agent header is a known value (kind "none"), not missing data.
    origin = [(event.get("ip") or "", event.get("ua") or "", event.get("ua_kind") or "unknown") for _, event in rows]
    ips = [ip for ip, _, _ in origin]
    uas = [ua or ("none" if kind == "none" else "") for _, ua, kind in origin]
    kinds = [kind for _, _, kind in origin]
    classified = [kind in AUTOMATION_UA or kind in NON_AUTOMATION_UA for kind in kinds]
    for name, known, compute, reason in (
            ("ip_distinct_count", all(ips), lambda: len(set(ips)), "origin_not_collected"),
            ("ua_distinct_count", all(uas), lambda: len(set(uas)), "origin_not_collected"),
            # A kind outside both lists (an "unknown" from the collector, or a list out of sync) shows up
            # as its own reason instead of silently counting as non-automation (#190 review).
            ("ua_automation_ratio", all(classified), lambda: sum(kind in AUTOMATION_UA for kind in kinds) / count,
             "origin_not_collected" if any(not ip and not ua for ip, ua, _ in origin) else "origin_kind_unknown")):
        values[name] = compute() if count and known else None
        if values[name] is None:
            reasons[name] = "empty_window" if not count else reason
    from ap_eye.collector.ip_reputation import sanitize, summarize
    reputations = [sanitize(event.get('ip_reputation')) for _, event in rows]
    known = all(item['status'] in ('listed', 'not_listed') for item in reputations)
    values['ip_reputation'] = sum(item['listed'] for item in reputations) / count if count and known else None
    support['ip_reputation'] = summarize(reputations)
    if values['ip_reputation'] is None:
        reasons['ip_reputation'] = 'empty_window' if not count else 'reputation_unknown'
    values = {name: MISSING if value is None else value for name, value in values.items()}
    return {"feature_version": VERSION, "api_id": api_id, "actor": actor,
            "start": begin.isoformat(), "end": end.isoformat(), "seconds": seconds,
            "requests": count, "values": values, "missing": reasons, "support": support,
            "coverage_basis": "caller_declared_capture_interval"}


def validate_window(value: dict) -> None:
    if value.get("feature_version") != VERSION or set(value.get("values", {})) != set(FEATURES):
        raise ValueError("unsupported window feature schema")
    if stamp(value["end"]) - stamp(value["start"]) != timedelta(seconds=value["seconds"]):
        raise ValueError("window duration mismatch")
    for name, number in value["values"].items():
        if not finite(number) or (number < 0 and number != MISSING):
            raise ValueError("invalid window feature")
        if number == MISSING and not value.get("missing", {}).get(name):
            raise ValueError("missing feature requires a reason")


class Reference:
    """Freeze feature availability on past train/calibration windows, never evaluation."""
    def __init__(self, training: list[dict], calibration: list[dict]):
        if len(training) < 8 or len(calibration) < 4:
            raise ValueError("need at least eight training and four calibration windows")
        windows = [*training, *calibration]
        for index, item in enumerate(windows):
            validate_window(item)
            if item["requests"] < 1:
                raise ValueError("empty reference window")
            if (item["api_id"], item["actor"], item["seconds"]) != (
                    windows[0]["api_id"], windows[0]["actor"], windows[0]["seconds"]):
                raise ValueError("reference scope mismatch")
            if index and stamp(windows[index - 1]["end"]) > stamp(item["start"]):
                raise ValueError("reference windows overlap or are not chronological")
        # JSON round trip freezes callers' mutable lists; no model pickle is read.
        self.training = json.loads(json.dumps(training, allow_nan=False))
        self.calibration = json.loads(json.dumps(calibration, allow_nan=False))
        self.features = [name for name in FEATURES if all(present(w["values"][name]) for w in windows)]
        if len(self.features) < 2:
            raise ValueError("too few complete reference features")
        self.excluded = {name: "missing_in_reference" for name in FEATURES if name not in self.features}
        self.id = fingerprint(windows)

    def _vector(self, window: dict) -> list[float]:
        return [window["values"][name] for name in self.features]

    def _training_rows(self) -> list[list[float]]:
        return [self._vector(window) for window in self.training]

    def fit_rows(self) -> tuple[list[list[float]], list[list[float]]]:
        """Return separate training and held-out calibration rows in frame order."""
        return self._training_rows(), [self._vector(window) for window in self.calibration]

    def frame(self, observed: dict, *, case_id: str) -> dict:
        validate_window(observed)
        first, last = self.training[0], self.calibration[-1]
        if (observed["api_id"], observed["actor"], observed["seconds"]) != (
                first["api_id"], first["actor"], first["seconds"]):
            raise ValueError("observation scope mismatch")
        if stamp(observed["start"]) < stamp(last["end"]):
            raise ValueError("evaluation must be later than calibration")
        return {"api_id": observed["api_id"], "features": list(self.features),
                "baseline_windows": self._training_rows(),
                "observed_window": self._vector(observed),
                "case_id": case_id, "reference_id": self.id, "feature_version": VERSION,
                "reference_end": last["end"], "observed_start": observed["start"],
                "observed_end": observed["end"], "window_seconds": observed["seconds"],
                "missing": dict(observed["missing"]), "support": dict(observed.get("support", {})),
                "excluded_features": dict(self.excluded)}

    def check_frame(self, frame: dict) -> None:
        if (frame.get("reference_id") != self.id or frame.get("features") != self.features
                or frame.get("feature_version") != VERSION):
            raise ValueError("frame does not match fitted reference")
        if frame.get("baseline_windows") != self._training_rows():
            raise ValueError("baseline changed after fitting")
        if frame.get("api_id") != self.training[0]["api_id"] or stamp(frame["observed_start"]) < stamp(self.calibration[-1]["end"]):
            raise ValueError("frame scope or chronology mismatch")
        if len(frame.get("observed_window", [])) != len(self.features):
            raise ValueError("observation width mismatch")
