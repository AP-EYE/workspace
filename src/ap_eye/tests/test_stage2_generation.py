"""Regression boundaries for grounded generation and contradictory summaries."""
from copy import deepcopy
import json
import unittest

from ap_eye.model.contract import Stage2ContractError, validate_stage2_analysis
from ap_eye.model.stage2 import catalog, prepare_input, render_stage2_prompt
from ap_eye.model.stage2_generation import conclusion_reason, generation_schema, validate_conclusion
from ap_eye.tests.test_stage2_contract import EVIDENCE_CATALOG, analysis

try:
    from jsonschema import Draft7Validator
except ImportError:
    Draft7Validator = None


class GenerationTests(unittest.TestCase):
    def test_all_conclusions_are_tied_to_the_validated_decision_and_basis(self):
        values = [analysis(decision) for decision in ('정상', 'BOLA', '보류')]
        blocked = analysis('정상')
        blocked['basis']['authorization']['state'] = 'denied'
        blocked['basis']['access']['state'] = 'blocked'
        values.append(blocked)
        for value in values:
            value['reason'] = conclusion_reason(value)
            validate_stage2_analysis(value, evidence_catalog=EVIDENCE_CATALOG)
            self.assertEqual(validate_conclusion(value), value)
            for other in values:
                if conclusion_reason(other) == value['reason']:
                    continue
                bad = {**value, 'reason': conclusion_reason(other)}
                with self.assertRaises(Stage2ContractError) as caught:
                    validate_conclusion(bad)
                self.assertEqual(caught.exception.path, '$.reason')

    def test_known_bad_normal_summary_remains_historical_but_cannot_be_new_success(self):
        value = analysis('정상')
        value['reason'] = 'BOLA 조건이 충족되었으며 권한이 거부되었지만 정상으로 판단됩니다.'
        # The published v4 storage format remains readable; the new analyzer is stricter.
        validate_stage2_analysis(value, evidence_catalog=EVIDENCE_CATALOG)
        with self.assertRaises(Stage2ContractError):
            validate_conclusion(value)
        self.assertIn('BOLA 조건', value['reason'])  # no silent replacement

    def test_prompt_binds_sources_without_expected_labels(self):
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'}, evidence=[
            {'ref': 'ev:auth:1', 'kind': 'authorization', 'text': 'An independent source.', 'source_ref': 'fixture:1'}])
        system, user = render_stage2_prompt(prepared)
        self.assertIn('authorization은 읽어도 되는지', system)
        self.assertIn('denied + returned -> BOLA', system)
        payload = json.loads(user)
        self.assertEqual(payload['input'], prepared)
        self.assertEqual(payload['output_schema'], generation_schema(catalog(prepared)))
        self.assertNotIn('expected', payload)

    @unittest.skipUnless(Draft7Validator, 'optional schema cross-check package required')
    def test_schema_binds_category_and_cardinality_but_allows_uncertainty(self):
        schema = generation_schema(EVIDENCE_CATALOG)
        Draft7Validator.check_schema(schema)
        validator = Draft7Validator(schema)
        value = analysis('BOLA')
        by_ref = {item['ref']: item for item in value['evidence']}
        value['evidence'] = [by_ref.get(ref, {'ref': ref, 'reason': '근거의 범위와 한계를 설명한다.'})
                             for ref in EVIDENCE_CATALOG]
        value['reason'] = conclusion_reason(value)
        validator.validate(value)
        for field in value['basis']:
            for state, refs in [('confirmed' if field in ('identity', 'object') else
                                 'denied' if field == 'authorization' else 'returned', []),
                                ('conflicting', [f'ev:{field}:1']),
                                (value['basis'][field]['state'], ['ev:many_objects'])]:
                bad = deepcopy(value)
                bad['basis'][field] = {'state': state, 'refs': refs}
                self.assertFalse(validator.is_valid(bad), (field, state, refs))
        unknown = analysis('보류')
        unknown['evidence'] = deepcopy(value['evidence'])
        unknown['reason'] = conclusion_reason(unknown)
        validator.validate(unknown)
        unknown['basis']['identity']['refs'] = ['ev:identity:1']
        validator.validate(unknown)
        unknown['basis']['identity']['refs'] = []
        unknown['confidence'] = 90
        self.assertFalse(validator.is_valid(unknown))
        unknown['confidence'] = -1
        # Source presence alone must not force confirmed/allowed/denied.
        unknown['basis']['authorization']['refs'] = ['ev:authorization:1']
        validator.validate(unknown)
        incomplete = deepcopy(unknown)
        incomplete['evidence'].pop()
        self.assertFalse(validator.is_valid(incomplete))
        duplicate = deepcopy(unknown)
        duplicate['evidence'][1] = deepcopy(duplicate['evidence'][0])
        self.assertFalse(validator.is_valid(duplicate))

    @unittest.skipUnless(Draft7Validator, 'optional schema cross-check package required')
    def test_no_sources_cannot_generate_confirmed_basis_or_references(self):
        value = analysis('보류')
        value['reason'] = conclusion_reason(value)
        value['evidence'] = []
        validator = Draft7Validator(generation_schema({}))
        validator.validate(value)
        value['basis']['authorization'] = {'state': 'denied', 'refs': []}
        self.assertFalse(validator.is_valid(value))


if __name__ == '__main__':
    unittest.main()
