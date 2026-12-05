"""Per-request ML sample, owner-aware contract ``ap-eye.ml-request-features/2`` (one HTTP request = one sample).

Unit of the ML screening is ONE completed HTTP request for one canonical ``METHOD /templated/path``. The rule
engine still evaluates completed 300 s actor x API windows; only a window the rules cleared has its requests
scored here, one by one. Response-derived features make this *post-response screening*, never a pre-response
authorization control.

Persisted ``feature_order`` (every key always present, unknown = ``-1``, never ``null``)::

    1 response_bytes         original response body byte count (any status; not the redacted-body length)
    2 response_object_count  fully captured JSON: top-level array length, object = 1
    3 status_class           HTTP status hundreds digit (1xx -> 1 ... 5xx -> 5)
    4 duration_ms            gateway-measured elapsed time
    5 request_bytes          original request body byte count
    6 query_param_count      non-empty ``&`` components of the query; repeated names count separately; none = 0
    7 record_sequential      actor x API causal enumeration flag 1/0/-1 (screening.features, #189)
    8 owner_is_other         response owner differs from the login-linked requester 1/0/-1 (screening.ownership)

Estimator input (``ESTIMATOR_FEATURES``, 16-dim) = the eight values with ``-1`` replaced by 0, THEN eight
``<feature>_was_missing`` indicators (1 iff the persisted value was ``-1``) in the SAME order. This is explicit
imputation plus indicators, never "missing as an observed zero". Training and serving use the one ``request_row``.

Honesty notes (do not hide):
* ``owner_is_other`` is close to isomorphic to the BOLA label where ownership is configured and linked; a score
  that fires on it is the ownership rule re-expressed as a feature, not learned behaviour. Unknown ownership
  (-1) is NEVER "other" (1). A non-anomalous score with unknown ownership means *no ML signal*, not "verified".
* actor/owner/record ids, tokens, paths, timestamps and request ids are never model inputs; the projection keeps
  them (hashed) as grouping/provenance metadata only.
* Mandatory acquisition fields (response_bytes, status_class, duration_ms, request_bytes, query_param_count)
  that are missing make a request unscorable (held). response_object_count / record_sequential / owner_is_other
  may be -1: they are scored with their indicator.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter

from .security_features import _bounded_number

REQUEST_FEATURE_SCHEMA = 'ap-eye.ml-request-features/2'
LEGACY_REQUEST_FEATURE_SCHEMA = 'ap-eye.ml-request-features/1'  # 4-feature contract: rejected (fail closed)
# Owner-OUT ablations are experiments, never the production slot; they carry their own schema id.
ABLATION_FEATURE_SCHEMA = 'ap-eye.ml-request-features/2-ablation'
# #214 (12/4): a bundle may declare ANY ordered subset of KNOWN_FEATURES (count/order free), as long as
# every base name it uses is a registered, well-defined feature -- never an opaque/undefined name. This is
# NOT "arbitrary features": a name with no entry in KNOWN_FEATURES has no definition of how to compute it
# from a request and can never be scored, uploaded-and-activated or not.
VARIABLE_REQUEST_FEATURE_SCHEMA = 'ap-eye.ml-request-features/variable-1'
REQUEST_UNIT = 'request'
MISSING = -1

REQUEST_FEATURES = ('response_bytes', 'response_object_count', 'status_class', 'duration_ms', 'request_bytes',
                    'query_param_count', 'record_sequential', 'owner_is_other')
MISSING_SUFFIX = '_was_missing'
ESTIMATOR_FEATURES = REQUEST_FEATURES + tuple(name + MISSING_SUFFIX for name in REQUEST_FEATURES)
MANDATORY_FEATURES = ('response_bytes', 'status_class', 'duration_ms', 'request_bytes', 'query_param_count')
PROJECTION_FIELDS = ('request_key', 'timestamp', 'api_id', 'actor', 'features')
# Inclusive bounds per feature for a MEASURED value (-1 = missing is separate); never clamp, never zero-fill.
FEATURE_BOUNDS = {'response_bytes': (0, 1_000_000_000), 'response_object_count': (0, 1_000_000),
                  'status_class': (1, 5), 'duration_ms': (0, 86_400_000), 'request_bytes': (0, 1_000_000_000),
                  'query_param_count': (0, 100_000), 'record_sequential': (0, 1), 'owner_is_other': (0, 1)}
_BINARY = ('record_sequential', 'owner_is_other')
_INTEGER = ('response_object_count', 'status_class', 'query_param_count', 'record_sequential', 'owner_is_other')

# #214 (12/4): one named feature NOT in the fixed /2 contract, added only so a variable-schema bundle has a
# genuinely new (not just a subset of the 8) feature to reference. "Distinct record ids this actor requested
# on this API in the preceding LOOKBACK window, not counting the current request." Computed batch-locally in
# ``project_requests`` (see its docstring for the honest undercount caveat on small/frequent batches).
UNIQUE_TARGETS_RECENT_LOOKBACK_SECONDS = 300
EXTRA_FEATURES = ('unique_targets_recent',)
EXTRA_BOUNDS = {'unique_targets_recent': (0, 100_000)}
EXTRA_INTEGER = ('unique_targets_recent',)

# The full registry a variable-schema bundle may draw its ordered feature list from: name -> (low, high).
# A name absent here has no defined computation and can never be scored; this is what "variable feature
# count" means in this codebase (any subset/order of KNOWN, computable features -- never opaque new names).
KNOWN_FEATURES = {**FEATURE_BOUNDS, **EXTRA_BOUNDS}
KNOWN_BINARY = set(_BINARY)
KNOWN_INTEGER = set(_INTEGER) | set(EXTRA_INTEGER)


def query_param_count(query: object) -> int | None:
    """Non-empty ``&``-separated components of a raw query string (names are never kept); ``None`` if unknown."""
    if not isinstance(query, str):
        return None
    return sum(1 for part in query.split('&') if part)


def _count(value: object, maximum: int) -> int | None:
    """A measured non-negative integer count, or ``None`` (bools, floats, negatives, over-range are not counts)."""
    return value if type(value) is int and 0 <= value <= maximum else None


def safe_features(event: dict, *, record_sequential: object = MISSING, owner_is_other: object = MISSING) -> dict:
    """The eight persisted features of one raw collector event; absent/invalid measurements stay ``-1``.

    ``record_sequential`` / ``owner_is_other`` come from the shared stateful derivation (they need request history
    and login evidence that one event does not carry); anything but 0/1 stays -1.
    """
    evidence = event.get('evidence') if isinstance(event.get('evidence'), dict) else None
    request, response = event.get('request'), event.get('response')
    request = request if isinstance(request, dict) else {}
    response = response if isinstance(response, dict) else {}
    params = query_param_count(event.get('query'))
    if evidence is not None:  # explicit versioned gateway extension: the only source of body-derived counts
        evidence_response = evidence.get('response') if isinstance(evidence.get('response'), dict) else {}
        evidence_request = evidence.get('request') if isinstance(evidence.get('request'), dict) else {}
        response_object = _count(evidence_response.get('objects'), 1_000_000)
        if params is None:
            params = _count(evidence_request.get('query_params'), 100_000)
    else:
        content = response.get('content') if response.get('logged') == 'full' else None
        response_object = len(content) if isinstance(content, list) else 1 if isinstance(content, dict) else None
    if params is None and event.get('query_present') is False:
        params = 0  # gateway observed "no query string"; an unmeasured count is NOT zero
    status = event.get('status')
    values = {
        'response_bytes': _bounded_number(response.get('bytes'), 1_000_000_000),
        'response_object_count': response_object,
        'status_class': status // 100 if type(status) is int and 100 <= status <= 599 else None,
        'duration_ms': _bounded_number(event.get('duration_ms'), 86_400_000),
        'request_bytes': _bounded_number(request.get('bytes'), 1_000_000_000),
        'query_param_count': params,
        'record_sequential': record_sequential if type(record_sequential) is int and record_sequential in (0, 1) else None,
        'owner_is_other': owner_is_other if type(owner_is_other) is int and owner_is_other in (0, 1) else None,
    }
    return {name: MISSING if values[name] is None else values[name] for name in REQUEST_FEATURES}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:32]


def _unique_targets_recent(drafts: list[dict], record_ids: list) -> list[int]:
    """Batch-local 'distinct record ids this actor requested on this api_id in the preceding
    LOOKBACK window' (not counting the current request), one value per draft in input order.

    Honest caveat: this is computed ONLY from ``drafts`` (one call's own batch), not the actor's
    full history. A caller that re-invokes ``project_requests`` on small/frequent batches will
    UNDERCOUNT (a target seen in an earlier call's batch is invisible to a later call's window) --
    unlike ``record_sequential``/``owner_is_other``, this feature has no cross-call state yet.
    -1 (missing) when the record id itself is unusable (unlike the others, 0 is a valid, real count:
    "no other target seen yet" is a real answer, not an unknown).
    """
    from datetime import timedelta
    from ap_eye.screening.features import stamp
    order = sorted(range(len(drafts)), key=lambda i: stamp(drafts[i]['timestamp']))
    out = [MISSING] * len(drafts)
    recent: dict = {}
    counts: dict = {}
    for i in order:
        draft, record_id = drafts[i], record_ids[i]
        key = (draft['actor'], draft['api_id'])
        if record_id is None or not draft['actor'] or not draft['api_id']:
            out[i] = MISSING
            continue
        when = stamp(draft['timestamp'])
        window_start = when - timedelta(seconds=UNIQUE_TARGETS_RECENT_LOOKBACK_SECONDS)
        queue = recent.setdefault(key, [])
        seen = counts.setdefault(key, {})
        while queue and queue[0][0] <= window_start:
            _, old = queue.pop(0)
            seen[old] -= 1
            if seen[old] == 0:
                del seen[old]
        out[i] = len(seen)  # BEFORE adding the current request
        queue.append((when, record_id))
        seen[record_id] = seen.get(record_id, 0) + 1
    return out


def project_requests(items: list[dict]) -> list[dict]:
    """``items``: dicts with ``event`` (raw collector event), ``api_id``, pseudonymous ``actor``, the derived
    ``record_sequential`` / ``owner_is_other`` flags (default -1: unknown) and optional ``record_id``.

    Returns one projection per request, in input order. Keys never collapse: a request id seen twice
    or an id-less duplicate gets a distinct ``#n`` suffix, so duplicates stay separate samples.
    """
    drafts = []
    for item in items:
        event = item['event']
        request_id = event.get('request_id')
        drafts.append({'rid': _hash('rid:' + request_id) if isinstance(request_id, str) and request_id else None,
                       'timestamp': event['time'], 'api_id': item['api_id'], 'actor': item['actor'],
                       'features': safe_features(event, record_sequential=item.get('record_sequential', MISSING),
                                                 owner_is_other=item.get('owner_is_other', MISSING))})
    # #214 (12/4): an EXTRA feature outside the fixed 8, merged in as a 9th key. The fixed /2 contract's
    # unscorable_reason()/persisted_row() only ever read the original 8 names, so this extra key is
    # invisible to (and cannot break) the committed production model.
    extra_values = _unique_targets_recent(drafts, [item.get('record_id') for item in items])
    for draft, value in zip(drafts, extra_values):
        draft['features'] = {**draft['features'], 'unique_targets_recent': value}
    seen = Counter()
    out = []
    for draft in drafts:
        base = draft['rid']
        if base is None:
            # Batch-local counts change when the same id-less event is projected with
            # different neighbors. Keep them out of its stable fallback identity.
            identity_features = {name: draft['features'][name] for name in REQUEST_FEATURES}
            body = {key: draft[key] for key in ('timestamp', 'api_id', 'actor')}
            body['features'] = identity_features
            base = 'anon:' + _hash(json.dumps(body, sort_keys=True, separators=(',', ':')))
        n = seen[base]
        seen[base] += 1
        out.append({'request_key': base if n == 0 else f'{base}#{n}', 'timestamp': draft['timestamp'],
                    'api_id': draft['api_id'], 'actor': draft['actor'], 'features': draft['features']})
    return out


def unscorable_reason(features: object) -> str | None:
    """Why a persisted feature dict cannot be scored, or ``None``. Reasons are fixed words (no values).

    The fixed /2 contract tolerates exactly one kind of extra key: ``EXTRA_FEATURES`` (registered,
    known features outside the 8, e.g. ``unique_targets_recent``) that a variable-schema bundle may
    use. Any OTHER extra/unknown key still holds the request (never silently ignored)."""
    if not isinstance(features, dict) or set(features) - set(REQUEST_FEATURES) - set(EXTRA_FEATURES) \
            or not set(REQUEST_FEATURES) <= set(features):
        return 'invalid_feature'  # wrong/missing schema keys, or an extra key that could smuggle an identifier
    for name in REQUEST_FEATURES:
        value = features[name]
        if type(value) not in (int, float) or not math.isfinite(value):
            return 'invalid_feature'  # null, bool, str, NaN, Inf
        if value == MISSING:
            continue
        low, high = FEATURE_BOUNDS[name]
        if not low <= value <= high or ((name in _BINARY or name in _INTEGER) and value != int(value)):
            return 'invalid_feature'
    if any(features[name] == MISSING for name in MANDATORY_FEATURES):
        return 'missing_feature'
    return None


def persisted_row(features: object) -> list[float] | None:
    """The 8 persisted values in ``REQUEST_FEATURES`` order (unknown = -1), or ``None`` if invalid/unscorable."""
    if unscorable_reason(features) is not None:
        return None
    return [float(features[name]) for name in REQUEST_FEATURES]


def expand_row(persisted: list[float]) -> list[float]:
    """Persisted order -> estimator order: missing -> 0 for the 8 values, then the 8 ``_was_missing`` indicators."""
    return [0.0 if value == MISSING else float(value) for value in persisted] + \
           [1.0 if value == MISSING else 0.0 for value in persisted]


def request_row(features: object) -> list[float] | None:
    """The single feature->row function for training AND serving (16-dim ``ESTIMATOR_FEATURES``)."""
    persisted = persisted_row(features)
    return None if persisted is None else expand_row(persisted)


def ablation_features(exclude) -> list[str]:
    """Estimator column names left after dropping the excluded base features and their indicators."""
    return [name for name in ESTIMATOR_FEATURES if name.removesuffix(MISSING_SUFFIX) not in exclude]


def ablation_row(features: object, exclude) -> list[float] | None:
    """Row for an owner-OUT/other ablation EXPERIMENT: the 16 columns minus ``exclude`` (and its indicators)."""
    row = request_row(features)
    if row is None:
        return None
    keep = [index for index, name in enumerate(ESTIMATOR_FEATURES) if name.removesuffix(MISSING_SUFFIX) not in exclude]
    return [row[index] for index in keep]


def request_to_vector(projection: dict) -> dict | None:
    """Vector-contract input for one request, or ``None`` when it cannot be scored."""
    row = request_row(projection.get('features'))
    if row is None:
        return None
    return {'api_id': projection['api_id'], 'unit': REQUEST_UNIT, 'features': list(ESTIMATOR_FEATURES),
            'baseline_windows': [], 'observed_window': row}


def variable_schema_ok(names: object) -> bool:
    """True iff ``names`` is a non-empty list of distinct names, each either a KNOWN_FEATURES base
    name or that name's ``_was_missing`` indicator. A bundle whose declared features all pass this
    check may occupy the ``VARIABLE_REQUEST_FEATURE_SCHEMA`` slot: any subset/order of KNOWN,
    computable features is allowed -- a name with no entry in KNOWN_FEATURES is never allowed,
    there is no way to compute an undefined feature from a request.
    """
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        return False
    for name in names:
        if not isinstance(name, str):
            return False
        base = name.removesuffix(MISSING_SUFFIX)
        if base not in KNOWN_FEATURES:
            return False
    return True


def unscorable_reason_variable(names: list[str], features: object) -> str | None:
    """Generalization of ``unscorable_reason`` for a bundle that declares ``names`` (already
    validated by ``variable_schema_ok``). Only the BASE features this particular bundle actually
    uses are checked -- a feature it never references being unmeasured does not hold the request.
    """
    bases = sorted({name.removesuffix(MISSING_SUFFIX) for name in names})
    if not isinstance(features, dict) or not set(bases) <= set(features):
        return 'invalid_feature'
    for name in bases:
        value = features[name]
        if type(value) not in (int, float) or not math.isfinite(value):
            return 'invalid_feature'
        if value == MISSING:
            continue
        low, high = KNOWN_FEATURES[name]
        if not low <= value <= high or ((name in KNOWN_BINARY or name in KNOWN_INTEGER) and value != int(value)):
            return 'invalid_feature'
    # Mandatory only for bases this bundle actually declares: a model that never uses e.g.
    # query_param_count is not held just because that value happens to be unmeasured.
    if any(features[name] == MISSING for name in bases if name in MANDATORY_FEATURES):
        return 'missing_feature'
    return None


def variable_request_row(names: list[str], features: object) -> list[float] | None:
    """Build the estimator row for a bundle's own declared, ordered ``names`` (base and/or
    ``_was_missing`` names freely mixed/subset/reordered), or ``None`` if unscorable."""
    if unscorable_reason_variable(names, features) is not None:
        return None
    row = []
    for name in names:
        if name.endswith(MISSING_SUFFIX):
            base = name.removesuffix(MISSING_SUFFIX)
            row.append(1.0 if features[base] == MISSING else 0.0)
        else:
            row.append(0.0 if features[name] == MISSING else float(features[name]))
    return row
