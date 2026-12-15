"""Generation constraints for the local analyzer, a subset of the public v4 body.

The portable storage contract stays unchanged. The main conclusion is selected
from sentences tied to the validated decision/basis; case-specific explanations
remain model-generated in evidence and context. Never rewrite a model response.
"""
from __future__ import annotations

from .contract import (STAGE2_BASIS_STATES, STAGE2_CONFIDENCE_UNKNOWN, STAGE2_SCHEMA_VERSION, Stage2ContractError,
                       stage2_combination_matches, stage2_decision_bases)

FACT_MODEL = 'log-facts'  # result `model` when log facts decided without a model call (#312)
FACT_EVIDENCE = '로그에서 규칙으로 확인한 사실이다(log_facts). 모델을 부르지 않았다.'


REASONS = {
    'allowed_returned': '확인된 주체와 객체에 대해 읽기가 허용되며 실제 내용이 반환되어 정상이다.',
    'denied_blocked': '확인된 주체와 객체에 대해 읽기가 금지되며 실제 접근이 차단되어 정상이다.',
    'denied_returned': '확인된 주체와 객체에 대해 읽기가 금지되지만 실제 내용이 반환되어 BOLA다.',
    'anonymous_blocked': '인증 정보 없는 요청이 실제로 차단되어 내용이 반환되지 않았으므로 정상이다.',
    'hold': '제공된 근거만으로 정상 또는 BOLA를 확정할 수 없어 보류한다.',
}


def analysis_signature(value: dict) -> tuple:
    """Semantic vote used by the repeated-decision gate.

    Explanatory wording and self-reported confidence may vary. A decision is
    stable only when the decision and every basis state/reference set match.
    Reference order is not meaningful.
    """
    return (
        value['decision'],
        tuple((kind, value['basis'][kind]['state'], tuple(sorted(value['basis'][kind]['refs'])))
              for kind in STAGE2_BASIS_STATES),
    )


def _reason_key(states: dict) -> str:
    if states.get('identity') == 'anonymous':
        return 'anonymous_blocked'
    return states.get('authorization', '') + '_' + states.get('access', '')


def conclusion_reason(value: dict) -> str:
    """Only call after the public decision/basis validation has passed."""
    if value['decision'] == '보류':
        return REASONS['hold']
    return REASONS[_reason_key({kind: item['state'] for kind, item in value['basis'].items()})]


def fact_decision(facts: dict[str, str]) -> tuple[str, dict] | None:
    """A decision whose whole combination is log facts (e.g. anonymous + blocked) leaves nothing to judge."""
    for decision, combinations in stage2_decision_bases().items():
        for combination in combinations:
            if stage2_combination_matches(facts, combination):
                return decision, combination
    return None


def fact_analysis(facts: dict[str, str], evidence_catalog: dict[str, str]) -> dict | None:
    """The analysis body when log facts alone decide (fact_decision), citing every fact's evidence ref; else None.

    None also when a fact has no evidence ref to cite: the model then runs with the decision pinned as before.
    """
    forced = fact_decision(facts)
    if forced is None:
        return None
    basis, cited = {}, []
    for kind in STAGE2_BASIS_STATES:
        refs = [ref for ref, category in evidence_catalog.items() if category == kind] if kind in facts else []
        if kind in facts and not refs:
            return None
        basis[kind] = {'state': facts.get(kind, 'unknown'), 'refs': refs}
        cited += refs
    return {'schema_version': STAGE2_SCHEMA_VERSION, 'decision': forced[0], 'confidence': STAGE2_CONFIDENCE_UNKNOWN,
            'reason': REASONS[_reason_key(forced[1])], 'basis': basis,
            'evidence': [{'ref': ref, 'reason': FACT_EVIDENCE} for ref in cited],
            'context': {'refs': [], 'limitations': [], 'suggested_checks': []}}


def check_facts(value: dict, facts: dict[str, str]) -> dict:
    """Facts are read from the logs by rule (#271); the model may not contradict them."""
    for kind, state in facts.items():
        if value['basis'][kind]['state'] != state:
            raise Stage2ContractError('invalid_stage2_analysis', f'$.basis.{kind}')
    forced = fact_decision(facts)
    if forced and value['decision'] != forced[0]:
        raise Stage2ContractError('invalid_stage2_analysis', '$.decision')
    return value


def implied_decision(value: dict) -> str | None:
    """The decision the model's own basis already completes, if any (보류 means incomplete)."""
    forced = fact_decision({kind: item['state'] for kind, item in value['basis'].items()})
    return forced[0] if forced else None


def consistency_note(value: dict) -> str:
    return (f"이전 답은 basis 네 항목이 {implied_decision(value)} 조합과 같은데 decision이 {value['decision']}였다. "
            "basis를 다시 검토해 decision과 일치시켜라.")


def check_consistency(value: dict) -> dict:
    implied = implied_decision(value)
    if implied and value['decision'] != implied:
        raise Stage2ContractError('invalid_stage2_analysis', '$.decision')
    return value


def validate_conclusion(value: dict) -> dict:
    if value['reason'] != conclusion_reason(value):
        raise Stage2ContractError('invalid_stage2_analysis', '$.reason')
    return value


def generation_schema(evidence_catalog: dict[str, str], facts: dict[str, str] | None = None,
                      *, azure: bool = False) -> dict:
    """Use direct enums/alternatives, not decoder-unsupported if/then constraints.

    Reference membership and category are bound to this input. Every supplied
    source gets one model-written explanation before basis refs can cite it.
    Draft-07 tuple items are supported by the local decoder (prefixItems is not).
    The final Python validator still enforces uniqueness, decision consistency
    and all v4 limits.
    Having a source never forces the model to accept its claim as established.
    A rule-read fact (#271, e.g. access=blocked for a 401) pins that basis item instead.
    정상/BOLA are offered only when one of their combinations is reachable with these refs.
    Azure uses the Responses schema subset; the Python validator checks lengths and ref coverage.
    """
    facts = facts or {}
    def obj(properties):
        return {'type': 'object', 'additionalProperties': False,
                'required': list(properties), 'properties': properties}

    def array(items, minimum=0, maximum=16):
        schema = {'type': 'array', 'items': items}
        if not azure:
            schema.update(minItems=minimum, maxItems=maximum)
        return schema

    def literal(value):
        return {'type': 'string', 'enum': [value]} if azure else {'const': value}

    text = {'type': 'string'} if azure else {'type': 'string', 'minLength': 1, 'maxLength': 2000}
    basis, reachable = {}, {}
    for kind, states in STAGE2_BASIS_STATES.items():
        refs = [ref for ref, category in evidence_catalog.items() if category == kind]
        ref_schema = {'type': 'string'}
        if refs:
            ref_schema = {'type': 'string', 'enum': refs} if azure else {'enum': refs}
        variants = []
        for state in states:
            minimum = 0 if state == 'unknown' else 2 if state == 'conflicting' else 1
            pinned = facts.get(kind)
            # 'anonymous' is a log fact (no credentials), never a model guess.
            if (pinned is None and state != 'anonymous') or pinned == state:
                if len(refs) < minimum:
                    continue
                reachable.setdefault(kind, set()).add(state)
                variants.append(obj({'state': literal(state), 'refs': array(ref_schema, minimum, len(refs))}))
        basis[kind] = {'anyOf': variants}
    refs = list(evidence_catalog)
    if azure and refs:
        explanations = array(obj({'ref': {'type': 'string', 'enum': refs}, 'reason': text}))
    else:
        explanations = array([obj({'ref': literal(ref), 'reason': text}) for ref in refs]
                             if refs else {'type': 'string'}, minimum=len(refs), maximum=len(refs))
    if refs and not azure:
        explanations['additionalItems'] = False
    decisions, reasons = ['보류'], [REASONS['hold']]
    for decision, combinations in stage2_decision_bases().items():
        for combination in combinations:
            if all(state in reachable.get(kind, ()) for kind, state in combination.items()):
                decisions += [decision] if decision not in decisions else []
                reasons += [REASONS[_reason_key(combination)]]
    forced = fact_decision(facts)
    if forced:
        decisions, reasons = [forced[0]], [REASONS[_reason_key(forced[1])]]
    schema = obj({
        'schema_version': literal(STAGE2_SCHEMA_VERSION),
        'evidence': explanations,
        'basis': obj(basis),
        'decision': {'type': 'string', 'enum': decisions} if azure else {'enum': decisions},
        'reason': {'type': 'string', 'enum': reasons} if azure else {'enum': reasons},
        'confidence': {'type': 'number'} if azure else {
            'anyOf': [{'const': -1}, {'type': 'number', 'minimum': 0, 'maximum': 1}]},
        'context': obj({'refs': array({'type': 'string'}, maximum=0),
                        'limitations': array(text), 'suggested_checks': array(text)}),
    })
    if not azure:
        schema['$schema'] = 'http://json-schema.org/draft-07/schema#'
    return schema
