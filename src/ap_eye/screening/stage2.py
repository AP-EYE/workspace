"""Versioned #176 handoff for the common #172 first-stage result.

The old research handoff remains readable. Product integrations use this path
and preserve the original first-stage output and the actual LLM call count.
"""
from copy import deepcopy

from ap_eye.model.stage2 import _FROM_ENV, analyze_stage2, first_stage_state, prepare_input, prepare_session_input
from ap_eye.model.stage2_generation import FACT_MODEL


def handoff_stage2(first_stage, *, analysis_id=None, evidence=(), session_events=None, backend=None, config=None,
                   ownership=_FROM_ENV):
    state = first_stage_state(first_stage)
    run = None
    if state in ('suspect', 'insufficient'):
        prepared = (prepare_session_input(first_stage, evidence=evidence, events=session_events, ownership=ownership)
                    if session_events is not None
                    else prepare_input(first_stage, evidence=evidence))
        run = analyze_stage2(prepared, analysis_id=analysis_id, backend=backend, config=config)
    result = run['result'] if run else None
    body = result['analysis'] if result and result['status'] == 'ok' else None
    return {'schema_version': 'screening-handoff/1', 'analysis_id': analysis_id,
            'first_stage_state': state, 'first_stage': deepcopy(first_stage),
            'model_calls': run['model_calls'] if run else 0, 'ai_explanation': result,
            'decision_gate': deepcopy(run.get('decision_gate')) if run else None,
            'judgment': {'verdict': body['decision'], 'reason': body['reason'], 'confidence': body['confidence'],
                         'evidence_refs': [item['ref'] for item in body['evidence']],
                         'source': 'log_facts' if result.get('model') == FACT_MODEL else 'llm'} if body else None}
