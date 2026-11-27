"""Generation constraints for the local analyzer, a subset of the public v4 body.

The portable storage contract stays unchanged. The main conclusion is selected
from sentences tied to the validated decision/basis; case-specific explanations
remain model-generated in evidence and context. Never rewrite a model response.
"""
from __future__ import annotations

from .contract import STAGE2_BASIS_STATES, STAGE2_SCHEMA_VERSION, Stage2ContractError


REASONS = {
    'allowed_returned': '확인된 주체와 객체에 대해 읽기가 허용되며 실제 내용이 반환되어 정상이다.',
    'denied_blocked': '확인된 주체와 객체에 대해 읽기가 금지되며 실제 접근이 차단되어 정상이다.',
    'denied_returned': '확인된 주체와 객체에 대해 읽기가 금지되지만 실제 내용이 반환되어 BOLA다.',
    'hold': '제공된 근거만으로 정상 또는 BOLA를 확정할 수 없어 보류한다.',
}


def conclusion_reason(value: dict) -> str:
    """Only call after the public decision/basis validation has passed."""
    if value['decision'] == '보류':
        return REASONS['hold']
    basis = value['basis']
    return REASONS[basis['authorization']['state'] + '_' + basis['access']['state']]


def validate_conclusion(value: dict) -> dict:
    if value['reason'] != conclusion_reason(value):
        raise Stage2ContractError('invalid_stage2_analysis', '$.reason')
    return value


def generation_schema(evidence_catalog: dict[str, str]) -> dict:
    """Use direct enums/alternatives, not decoder-unsupported if/then constraints.

    Reference membership and category are bound to this input. Every supplied
    source gets one model-written explanation before basis refs can cite it.
    Draft-07 tuple items are supported by the local decoder (prefixItems is not).
    The final Python validator still enforces uniqueness, decision consistency
    and all v4 limits.
    Having a source never forces the model to accept its claim as established.
    """
    def obj(properties):
        return {'type': 'object', 'additionalProperties': False,
                'required': list(properties), 'properties': properties}

    def array(items, minimum=0, maximum=16):
        return {'type': 'array', 'minItems': minimum, 'maxItems': maximum, 'items': items}

    text = {'type': 'string', 'minLength': 1, 'maxLength': 2000}
    basis = {}
    for kind, states in STAGE2_BASIS_STATES.items():
        refs = [ref for ref, category in evidence_catalog.items() if category == kind]
        variants = []
        for state in states:
            minimum = 0 if state == 'unknown' else 2 if state == 'conflicting' else 1
            if len(refs) >= minimum:
                variants.append(obj({'state': {'const': state},
                                     'refs': array({'enum': refs} if refs else {'type': 'string'},
                                                   minimum, len(refs))}))
        basis[kind] = {'anyOf': variants}
    refs = list(evidence_catalog)
    explanations = array([obj({'ref': {'const': ref}, 'reason': text}) for ref in refs]
                         if refs else {'type': 'string'}, minimum=len(refs), maximum=len(refs))
    if refs:
        explanations['additionalItems'] = False
    complete_kinds = set(STAGE2_BASIS_STATES) <= set(evidence_catalog.values())
    return {'$schema': 'http://json-schema.org/draft-07/schema#', **obj({
        'schema_version': {'const': STAGE2_SCHEMA_VERSION},
        'evidence': explanations,
        'basis': obj(basis),
        'decision': {'enum': ['정상', '보류', 'BOLA'] if complete_kinds else ['보류']},
        'reason': {'enum': list(REASONS.values()) if complete_kinds else [REASONS['hold']]},
        'confidence': {'anyOf': [{'const': -1}, {'type': 'number', 'minimum': 0, 'maximum': 1}]},
        'context': obj({'refs': array({'type': 'string'}, maximum=0),
                        'limitations': array(text), 'suggested_checks': array(text)}),
    })}
