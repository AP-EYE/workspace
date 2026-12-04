"""Per-request serving for a rule-cleared window: select its requests, score each, aggregate honestly.

Only a compatible per-request bundle (bundle format ``schema_version`` 2, unit ``request``, feature schema
``REQUEST_FEATURE_SCHEMA`` = ``ap-eye.ml-request-features/2``, features exactly ``ESTIMATOR_FEATURES``, 16-dim)
may score. The bundle format version and the feature schema id are different concepts. Legacy 4D/17D window
models, ``/1`` request bundles and owner-OUT ablation bundles are never used here and there is no placeholder
fallback: no compatible model means ``unavailable``. Results are screening signals only, never a BOLA
verdict, and carry no accuracy claim. A non-anomalous score with unknown ownership is "no ML signal".

Window-level result shape stays compatible with ``routing.ml_branch_state``/UI: ``status``, ``anomalous``,
``score`` (max request score), ``threshold`` (that request's), plus ``unit='request'`` and the full
per-request list ``requests`` (identity = ``request_key``) for persistence and evidence.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timedelta, timezone

from .ml_request_adapter import (ESTIMATOR_FEATURES, MISSING, REQUEST_FEATURE_SCHEMA, REQUEST_FEATURES, REQUEST_UNIT,
                                 request_row, unscorable_reason)

NAME = 'pyod-request-screening'
VERSION = '0.1.0'
MAX_REQUEST_ROWS = 50  # persisted/displayed per-request rows; counts always cover every request of the window
CAVEAT = '미검증 임계값·탐지품질 평가 아님, BOLA 판정 아님'


def _variable_schema_ops_problem(names: list[str]) -> str | None:
    """Operational policy for a structurally-valid VARIABLE_REQUEST_FEATURE_SCHEMA bundle (#291).

    ``variable_schema_ok`` only proves the declared names are known/computable -- it stays a pure
    structural check used by training/offline ablation too, so the operational rules below live here
    instead, on the activation/inference boundary shared by ``incompatible_reason`` (used by
    ``score_requests``) and ``activation_problem``. This runs for ANY variable-1 bundle reaching this
    point, whether newly activated or already set directly/previously active -- there is no grandfathering.

    - owner-aware production serving requires ``owner_is_other``: without it the bundle cannot tell
      actor-owned from other-owned responses, which is the whole point of the owner-aware slot.
    - ``unique_targets_recent`` is computed batch-locally (see ``project_requests``) and never carries
      state across batches/workers/restarts, so a bundle that declares it cannot be trusted for
      operational activation or inference yet. It remains fine for training/offline ablation.
    """
    if 'owner_is_other' not in names:
        return 'owner-aware production slot requires the owner_is_other feature'
    if 'unique_targets_recent' in names or 'unique_targets_recent_was_missing' in names:
        return 'unique_targets_recent has no cross-batch state support; this bundle cannot be activated/scored operationally'
    return None


def incompatible_reason(bundle) -> str | None:
    """Why ``bundle`` cannot score single requests, or ``None`` if it can.

    Two schemas may score: the fixed ``/2`` contract (exact 16-dim ``ESTIMATOR_FEATURES``, unchanged
    behavior) or ``VARIABLE_REQUEST_FEATURE_SCHEMA`` (any subset/order of ``KNOWN_FEATURES``, #214 12/4),
    subject to the operational policy in ``_variable_schema_ops_problem`` (#291). Anything else
    (legacy /1, ablation, an unrecognized schema id) is incompatible.
    """
    from .ml_request_adapter import VARIABLE_REQUEST_FEATURE_SCHEMA, variable_schema_ok
    if getattr(bundle, 'unit', None) != REQUEST_UNIT:
        return f'bundle unit {getattr(bundle, "unit", None)!r} is not {REQUEST_UNIT!r}'
    schema = getattr(bundle, 'feature_schema', None)
    if schema == REQUEST_FEATURE_SCHEMA:
        if list(bundle.features) != list(ESTIMATOR_FEATURES):
            return 'bundle features differ from the request feature contract'
        return None
    if schema == VARIABLE_REQUEST_FEATURE_SCHEMA:
        names = list(bundle.features)
        if not variable_schema_ok(names):
            return 'bundle declares a feature not in the known/computable feature registry'
        return _variable_schema_ops_problem(names)
    return 'bundle feature_schema is not a request-scorable contract'


def activation_problem(bundle) -> str | None:
    """Why ``bundle`` may not occupy the owner-aware production slot (clearer than ``incompatible_reason``)."""
    from .ml_request_adapter import ABLATION_FEATURE_SCHEMA, LEGACY_REQUEST_FEATURE_SCHEMA
    schema = getattr(bundle, 'feature_schema', None)
    if schema == LEGACY_REQUEST_FEATURE_SCHEMA:
        return 'legacy /1 four-feature request model: retrain against ap-eye.ml-request-features/2'
    if schema == ABLATION_FEATURE_SCHEMA:
        return 'owner-ablation experiment bundles are not allowed in the owner-aware production slot'
    return incompatible_reason(bundle)


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)


def window_requests(ml_requests: object, events: list[dict], *, api_id: str, actor: str, start: str,
                    seconds: int) -> tuple[list[dict] | None, str | None]:
    """Requests of one actor x API x [start, start+seconds) from the stored projection.

    ``(None, reason)`` when the projection is absent (legacy batch) or does not match the rule events
    one-to-one in count (partial/legacy/old history): the window is then unavailable, never clear.
    """
    if not isinstance(ml_requests, list):
        return None, 'legacy_projection'
    begin = _utc(start)
    end = begin + timedelta(seconds=seconds)

    def inside(item) -> bool:
        return item.get('api_id') == api_id and item.get('actor') == actor and begin <= _utc(item['timestamp']) < end

    chosen = [item for item in ml_requests if isinstance(item, dict) and inside(item)]
    # The projection must be the SAME requests as the rule events, not merely as many: compare the
    # multiset of (instant, api, actor) so a shifted/foreign/stale projection can never be scored as the window.
    expected = Counter((_utc(event['timestamp']), event['api_id'], event['actor']) for event in events
                       if event['api_id'] == api_id and event['actor'] == actor
                       and begin <= _utc(event['timestamp']) < end)
    if Counter((_utc(item['timestamp']), item['api_id'], item['actor']) for item in chosen) != expected:
        return None, 'projection_mismatch'
    keys = [item.get('request_key') for item in chosen]
    if len(set(keys)) != len(keys) or not all(isinstance(key, str) and key for key in keys):
        return None, 'projection_mismatch'
    return sorted(chosen, key=lambda item: item['request_key']), None


def unavailable(reason: str, **extra) -> dict:
    return {'status': 'unavailable', 'unit': REQUEST_UNIT, 'reason': reason, **extra}


def score_requests(bundle, requests: list[dict]) -> dict:
    """Score every request of one window with the loaded bundle (one row per request)."""
    problem = incompatible_reason(bundle)
    if problem:
        return unavailable('incompatible_model')
    if not requests:
        return {'status': 'insufficient_data', 'unit': REQUEST_UNIT, 'reason': 'no_requests', 'request_count': 0,
                'requests': []}
    variable = bundle.feature_schema != REQUEST_FEATURE_SCHEMA
    if variable:
        from .ml_request_adapter import unscorable_reason_variable, variable_request_row
        names = list(bundle.features)

        def _unscorable(features):
            return unscorable_reason_variable(names, features)

        def _row(features):
            return variable_request_row(names, features)
    else:
        _unscorable, _row = unscorable_reason, request_row
    results = [None] * len(requests)
    pending, rows = [], []
    for index, item in enumerate(requests):
        key = item['request_key']
        if item.get('api_id') != bundle.api_id:
            results[index] = {'request_key': key, 'status': 'unavailable', 'reason': 'api_mismatch'}
            continue
        reason = _unscorable(item.get('features'))
        if reason is not None:  # fixed words only: missing_feature (mandatory acquisition) / invalid_feature
            results[index] = {'request_key': key, 'status': 'insufficient_data', 'reason': reason}
            continue
        row = _row(item.get('features'))
        pending.append(index)
        rows.append(row)
    threshold = float(bundle.model.threshold_)
    if rows:
        scores = bundle.model.decision_function(rows)
        for index, score in zip(pending, scores):
            score = float(score)
            key = requests[index]['request_key']
            if not math.isfinite(score):
                results[index] = {'request_key': key, 'status': 'error', 'reason': 'non_finite_score'}
            else:
                results[index] = {'request_key': key, 'status': 'ok', 'score': score, 'threshold': threshold,
                                  'anomalous': bool(score > threshold)}
    return aggregate(results, bundle, requests)


def bounded_rows(results: list[dict], limit: int = MAX_REQUEST_ROWS) -> list[dict]:
    """At most ``limit`` rows of ``request_key``/``status``/score fields only. Order: the top hit, then every
    unscorable request (so a hold stays explainable), then the other hits by score, then clears by score.
    Nothing else of a request is kept; the window's counts always cover all requests."""
    scored = sorted((item for item in results if item['status'] == 'ok'),
                    key=lambda item: (-item['score'], item['request_key']))
    hits = [item for item in scored if item['anomalous']]
    clears = [item for item in scored if not item['anomalous']]
    other = sorted((item for item in results if item['status'] != 'ok'), key=lambda item: item['request_key'])
    ordered = hits[:1] + other + hits[1:] + clears
    keep = ('request_key', 'status', 'reason', 'score', 'threshold', 'anomalous')
    return [{name: item[name] for name in keep if name in item} for item in ordered[:limit]]


def coverage(requests: list[dict]) -> dict:
    """Counts only (no identifiers): how many requests had unknown ownership / sequence / object count.

    Unknown ownership is reported, never folded into "other" and never read as "ownership verified"."""
    counts = {'owner_unknown': 0, 'owner_known': 0, 'owner_other': 0, 'sequence_unknown': 0, 'object_count_unknown': 0}
    for item in requests:
        features = item.get('features') if isinstance(item.get('features'), dict) else {}
        owner = features.get('owner_is_other', MISSING)
        counts['owner_other' if owner == 1 else 'owner_known' if owner == 0 else 'owner_unknown'] += 1
        counts['sequence_unknown'] += features.get('record_sequential', MISSING) not in (0, 1)
        counts['object_count_unknown'] += features.get('response_object_count', MISSING) == MISSING
    counts['owner_known'] += counts['owner_other']  # known = measured 0 or 1
    return counts


def aggregate(results: list[dict], bundle, requests: list[dict] | None = None) -> dict:
    scored = [item for item in results if item['status'] == 'ok']
    hits = [item for item in scored if item['anomalous']]
    detail = {'detector_name': bundle.detector_name, 'pyod_version': bundle.pyod_version,
              'trained_windows': bundle.trained_windows, 'trained_unit': bundle.unit,
              'feature_schema': bundle.feature_schema, 'threshold_source': bundle.threshold_source,
              'threshold_validated': bundle.threshold_validated, 'caveat': CAVEAT,
              'feature_order': list(REQUEST_FEATURES) if bundle.feature_schema == REQUEST_FEATURE_SCHEMA
                               else list(bundle.features),
              'estimator_dim': len(bundle.features)}
    base = {'analyzer': NAME, 'version': VERSION, 'unit': REQUEST_UNIT, 'api_id': bundle.api_id,
            'request_count': len(results), 'scored_count': len(scored), 'anomalous_count': len(hits),
            'unscorable_count': len(results) - len(scored), 'requests_truncated': len(results) > MAX_REQUEST_ROWS,
            'requests': bounded_rows(results), 'detail': detail,
            'held_reasons': dict(Counter(item['reason'] for item in results if item['status'] != 'ok' and 'reason' in item)),
            'coverage': coverage(requests or [])}
    # Mixed-window policy for a rule-clear window (exact order):
    #   1. ANY scored request anomalous       -> HIT  (one valid hit survives unscorable siblings)
    #   2. else ANY request unscorable        -> HELD (reason unscorable_requests; never CLEAR)
    #   3. else (all scored, none anomalous)  -> CLEAR
    if hits:
        top = max(hits, key=lambda item: item['score'])
        return {**base, 'status': 'ok', 'anomalous': True, 'score': top['score'], 'threshold': top['threshold']}
    if scored and len(scored) == len(results):
        top = max(scored, key=lambda item: item['score'])
        return {**base, 'status': 'ok', 'anomalous': False, 'score': top['score'], 'threshold': top['threshold']}
    states = {item['status'] for item in results}
    status = 'unavailable' if states == {'unavailable'} else 'error' if 'error' in states else 'insufficient_data'
    return {**base, 'status': status, 'reason': 'unscorable_requests'}
