"""Import-triggered event rule evaluations for the operations dashboard (#97).

Only sanitized collector events enter this module. Rule baselines are explicitly chosen by
an operator, and a saved rule snapshot is used for each evaluation. Each saved record also
carries an additive ``ml_result``, computed only after a valid rule clear (a rule hit records an explicit
``not_run``), from a shared synthetic placeholder IForest bundle (pipeline
wiring only, not measured normal traffic, not an operator-chosen baseline); it never changes
``result``. This is not a background scheduler or a BOLA authorization verdict.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from psycopg.types.json import Jsonb

from ap_eye.model.routing import route_first_stage, sequential_first_stage
from .stage2_jobs import enqueue
from .analysis_progress import Trace

from ap_eye.analyzers.behavior_rules import evaluate_events, observed_variables
from ap_eye.analyzers.contract import EVENT_KEYS, build_event_input, validate_input
from ap_eye.analyzers.path_query_conflict import FIELD as CONFLICT_FIELD, load_routes
from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID, default_model_path, ensure_default_bundle
from ap_eye.analyzers.ml_request_scoring import score_requests, unavailable, window_requests
from ap_eye.analyzers.ml_window_adapter import window_to_vector
from ap_eye.analyzers.rule_config import rule_info, validate_rules
from ap_eye.screening.analyzers import GuardedSemIf
from ap_eye.screening.features import Reference, window as feature_window
from ap_eye.screening.ownership import load_ownership_from_env

FIRST_STAGES = ('rules', 'semif')
TRAINING_WINDOWS, CALIBRATION_WINDOWS = 8, 4  # Reference minimums (#172)


def first_stage_selector() -> str:
    """AP_EYE_FIRST_STAGE picks one first-stage analyzer for live windows; rules stays the default."""
    selected = os.environ.get('AP_EYE_FIRST_STAGE', 'rules')
    if selected not in FIRST_STAGES:
        raise ValueError('AP_EYE_FIRST_STAGE must be rules or semif')
    return selected


ML_MODES = ('window', 'request')
JEV_CHOICES = ('suspect', 'insufficient', 'normal')  # stored Jev answers; error / not_run carry no evidence


def ml_mode_selector() -> str:
    """AP_EYE_ML_MODE picks the ONE ML route for a rule-cleared window; read on every call (no cache).

    ``window`` (default, compatibility): the pre-existing aggregate-window route (shared placeholder bundle, or
    a legacy active window model). ``request`` is deliberate opt-in: per-request /2 scoring with the active
    compatible model only. The two never fall back into each other; an unknown value is rejected (held).
    """
    selected = os.environ.get('AP_EYE_ML_MODE', 'window').strip() or 'window'
    if selected not in ML_MODES:
        raise ValueError('AP_EYE_ML_MODE must be window or request')
    return selected


def resolve_ml_mode() -> str:
    """The mode to record on a saved analysis: the selected one, or ``invalid`` (route_window then holds)."""
    try:
        return ml_mode_selector()
    except ValueError:
        return 'invalid'


OWNER_REASON = 'response owned by someone other than the requester'


def _is_owner_only_api(ownership, api_id: str) -> bool:
    """True iff the reviewed ownership snapshot marks ``api_id`` as ``owner_only: true`` (#301)."""
    if ownership is None or not isinstance(api_id, str):
        return False
    method, sep, path = api_id.partition(' ')
    if not sep or not path.startswith('/'):
        return False
    rule = ownership.owner_rule(method, path)
    return bool(rule is not None and rule.owner_only is True)


def owner_rule(observed: dict, history: list[dict], *, owner_only: bool = True) -> dict | None:
    """#233/#301: a response owned by someone other than the (login-linked) requester is suspect on its own
    when the endpoint is reviewed ``owner_only: true``.

    It does not wait for a baseline: one read of another user's object is the read-BOLA case and a new
    user has no 12 earlier windows yet (11/13 feedback: missing an attack is worse than a false alarm).
    A requester whose baseline windows already include other owners' objects (shared or public objects)
    is left to the normal first stage, so routine sharing does not alert on every window. That exception
    needs a full baseline (12 windows): before it, earlier other-owner reads are not "routine" yet, and
    excusing them would let a second window of reading others' objects fall to "insufficient baseline"
    (PR #237 review).
    """
    if not owner_only:
        return None
    ratio = observed['values'].get('owner_other_ratio', -1)
    if not isinstance(ratio, (int, float)) or ratio <= 0:
        return None
    baseline = len(history) >= TRAINING_WINDOWS + CALIBRATION_WINDOWS
    if baseline and any(window['values'].get('owner_other_ratio', -1) > 0 for window in history):
        return None
    return {'matched': True, 'observed': {'owner_other_ratio': ratio},
            'limits': {'owner_other_ratio': 0},
            'support': {'owner_other_ratio': observed.get('support', {}).get('owner_other_ratio', 0)}}


def _completed_history(scoped: list[dict], *, api_id: str, actor: str, begin: datetime, seconds: int,
                       coverage_start: str, coverage_end: str) -> list[dict]:
    """Latest 12 non-empty completed windows strictly before ``begin`` for this actor and API."""
    floor = _utc(coverage_start)
    earlier = sorted({datetime.fromtimestamp(int(_utc(event['timestamp']).timestamp()) // seconds * seconds,
                                             timezone.utc) for event in scoped} - {begin})
    history = [item for item in (
        feature_window(scoped, api_id=api_id, actor=actor, start=_stamp(moment), seconds=seconds,
                       coverage_start=coverage_start, coverage_end=coverage_end)
        for moment in earlier if floor <= moment < begin
    ) if item['requests']]
    return history[-(TRAINING_WINDOWS + CALIBRATION_WINDOWS):]


def _in_progress_owner_observed(scoped: list[dict], *, api_id: str, actor: str,
                                begin: datetime, cutoff: datetime) -> dict:
    """Aggregate known ``owner_is_other`` flags (0/1) in ``[begin, cutoff)``; unknown (-1) stays unknown."""
    known = [event['owner_is_other'] for event in scoped
             if event.get('api_id') == api_id and event.get('actor') == actor
             and begin <= _utc(event['timestamp']) < cutoff
             and event.get('owner_is_other') in (0, 1)]
    if not known:
        return {'values': {'owner_other_ratio': -1}, 'support': {'owner_other_ratio': 0}}
    ratio = sum(1 for value in known if value == 1) / len(known)
    return {'values': {'owner_other_ratio': ratio}, 'support': {'owner_other_ratio': len(known)}}


def semif_in_progress_result(scoped: list[dict], *, api_id: str, actor: str, start: str, seconds: int,
                             coverage_start: str, now: datetime,
                             owner_only: bool = True) -> tuple[dict, list[dict]]:
    """Immediate owner-rule observation for an in-progress window without invoking GuardedSemIf (#301).

    Never fabricates a future ``coverage_end`` or a normal verdict while the window is still open: if an
    ``owner_only: true`` other-owner read is already present (and not excused by routine-sharing history),
    returns the standard ``owner_rule_triggered`` suspect result; otherwise returns an explicit pending/held
    result so full SemIf waits until the window closes.
    """
    begin = _utc(start)
    cutoff = min(now, begin + timedelta(seconds=seconds))
    history = _completed_history(scoped, api_id=api_id, actor=actor, begin=begin, seconds=seconds,
                                 coverage_start=coverage_start, coverage_end=_stamp(now))
    lower = _utc(history[0]['start']) if history else begin
    used = [event for event in scoped if lower <= _utc(event['timestamp']) < cutoff]
    observed = _in_progress_owner_observed(scoped, api_id=api_id, actor=actor, begin=begin, cutoff=cutoff)
    owner = owner_rule(observed, history, owner_only=owner_only)
    if owner:
        return ({'analyzer': GuardedSemIf.name, 'api_id': api_id, 'status': 'ok', 'decision': 'suspect',
                 'alert': True, 'score': owner['observed']['owner_other_ratio'], 'threshold': 0.0,
                 'reason': f'{OWNER_REASON}; window in progress',
                 'signals': {'owner_is_other': owner},
                 'detail': {'owner_rule_triggered': True, 'window_in_progress': True}}, used)
    return ({'analyzer': GuardedSemIf.name, 'api_id': api_id, 'status': 'insufficient_data',
             'decision': 'insufficient', 'alert': None,
             'reason': 'window still in progress; full SemIf evaluation waits until window closes',
             'signals': {}, 'detail': {'window_in_progress': True}}, used)


def semif_result(scoped: list[dict], *, api_id: str, actor: str, start: str, seconds: int,
                 coverage_start: str, coverage_end: str, case_id: str, scorer=None,
                 owner_only: bool = True) -> tuple[dict, list[dict]]:
    """GuardedSemIf on the common screening features for one completed window (#172, #176).

    ponytail: the baseline is this actor's latest 12 earlier non-empty windows in the retained batch
    (8 training, 4 calibration). An operator-chosen baseline replaces it when one exists.
    Returns (result in the dashboard/stage2 shape, events that fed it).
    """
    begin, floor = _utc(start), _utc(coverage_start)

    def at(moment: datetime, coverage: str = coverage_start) -> dict:
        return feature_window(scoped, api_id=api_id, actor=actor, start=_stamp(moment), seconds=seconds,
                              coverage_start=coverage, coverage_end=coverage_end)

    history = _completed_history(scoped, api_id=api_id, actor=actor, begin=begin, seconds=seconds,
                                 coverage_start=coverage_start, coverage_end=coverage_end)
    lower = _utc(history[0]['start']) if history else begin
    used = [event for event in scoped if lower <= _utc(event['timestamp']) < begin + timedelta(seconds=seconds)]
    reason = None
    if len(history) < TRAINING_WINDOWS + CALIBRATION_WINDOWS:
        reason = (f'needs {TRAINING_WINDOWS + CALIBRATION_WINDOWS} earlier non-empty windows of this actor '
                  f'and API, found {len(history)}')
    else:
        try:
            reference = Reference(history[:TRAINING_WINDOWS], history[TRAINING_WINDOWS:])
        except ValueError as error:
            reason = f'baseline unusable: {error}'
    # The owner rule needs only positive evidence (a response owned by someone else), so a window the
    # capture started in the middle of is usable for it; the general judgment below keeps the declared
    # coverage. Without this, the first window of a new session (the demo case) would raise or be skipped.
    owner = owner_rule(at(begin, _stamp(min(floor, begin))), history, owner_only=owner_only)
    if reason:
        if owner:
            # The owner rule needs no baseline, so a missing baseline does not hide it (#233).
            return ({'analyzer': GuardedSemIf.name, 'api_id': api_id, 'status': 'ok', 'decision': 'suspect',
                     'alert': True, 'score': owner['observed']['owner_other_ratio'], 'threshold': 0.0,
                     'reason': f'{OWNER_REASON}; {reason}',
                     'signals': {'owner_is_other': owner}, 'detail': {'owner_rule_triggered': True,
                                                                      'baseline': 'insufficient'}}, used)
        return ({'analyzer': GuardedSemIf.name, 'api_id': api_id, 'status': 'insufficient_baseline',
                 'decision': 'insufficient', 'alert': None, 'reason': reason, 'signals': {}}, used)
    stage = GuardedSemIf(reference, scorer=scorer).predict(reference.frame(at(begin), case_id=case_id))
    if stage.get('detail', {}).get('numeric_guard_triggered'):
        # The model answering "insufficient" must not hide a numeric alert.
        stage = {**stage, 'decision': 'suspect'}
    reason = stage.get('error')
    if owner:
        # Independent of the model: a missing SemIf ("unavailable") must not hide an other-owner read.
        # The reason names the owner rule and keeps what the first stage said (PR #237 review).
        before = stage.get('status') if stage.get('status') != 'ok' else stage.get('decision')
        reason = f'{OWNER_REASON}; first stage {before}' + (f': {reason}' if reason else '')
        stage = {**stage, 'status': 'ok', 'decision': 'suspect',
                 'signals': {**(stage.get('signals') or {}), 'owner_is_other': owner},
                 'detail': {**(stage.get('detail') or {}), 'owner_rule_triggered': True,
                            'first_stage_status': stage.get('status')}}
    alert = {'suspect': True, 'normal': False}.get(stage['decision'])
    return {**stage, 'alert': alert, 'reason': reason}, used

from . import ml_models

logger = logging.getLogger(__name__)


def _utc(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.utcoffset() is None:
        raise ValueError('window start needs a timezone')
    return moment.astimezone(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.isoformat().replace('+00:00', 'Z')


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _result_decision(result: object) -> dict:
    if not isinstance(result, dict):
        return {'status': None, 'decision': None, 'alert': None,
                'owner_rule_triggered': False, 'signals': {}}
    signals = result.get('signals')
    matched = {}
    if isinstance(signals, dict):
        for name in sorted(signals):
            entry = signals[name]
            matched[name] = entry.get('matched') if isinstance(entry, dict) else None
    detail = result.get('detail')
    owner_triggered = bool(isinstance(detail, dict) and detail.get('owner_rule_triggered') is True)
    return {'status': result.get('status'), 'decision': result.get('decision'),
            'alert': result.get('alert'), 'owner_rule_triggered': owner_triggered, 'signals': matched}


def _routing_decision(routing: object) -> dict:
    if not isinstance(routing, dict):
        return {'state': None, 'reason': None, 'rule_state': None, 'ml_state': None}
    return {'state': routing.get('state'), 'reason': routing.get('reason'),
            'rule_state': routing.get('rule_state'), 'ml_state': routing.get('ml_state')}


def _decision_summary(payload: dict) -> dict:
    """Meaningful verdict/routing projection used to decide whether an update sets revised=True."""
    return {'result': _result_decision(payload.get('result')),
            'rule_result': _result_decision(payload.get('rule_result')),
            'routing': _routing_decision(payload.get('routing'))}


def _sql_result_decision(expr: str) -> str:
    return (
        f"CASE WHEN jsonb_typeof({expr}) = 'object' THEN jsonb_build_object("
        f"'status', COALESCE({expr}->'status', 'null'::jsonb), "
        f"'decision', COALESCE({expr}->'decision', 'null'::jsonb), "
        f"'alert', COALESCE({expr}->'alert', 'null'::jsonb), "
        f"'owner_rule_triggered', to_jsonb(CASE WHEN jsonb_typeof({expr}->'detail') = 'object' "
        f"THEN ({expr}->'detail'->'owner_rule_triggered' IS NOT DISTINCT FROM 'true'::jsonb) ELSE false END), "
        f"'signals', COALESCE((SELECT jsonb_object_agg(k, CASE WHEN jsonb_typeof(v) = 'object' "
        f"THEN COALESCE(v->'matched', 'null'::jsonb) ELSE 'null'::jsonb END) "
        f"FROM jsonb_each(CASE WHEN jsonb_typeof({expr}->'signals') = 'object' "
        f"THEN {expr}->'signals' ELSE '{{}}'::jsonb END) AS s(k, v)), '{{}}'::jsonb)"
        f") ELSE jsonb_build_object("
        f"'status', 'null'::jsonb, 'decision', 'null'::jsonb, 'alert', 'null'::jsonb, "
        f"'owner_rule_triggered', 'false'::jsonb, 'signals', '{{}}'::jsonb) END"
    )


def _sql_routing_decision(expr: str) -> str:
    return (
        f"CASE WHEN jsonb_typeof({expr}) = 'object' THEN jsonb_build_object("
        f"'state', COALESCE({expr}->'state', 'null'::jsonb), "
        f"'reason', COALESCE({expr}->'reason', 'null'::jsonb), "
        f"'rule_state', COALESCE({expr}->'rule_state', 'null'::jsonb), "
        f"'ml_state', COALESCE({expr}->'ml_state', 'null'::jsonb)"
        f") ELSE jsonb_build_object("
        f"'state', 'null'::jsonb, 'reason', 'null'::jsonb, "
        f"'rule_state', 'null'::jsonb, 'ml_state', 'null'::jsonb) END"
    )


_SQL_LEGACY_DECISION_SUMMARY = (
    "jsonb_build_object("
    "'result', " + _sql_result_decision("ops_records.payload->'result'") + ", "
    "'rule_result', " + _sql_result_decision("ops_records.payload->'rule_result'") + ", "
    "'routing', " + _sql_routing_decision("ops_records.payload->'routing'") + ")"
)


def _saved_complete_starts(conn, *, environment: str, source_id: str, api_id: str, actor: str,
                           seconds: int, candidate_starts: list[str]) -> set[str]:
    """Windows of this scope already saved as complete; they are not evaluated again."""
    if not candidate_starts or not hasattr(conn, 'cursor'):
        return set()
    candidates = set(candidate_starts)
    rows = conn.execute(
        "SELECT payload->>'start' AS start FROM ops_records "
        "WHERE kind = 'analysis' "
        "AND payload->>'environment' = %s "
        "AND payload->>'source_id' = %s "
        "AND payload->>'api_id' = %s "
        "AND payload->>'actor' = %s "
        "AND (payload->>'duration_seconds')::integer = %s "
        "AND (payload->>'window_complete')::boolean IS TRUE",
        (environment, source_id, api_id, actor, seconds),
    ).fetchall()
    found = {(row['start'] if isinstance(row, dict) else row[0]) for row in rows}
    return found & candidates


def _named_model(conn, environment: str, source_name: str | None) -> dict | None:
    """The scoped active uploaded model, or None when no pointer exists / it points at the default.

    One read per call, no cache. The lookup runs in a savepoint so a failed query cannot leave the caller's
    (rule-result) transaction aborted. A pointer whose model is gone raises: never a silent fallback.
    """
    context = {"environment": environment, "source_name": source_name}
    with conn.transaction():
        snapshot = ml_models.read_active_snapshot(conn, context)
    if snapshot is None or snapshot["model_id"] is None:
        return None
    if snapshot["model"] is None:
        raise RuntimeError(f"active ML model {snapshot['model_id']} no longer exists")
    return {"id": snapshot["model_id"], "payload": snapshot["model"]}


def _with_provenance(result: dict, named: dict) -> dict:
    provenance = {"model_id": named["id"], "model_name": named["payload"].get("name"),
                  "model_source": "uploaded", "bundle_sha256": named["payload"].get("bundle_sha256")}
    if isinstance(result.get("detail"), dict):
        return {**result, "detail": {**result["detail"], **provenance}}
    return {**result, **provenance}


def build_ml_result(window: dict, model_path: Path | None = None, *, conn=None,
                    environment: str = "observed", source_name: str | None = None) -> dict:
    """Score one aggregated window with the admin-selected uploaded model or the shared placeholder bundle.

    Priority: explicit ``model_path`` > the active uploaded model of this scope (when ``conn`` is given) >
    the shared placeholder IForest bundle (default_model_path/ensure_default_bundle, exactly as before any
    model was ever activated). Never raises: any failure becomes ``{"status": "error", ...}`` so the
    rule-engine save is unaffected.

    PLACEHOLDER API ID: the shared bundle is trained with ``api_id=DEFAULT_API_ID`` and the
    analyzer rejects a different api_id, so the vector's api_id is replaced by DEFAULT_API_ID
    before scoring and the returned contract result keeps that id (not the real API's), making
    it visible that a shared placeholder model scored it. The same substitution applies to an uploaded
    model only when it was trained with DEFAULT_API_ID; a model trained for a real API id keeps the
    window's own api_id (so other APIs' windows are ``unavailable``). A window with a missing metric
    yields ``{"status": "insufficient_data"}`` before any file or DB access.
    """
    named = None
    try:
        vector = window_to_vector(window)
        if vector is None:
            return {"status": "insufficient_data"}
        from ap_eye.analyzers import run_analyzer
        from ap_eye.analyzers.ml_screening import create_ml_analyzer  # lazy: needs pyod/skops

        if model_path is None and conn is not None:
            named = _named_model(conn, environment, source_name)
        if named is not None:
            payload = named["payload"]
            data = ml_models.stored_bundle_bytes(payload)
            scored = {**vector, "api_id": DEFAULT_API_ID} if payload.get("api_id") == DEFAULT_API_ID else vector
            analyzer = create_ml_analyzer(detector_name=payload["detector_name"], model_bytes=data)
            return _with_provenance(run_analyzer(analyzer, scored), named)
        path = model_path if model_path is not None else default_model_path()
        ensure_default_bundle(path, detector_name="iforest")
        scored = {**vector, "api_id": DEFAULT_API_ID}
        analyzer = create_ml_analyzer(detector_name="iforest", model_path=path)
        return run_analyzer(analyzer, scored)
    except Exception as exc:
        logger.exception("ML screening failed; recording status=error")
        message = exc.message if isinstance(exc, ml_models.MlModelError) else f"{type(exc).__name__}: {exc}"
        failure = {"status": "error", "error": message}
        return _with_provenance(failure, named) if named is not None else failure


def _core(event: dict) -> dict:
    """The keys the rule analyzer contract accepts (http-events-v1). Stored events also carry the
    request origin for the common screening features (#234)."""
    return {key: event[key] for key in EVENT_KEYS if key in event}


def build_request_ml_result(requests: list[dict] | None, reason: str | None = None, *, conn=None,
                            environment: str = "observed", source_name: str | None = None) -> dict:
    """Score each request of ONE rule-cleared window with the active per-request model.

    ``requests`` is None (with ``reason``) when the stored projection cannot be matched to the window.
    There is no placeholder fallback: without an active compatible request bundle the result is
    ``unavailable`` (routes to held, never clear). Never raises.
    """
    if requests is None:
        return unavailable(reason or "legacy_projection")
    named = None
    try:
        if conn is None:
            return unavailable("no_request_model")
        named = _named_model(conn, environment, source_name)
        if named is None:
            return unavailable("no_request_model")
        from ap_eye.analyzers.ml_bundle import BundleError, load_bundle_bytes  # lazy: needs skops
        payload = named["payload"]
        try:
            bundle = load_bundle_bytes(ml_models.stored_bundle_bytes(payload), detector_name=payload["detector_name"])
        except BundleError:  # includes legacy schema-1 window bundles
            return _with_provenance(unavailable("incompatible_model"), named)
        return _with_provenance(score_requests(bundle, requests), named)
    except Exception as exc:
        logger.exception("per-request ML screening failed; recording status=error")
        message = exc.message if isinstance(exc, ml_models.MlModelError) else f"{type(exc).__name__}: {exc}"
        failure = {"status": "error", "unit": "request", "error": message}
        return _with_provenance(failure, named) if named is not None else failure


def route_window(rule_result, ml_requests, events: list[dict], *, api_id: str, actor: str, start: str,
                 seconds: int, conn, environment: str, source_name: str | None,
                 window_verified: bool = False, window: dict | None = None,
                 ml_mode: str | None = None, semif_owner_hit: bool = False,
                 screen: dict | None = None, trace=None) -> tuple[dict, dict]:
    """Rule -> ML for ONE window; the single selector shared by import and manual replay.

    ``ml_mode`` (default: ``ml_mode_selector()``) chooses ``window`` (``window`` = the rule observation, scored by
    the compatibility window route) or ``request`` (per-request /2 scoring). There is no automatic fallback between
    modes. ML runs lazily, only after a valid rule clear: a rule hit or a held rule never touches the projection,
    the model or the placeholder. A selection failure or invalid mode is an ``error`` result (held), not a clear.
    Callers store the resolved mode as ``ml_mode`` beside ``ml_result`` (see ``resolve_ml_mode``).
    """
    mode = ml_mode if ml_mode is not None else resolve_ml_mode()
    if mode not in ML_MODES:
        mode = None

    def run() -> dict:
        if mode is None:
            return {"status": "error", "error": "invalid ML mode"}
        if mode == 'window':
            return build_ml_result(window, conn=conn, environment=environment, source_name=source_name)                 if isinstance(window, dict) else {"status": "insufficient_data"}
        try:
            requests, reason = window_requests(ml_requests, events, api_id=api_id, actor=actor, start=start,
                                               seconds=seconds)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("request projection could not be read: %s", type(exc).__name__)
            return {"status": "error", "unit": "request", "error": "projection unreadable"}
        return build_request_ml_result(requests, reason, conn=conn, environment=environment, source_name=source_name)

    def observed_run():
        if trace is None:
            return run()
        with trace.step('ml'):
            return run()

    return sequential_first_stage(rule_result, observed_run, window_verified=window_verified,
                                  semif_owner_hit=semif_owner_hit, screen=screen)


def window_screen(events: list[dict], start: str, seconds: int) -> dict | None:
    """#312 request screening counts for one window (routing.screen_state), or None when no event was screened.

    Any request passing the prefilter keeps the window (default for window vs request granularity). An event
    stored before screening was configured has no ``prefilter`` key and counts as passed, never as dropped.
    """
    begin = _utc(start)
    inside = [event for event in events if begin <= _utc(event['timestamp']) < begin + timedelta(seconds=seconds)]
    if not any('prefilter' in event for event in inside):
        return None
    passed = [event for event in inside if event.get('prefilter', 'pass') == 'pass']
    kept = [event for event in passed if event.get('jev') != 'normal' or event.get('owner_is_other') == 1]
    return {'prefilter_passed': len(passed), 'jev_kept': len(kept)}


def retained_input_start(first_time: str, events: list[dict], previous: dict | None) -> str:
    """Exclude the cut window and windows with lost evidence, not every prior window."""
    cutoff = _utc(first_time) + timedelta(microseconds=1)
    if previous:
        # Keep a known loss boundary when an unchanged partial tail is read again.
        if previous.get('min_valid_start'):
            cutoff = max(cutoff, _utc(previous['min_valid_start']))
        # Compare on the keys the stored events have. Events stored before #234 carry only the rule
        # contract keys and before the #233 operations link no owner keys, so the same requests read
        # again after an upgrade still match. Stored keys are compared whole, so a different request
        # that shares the five contract keys and differs only in IP/UA cannot stand in for a lost one.
        # owner_is_other and record_sequential are left out: they depend on which logins and earlier
        # requests the read saw (#233, #234), not on the request itself. So do owners, owner_status and
        # owner_config: since #288 the ownership rules can change between two reads without a restart.
        # jev (#312) is a hosted model answer that can differ between two reads of the same request.
        stored = set().union(*map(set, previous['events'])) - {
            'owner_is_other', 'record_sequential', 'owners', 'owner_status', 'owner_config',
            'jev', 'jev_p', 'jev_rule'}
        # A route opted in or out between two reads of the same log changes whether events carry the
        # path/query flag at all; the same request read again must still match, not look like lost
        # evidence. Compare without the flag only when its presence differs between the two sides.
        stored_has = any(CONFLICT_FIELD in event for event in previous['events'])
        read_has = any(CONFLICT_FIELD in event for event in events)
        if stored_has != read_has:
            stored.discard(CONFLICT_FIELD)

        def view(event: dict) -> dict:
            return {key: event[key] for key in stored if key in event}
        retained = Counter(_digest(view(event)) for event in events)
        for event in previous['events']:
            key = _digest(view(event))
            if retained[key]:
                retained[key] -= 1
            else:
                # Event order can differ from append order, and duplicate requests
                # count separately. Only missing evidence advances this boundary.
                cutoff = max(cutoff, _utc(event['timestamp']) + timedelta(microseconds=1))
    return _stamp(cutoff)


_FROM_ENV = object()


def evaluate_import(conn, batch_id: str, batch: dict, username: str, default_rules: dict,
                    rules_revision: str | None,
                    *, origin: str = 'import_window', ownership=_FROM_ENV,
                    pending_jev: dict | None = None, progress=None, upload=None) -> int:
    """Evaluate the newest eligible window immediately and every completed window not yet saved as complete.

    `ownership` is the configuration the caller used for this batch (#288: the server's `Active` choice), so
    the owner-only rule (#301) reads the same rules that set `owner_is_other`. Without it, AP_EYE_OWNERSHIP.
    """
    events = batch['events']
    rules = validate_rules(default_rules)
    seconds = rules['window_seconds']
    path_routes = load_routes()  # one opt-in snapshot for every window of this evaluation
    if ownership is _FROM_ENV:
        ownership = load_ownership_from_env()  # one reviewed policy snapshot for every window of this evaluation
    active_revision = rules_revision
    selector = first_stage_selector()
    ml_mode = resolve_ml_mode()  # one read per evaluation; recorded on every saved window
    now = datetime.now(timezone.utc)
    groups: dict[tuple[str, str], list[dict]] = {}
    for event in events:
        groups.setdefault((event['api_id'], event['actor']), []).append(event)
    saved = 0
    for (api_id, actor), full in groups.items():
        # Rules see the contract keys only; the common screening features (semif) also use the
        # request origin (#234).
        scoped = [_core(event) for event in full]
        starts = sorted({_stamp(datetime.fromtimestamp(int(_utc(event['timestamp']).timestamp()) // seconds * seconds,
                                                  timezone.utc)) for event in scoped})
        eligible = [start for start in starts if _utc(start) <= now]
        if batch.get('min_valid_start'):
            eligible = [start for start in eligible if _utc(start) >= _utc(batch['min_valid_start'])]
        completed = [start for start in eligible if _utc(start) + timedelta(seconds=seconds) <= now]
        # Always evaluate the newest eligible window (in-progress or completed) so live traffic shows up immediately.
        selected = eligible[-1:]
        # #312: every completed window not yet saved as complete is evaluated too: saved in-progress windows that
        # have now closed, and windows a bulk read (backfill, replay) never saw before. Evaluating only the newest
        # one dropped the older windows of a bulk read, including an owner mismatch in the replay.
        prior_completed = [start for start in completed if start not in selected]
        done = _saved_complete_starts(
            conn, environment=batch['environment'], source_id=batch['source_id'],
            api_id=api_id, actor=actor, seconds=seconds, candidate_starts=prior_completed,
        )
        targets = [*(start for start in prior_completed if start not in done), *selected]

        def _count(starts_):
            return sum(1 for event in scoped if _stamp(datetime.fromtimestamp(
                int(_utc(event['timestamp']).timestamp()) // seconds * seconds, timezone.utc)) in starts_)

        for start in targets:
            omitted_starts = set(completed) - {start}
            coverage = {'completed_windows': len(completed), 'evaluated_windows': 1,
                        'omitted_windows': len(omitted_starts), 'evaluated_requests': _count({start}),
                        'omitted_requests': _count(omitted_starts)}
            validate_input(build_event_input(scoped, api_id=api_id, actor=actor, observed_start=start))
            # One review record per source/window. New evidence revises the same record,
            # rather than creating a second open alert beside a reviewed one.
            scope = {'environment': batch['environment'], 'source_id': batch['source_id'],
                     'api_id': api_id, 'actor': actor, 'start': start, 'seconds': seconds}
            key = _digest(scope)
            # The rule window also feeds the additive ml_result, whichever first stage is selected.
            trace = Trace(progress, key, owner=username, replay=batch_id if origin == 'log_replay' else None,
                          upload=upload)
            with trace.step('filter'):
                observed, decision, used = evaluate_events(scoped, api_id=api_id, actor=actor,
                    start=start, seconds=seconds, config=rules, min_valid_start=batch.get('min_valid_start'),
                    path_query_routes=path_routes)
            # The rule branch is always the rule engine's own result; a selected SemIf first stage replaces
            # only the displayed ``result`` and never stands in for the rule branch. #258: a SemIf OWNER-rule
            # suspicion is carried into routing as its own ``semif_owner_hit`` signal (never as the rule branch),
            # so an owner hit still reaches the 2nd stage when the rule is clear and ML is clear or unusable.
            rule_result = {**decision,
                           'observed': {'requests': observed['requests'], 'distinct_ids': observed['distinct_ids']}}
            rule_result['observed_variables'] = observed_variables(observed, rules)
            window_complete = _utc(start) + timedelta(seconds=seconds) <= now
            if selector == 'semif':
                semif_coverage_start = batch.get('min_valid_start') or min(event['timestamp'] for event in full)
                owner_only = _is_owner_only_api(ownership, api_id)
                if window_complete:
                    result, used = semif_result(full, api_id=api_id, actor=actor, start=start, seconds=seconds,
                                                coverage_start=semif_coverage_start, coverage_end=_stamp(now), case_id=key,
                                                owner_only=owner_only)
                else:
                    result, used = semif_in_progress_result(full, api_id=api_id, actor=actor, start=start, seconds=seconds,
                                                            coverage_start=semif_coverage_start, now=now,
                                                            owner_only=owner_only)
            else:
                result = rule_result
            input_digest = _digest({'events': sorted(used, key=lambda event: json.dumps(event, sort_keys=True)),
                                    'min_valid_start': batch.get('min_valid_start')})
            # A valid clear is routed as no_signal; provenance metadata is not a routing gate.
            # Neither file-tail imports nor the auto-ingest event timestamp prove completeness.
            payload = {'origin': origin, 'environment': batch['environment'],
                       'source_name': batch['source_name'], 'source_id': batch['source_id'],
                       'api_id': api_id, 'actor': actor,
                       'start': start, 'duration_seconds': seconds, 'batch_id': batch_id,
                       'rules_digest': _digest(rules), 'rule_info': rule_info(rules),
                       'rules_revision': active_revision, 'first_stage_selector': selector,
                       'input_digest': input_digest, 'result': result, 'state': 'open', 'revised': False}
            from ap_eye.collector.ip_reputation import summarize
            payload['ip_reputation'] = summarize(event.get('ip_reputation') for event in full
                if _utc(start) <= _utc(event['timestamp']) < _utc(start) + timedelta(seconds=seconds))
            from ap_eye.collector.geoip import summarize as geo_summary
            payload['geo'] = geo_summary(event.get('geo') for event in full
                if _utc(start) <= _utc(event['timestamp']) < _utc(start) + timedelta(seconds=seconds))
            # Sequential: ML runs only after a valid rule clear; a rule hit is routed with ML recorded as not_run.
            verified = False  # No producer-provided completeness watermark exists for this source.
            # #258: an owner-rule SemIf suspicion routes straight to the 2nd stage (independent of the rule branch).
            semif_detail = result.get('detail') if isinstance(result, dict) else None
            semif_owner_hit = (selector == 'semif' and isinstance(semif_detail, dict)
                               and semif_detail.get('owner_rule_triggered') is True)
            payload['ml_mode'] = ml_mode
            screen = window_screen(full, start, seconds)
            payload['ml_result'], payload['routing'] = route_window(
                rule_result, batch.get('ml_requests'), scoped, api_id=api_id, actor=actor, start=start,
                seconds=seconds, conn=conn, environment=batch['environment'], source_name=batch['source_name'],
                window_verified=verified, window=observed, ml_mode=ml_mode, semif_owner_hit=semif_owner_hit,
                screen=screen, trace=trace)
            if 'ml' in trace.steps and (not isinstance(payload['ml_result'], dict)
                                        or payload['ml_result'].get('status') in ('error', 'unavailable')):
                trace.steps['ml'] = 'error'
            trace.steps.setdefault('ml', 'skipped')
            window_end = _utc(start) + timedelta(seconds=seconds)
            window_events = [event for event in full if _utc(start) <= _utc(event['timestamp']) < window_end]
            if pending_jev and payload['routing']['reason'] in ('jev_kept', 'jev_normal'):
                for event in window_events:
                    call = pending_jev.pop(id(event), None)
                    if call is not None:
                        with trace.step('jev'):
                            call()
                screen = window_screen(window_events, start, seconds)
                payload['routing'] = route_first_stage(rule_result, payload['ml_result'], window_verified=verified,
                                                       semif_owner_hit=semif_owner_hit, screen=screen)
            if 'jev' in trace.steps and any(event.get('jev') == 'error' for event in window_events):
                trace.steps['jev'] = 'error'
            trace.steps.setdefault('jev', 'skipped')
            if screen is not None:
                payload['screen'] = screen
            payload['rule_result'] = rule_result
            payload['window_verified'] = verified
            payload['window_complete'] = window_complete
            payload['request_coverage'] = coverage
            payload['decision_summary'] = _decision_summary(payload)
            if isinstance(batch.get('ownership'), dict):  # #288: the ownership configuration of this batch's last read
                payload['ownership'] = batch['ownership']
            anchors = [event for event in window_events if event.get('request_id')] or window_events
            if anchors:
                preferred = [event for event in anchors if event.get('owner_is_other') == 1]
                # #312: next, a request Jev kept (passed the prefilter, answer not normal), not a dropped neighbour.
                screened = [event for event in anchors if event.get('prefilter', 'pass') == 'pass'
                            and event.get('jev') not in (None, 'normal')]
                anchor = max(preferred or screened or anchors, key=lambda event: event['timestamp'])
                if anchor.get('request_id'):
                    payload['anchor_request_id'] = anchor['request_id']
                if screen is not None and (anchor.get('jev') in JEV_CHOICES or anchor.get('jev') == 'error'):
                    payload['screen'] = {**screen, 'anchor_jev': {
                        'choice': anchor['jev'], 'probabilities': anchor.get('jev_p'), 'rule': anchor.get('jev_rule')}}
            with conn.transaction():
                created = conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis',%s,%s) "
                                       "ON CONFLICT (id) DO UPDATE SET payload = "
                                       "jsonb_set(jsonb_set(EXCLUDED.payload, '{state}', ops_records.payload->'state'), "
                                       "'{revised}', to_jsonb("
                                       f"({_SQL_LEGACY_DECISION_SUMMARY}) "
                                       "IS DISTINCT FROM EXCLUDED.payload->'decision_summary')) "
                                       "WHERE ops_records.payload->>'input_digest' IS DISTINCT FROM EXCLUDED.payload->>'input_digest' "
                                       "OR ops_records.payload->>'rules_digest' IS DISTINCT FROM EXCLUDED.payload->>'rules_digest' "
                                       "OR ops_records.payload->>'rules_revision' IS DISTINCT FROM EXCLUDED.payload->>'rules_revision' "
                                       "OR ops_records.payload->'result' IS DISTINCT FROM EXCLUDED.payload->'result' "
                                       "OR ops_records.payload->>'first_stage_selector' IS DISTINCT FROM EXCLUDED.payload->>'first_stage_selector' "
                                       "OR ops_records.payload->>'ml_mode' IS DISTINCT FROM EXCLUDED.payload->>'ml_mode' "
                                       "OR ops_records.payload->'ml_result' IS DISTINCT FROM EXCLUDED.payload->'ml_result' "
                                       "OR ops_records.payload->'rule_result' IS DISTINCT FROM EXCLUDED.payload->'rule_result' "
                                       "OR ops_records.payload->'routing' IS DISTINCT FROM EXCLUDED.payload->'routing' "
                                       "OR ops_records.payload->'screen' IS DISTINCT FROM EXCLUDED.payload->'screen' "
                                       "OR ops_records.payload->'window_verified' IS DISTINCT FROM EXCLUDED.payload->'window_verified' "
                                       "OR ops_records.payload->'window_complete' IS DISTINCT FROM EXCLUDED.payload->'window_complete' "
                                       "OR ops_records.payload->'request_coverage' IS DISTINCT FROM EXCLUDED.payload->'request_coverage' "
                                       "OR ops_records.payload->>'anchor_request_id' IS DISTINCT FROM EXCLUDED.payload->>'anchor_request_id' "
                                       "OR ops_records.payload->'ownership' IS DISTINCT FROM EXCLUDED.payload->'ownership' "
                                       "RETURNING id",
                                       (key, username, Jsonb(payload))).fetchone()
                job = None
                if created is not None and window_complete:
                    job = enqueue(conn, key, payload, username, ownership=ownership)
            if progress is not None:
                trace.job_id = job['id'] if job else None
                trace.finish(job['state'] if job else 'evaluated')
            saved += int(created is not None)
    return saved
