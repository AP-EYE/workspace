"""Sequential rule-then-ML routing of one analysis window into the 2nd-stage LLM.

Pure and server-derived: the route is computed from the stored rule result and ML result, never accepted
from a client. The rule is judged first. A valid rule hit goes straight to the 2nd stage and ML is not run
(stored as an explicit ``not_run`` marker, never as a clear). Only a valid rule clear lets ML run: an ML hit
is a suspect, a valid ML clear is "no signal". A rule that is missing, errored, insufficient, disabled or
malformed holds the window without running ML; so does ML that is unusable after a rule clear. Never clear.

``window_verified`` is recorded metadata only: an ingestion-completeness watermark is not required for
two valid clears, and it is never invented. "No signal" means screening found nothing; it is not proof
of authorization safety or of the absence of BOLA. An ML anomaly is only a screening signal.
"""
from __future__ import annotations

from math import isfinite

ROUTING_VERSION = 'ap-eye.first-stage-routing/2'
ML_STATUS_STATES = {'insufficient_data': 'insufficient', 'error': 'error', 'unavailable': 'unavailable',
                    'disabled': 'disabled', 'not_run': 'not_run'}


def _number(value) -> bool:
    return type(value) in (int, float) and isfinite(value)


def rule_branch_state(rule) -> str:
    """hit | clear | insufficient | error | unavailable | disabled | absent | invalid"""
    if rule is None:
        return 'absent'
    if not isinstance(rule, dict):
        return 'invalid'
    status = rule.get('status')
    if status in ('error', 'unavailable', 'disabled'):
        return status
    if status in ('insufficient_data', 'insufficient_baseline'):
        return 'insufficient'
    if status != 'ok':
        return 'invalid'
    alert = rule.get('alert', rule.get('anomalous'))
    if 'decision' in rule:
        decision = rule['decision']
        if decision not in ('normal', 'suspect', 'insufficient'):
            return 'invalid'
        if alert is not None and alert is not (decision == 'suspect') and decision != 'insufficient':
            return 'invalid'  # decision and alert disagree
        return {'normal': 'clear', 'suspect': 'hit', 'insufficient': 'insufficient'}[decision]
    return 'hit' if alert is True else 'clear' if alert is False else 'insufficient'


def ml_branch_state(ml) -> str:
    """hit | clear | insufficient | error | unavailable | disabled | absent | invalid"""
    if ml is None:
        return 'absent'
    if not isinstance(ml, dict):
        return 'invalid'
    status = ml.get('status')
    if status in ML_STATUS_STATES:
        return ML_STATUS_STATES[status]
    if status != 'ok' or type(ml.get('anomalous')) is not bool:
        return 'invalid'
    if not (_number(ml.get('score')) and _number(ml.get('threshold'))):
        return 'invalid'
    return 'hit' if ml['anomalous'] else 'clear'


def not_run_ml(reason: str) -> dict:
    """Explicit stored marker that the ML branch was deliberately skipped: never a clear, never a hit."""
    return {'status': 'not_run', 'reason': reason}


def route_first_stage(rule, ml, *, window_verified: bool = False) -> dict:
    """Return {version, state, reason, rule_state, ml_state, window_verified}.

    Sequential, short-circuiting policy (the rule is judged first, ML only after a valid rule clear):

    * valid rule hit -> ``suspect``/``rule_hit``; ML is not consulted (``ml_state`` is ``not_run``).
    * valid rule clear, then ML hit -> ``suspect``/``ml_hit``; ML clear -> ``no_signal``/``both_clear``;
      ML missing, errored, insufficient, disabled, malformed or marked not_run -> ``insufficient``/``ml_unusable``.
    * rule missing, errored, insufficient, disabled or malformed -> ``insufficient``/``rule_unusable``; an ML
      result is never used to rescue it (``ml_state`` is ``not_run``).

    ``window_verified`` only reports whether completeness was literally verified (True); it never changes
    the state.
    """
    verified = window_verified is True
    rule_state = rule_branch_state(rule)
    if rule_state == 'hit':
        state, reason, ml_state = 'suspect', 'rule_hit', 'not_run'
    elif rule_state == 'clear':
        ml_state = ml_branch_state(ml)
        if ml_state == 'hit':
            state, reason = 'suspect', 'ml_hit'
        elif ml_state == 'clear':
            state, reason = 'no_signal', 'both_clear'
        else:
            state, reason = 'insufficient', 'ml_unusable'
    else:
        state, reason, ml_state = 'insufficient', 'rule_unusable', 'not_run'
    return {'version': ROUTING_VERSION, 'state': state, 'reason': reason, 'rule_state': rule_state,
            'ml_state': ml_state, 'window_verified': verified}


def sequential_first_stage(rule, run_ml, *, window_verified: bool = False) -> tuple[object, dict]:
    """Producer entry point: return ``(ml_result, route)``, calling ``run_ml()`` only after a valid rule clear."""
    rule_state = rule_branch_state(rule)
    if rule_state == 'hit':
        ml = not_run_ml('rule_hit')
    elif rule_state == 'clear':
        ml = run_ml()
    else:
        ml = not_run_ml('rule_not_clear')
    return ml, route_first_stage(rule, ml, window_verified=window_verified)
