"""Rule OR ML routing of one analysis window into the 2nd-stage LLM.

Pure and server-derived: the route is computed from the stored rule result and ML result, never
accepted from a client. A hit on either branch is a suspect; "no signal" needs BOTH branches to be
valid, explicit clears. Anything else (missing, errored, disabled, unsupported, insufficient or
malformed branch) is held as insufficient: never clear.

``window_verified`` is recorded metadata only: an ingestion-completeness watermark is not required for
two valid clears, and it is never invented. "No signal" means screening found nothing; it is not proof
of authorization safety or of the absence of BOLA. An ML anomaly is only a screening signal.
"""
from __future__ import annotations

from math import isfinite

ROUTING_VERSION = 'ap-eye.first-stage-routing/1'
ML_STATUS_STATES = {'insufficient_data': 'insufficient', 'error': 'error', 'unavailable': 'unavailable',
                    'disabled': 'disabled'}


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


def route_first_stage(rule, ml, *, window_verified: bool = False) -> dict:
    """Return {version, state, reason, rule_state, ml_state, window_verified}.

    state: ``suspect`` (any hit) | ``no_signal`` (both explicit clears, whatever the window
    completeness) | ``insufficient`` (hold). ``window_verified`` only reports whether completeness was
    literally verified (True); it never changes the state.
    """
    verified = window_verified is True
    rule_state, ml_state = rule_branch_state(rule), ml_branch_state(ml)
    if rule_state == 'hit' or ml_state == 'hit':
        state = 'suspect'
        reason = 'rule_and_ml_hit' if rule_state == ml_state else 'rule_hit' if rule_state == 'hit' else 'ml_hit'
    elif rule_state == 'clear' and ml_state == 'clear':
        state, reason = 'no_signal', 'both_clear'
    else:
        state, reason = 'insufficient', 'branch_unusable'
    return {'version': ROUTING_VERSION, 'state': state, 'reason': reason, 'rule_state': rule_state,
            'ml_state': ml_state, 'window_verified': verified}
