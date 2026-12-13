"""Sequential rule-then-ML routing of one analysis window into the 2nd-stage LLM.

Pure and server-derived: the route is computed from the stored rule result and ML result, never accepted
from a client. The rule is judged first. A valid rule hit goes straight to the 2nd stage and ML is not run
(stored as an explicit ``not_run`` marker, never as a clear). Only a valid rule clear lets ML run: an ML hit
is a suspect, a valid ML clear is "no signal". A rule that is missing, errored, insufficient, disabled or
malformed holds the window without running ML; so does ML that is unusable after a rule clear. Never clear.

``window_verified`` is provenance metadata, not a condition for routing. A valid rule clear followed by a
valid ML clear is ``no_signal`` regardless of that metadata; it means screening found nothing in the
observed input, not proof of authorization safety or absence of BOLA. An ML anomaly is only a screening signal.

Request screening (#312, optional ``screen``): counts of the window's requests that passed the per-request rule
prefilter (``prefilter_passed``) and of those Jev did not call normal or whose owner is someone else
(``jev_kept``). After a valid rule clear, a window with no prefilter-passed request is ``no_signal`` without
running ML. When ML hits or is unusable, the window goes to stage 2 only if ``jev_kept`` > 0, else ``no_signal``.
An ML clear stays ``no_signal``. Without ``screen`` routing is unchanged.
"""
from __future__ import annotations

from math import isfinite

ROUTING_VERSION = 'ap-eye.first-stage-routing/3'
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


def screen_state(screen) -> str | None:
    """None (not configured) | dropped | kept | normal; a malformed screen is treated as not configured."""
    if not isinstance(screen, dict) or not all(type(screen.get(k)) is int and screen[k] >= 0
                                                for k in ('prefilter_passed', 'jev_kept')):
        return None
    if screen['prefilter_passed'] == 0:
        return 'dropped'
    return 'kept' if screen['jev_kept'] else 'normal'


def route_first_stage(rule, ml, *, window_verified: bool = False, semif_owner_hit: bool = False,
                      screen=None) -> dict:
    """Return {version, state, reason, rule_state, ml_state, window_verified}.

    The rule is always judged first. A valid rule hit goes straight to stage 2 as ``rule_hit``. After a valid rule
    clear, a SemIf owner-rule hit goes straight to stage 2 as ``semif_owner_hit``; otherwise ML runs. An unusable
    rule cannot be rescued by either signal. Window verification records provenance, not a routing gate.
    """
    verified = window_verified is True
    rule_state = rule_branch_state(rule)
    screened = screen_state(screen)
    if rule_state == 'hit':
        state, reason, ml_state = 'suspect', 'rule_hit', 'not_run'
    elif rule_state == 'clear' and semif_owner_hit:
        state, reason, ml_state = 'suspect', 'semif_owner_hit', 'not_run'
    elif rule_state == 'clear' and screened == 'dropped':
        state, reason, ml_state = 'no_signal', 'prefilter_drop', 'not_run'
    elif rule_state == 'clear':
        ml_state = ml_branch_state(ml)
        if ml_state != 'clear' and screened is not None:
            # #312: ML hit or unusable (e.g. another app's API) goes on to Jev / requester-owner facts.
            state, reason = ('suspect', 'jev_kept') if screened == 'kept' else ('no_signal', 'jev_normal')
        elif ml_state == 'hit':
            state, reason = 'suspect', 'ml_hit'
        elif ml_state == 'clear':
            state, reason = 'no_signal', 'both_clear'
        else:
            state, reason = 'insufficient', 'ml_unusable'
    elif screened == 'dropped':  # #312: rule unusable (API outside the ownership config) -> prefilter / Jev decide
        state, reason, ml_state = 'no_signal', 'prefilter_drop', 'not_run'
    elif screened is not None:
        ml_state = 'not_run'
        state, reason = ('suspect', 'jev_kept') if screened == 'kept' else ('no_signal', 'jev_normal')
    else:
        state, reason, ml_state = 'insufficient', 'rule_unusable', 'not_run'
    result = {'version': ROUTING_VERSION, 'state': state, 'reason': reason, 'rule_state': rule_state,
              'ml_state': ml_state, 'window_verified': verified}
    if reason == 'semif_owner_hit':
        result['semif_owner_hit'] = True
    if screened is not None:
        result['screen'] = {'state': screened, 'prefilter_passed': screen['prefilter_passed'],
                            'jev_kept': screen['jev_kept']}
    return result


def sequential_first_stage(rule, run_ml, *, window_verified: bool = False,
                           semif_owner_hit: bool = False, screen=None) -> tuple[object, dict]:
    """Producer entry point: return ``(ml_result, route)``, calling ``run_ml()`` only after a valid rule clear."""
    rule_state = rule_branch_state(rule)
    if rule_state == 'hit':
        ml = not_run_ml('rule_hit')
    elif rule_state == 'clear' and semif_owner_hit:
        ml = not_run_ml('semif_owner_hit')
    elif rule_state == 'clear' and screen_state(screen) == 'dropped':
        ml = not_run_ml('prefilter_drop')
    elif rule_state == 'clear':
        ml = run_ml()
    else:
        ml = not_run_ml('rule_not_clear')
    return ml, route_first_stage(rule, ml, window_verified=window_verified,
                                 semif_owner_hit=semif_owner_hit, screen=screen)
