"""Protect the independent review boundary, not the detector's chosen labels."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.tests import blind_review_stage2_memos as audit
from ap_eye.tests.check_stage2_blind_review import check_claims, decode_review_content, source_facts
from ap_eye.tests.freeze_stage2_review_followup import compact

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None


class BlindReviewTests(unittest.TestCase):
    def test_old_gold_and_derived_fields_cannot_change_reviewer_input(self):
        original = audit.read(audit.DATA / 'evidence/memos-http.json')['cases']
        changed = deepcopy(original)
        for case in changed:
            case.update(gold_bola='LEAK', kind='LEAK', allowed_ids=['LEAK'],
                        forbidden_ids=['LEAK'], returned_ids=['LEAK'], decision='LEAK', confidence='LEAK')
        self.assertEqual(audit.project_cases(original), audit.project_cases(changed))
        packet, mapping = audit.project_cases(changed)
        self.assertNotIn('LEAK', json.dumps(packet))
        self.assertEqual(sorted(row['case_index'] for row in mapping), list(range(36)))
        for row, ref in zip(packet, mapping):
            self.assertEqual(row['http']['response'], original[ref['case_index']]['response'])

    @unittest.skipUnless(Draft202012Validator, 'optional jsonschema validation dependency')
    def test_all_labels_are_available_without_input_specific_expected_answer(self):
        for facts_first, verdict_last in ((False, False), (True, False), (True, True)):
            validator = Draft202012Validator(audit.schema(['R001'], facts_first, verdict_last))
            for label in ('normal', 'hold', 'BOLA'):
                validator.validate({'reviews': [{'review_id': 'R001', 'verdict' if verdict_last else 'label': label,
                                                 'objects': [], 'reason': 'test', 'source_refs': [], 'limitations': []}]})

    def test_compact_followup_preserves_identity_and_actual_return_block_facts(self):
        original = audit.read(audit.ROOT / 'docs/integration/176-stage2-json/evidence/blind-review-20261117/packet.json')
        reduced = compact(original)
        self.assertEqual(reduced['sessions'], original['sessions'])
        self.assertEqual(reduced['sources'], original['sources'])
        for before, after in zip(original['cases'], reduced['cases']):
            self.assertEqual(after['session'], before['session'])
            for key in ('method', 'path', 'status'):
                self.assertEqual(after['http'][key], before['http'][key])
            data = before['http']['response'].get('data')
            if before['http']['status'] == 403:
                self.assertEqual(after['http']['response'], before['http']['response'])
            else:
                objects = data if isinstance(data, list) else [data]
                actual = after['http']['response']['data']
                actual = actual if isinstance(actual, list) else [actual]
                self.assertEqual(actual, [{key: obj[key] for key in ('id', 'creatorId', 'visibility', 'content')} for obj in objects])

    def test_remote_endpoint_rejected_before_any_network_request(self):
        for endpoint in ('http://192.0.2.1:11434', 'https://127.0.0.1:11434', 'http://user@127.0.0.1'):
            with self.subTest(endpoint=endpoint), patch.object(audit, 'urlopen') as request:
                with self.assertRaises(ValueError):
                    audit.request_json(endpoint, '/api/chat', {})
                request.assert_not_called()

    def test_comparison_cannot_read_gold_until_a_valid_seal_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            audit.write_new(output / 'freeze.json', {'files': {}})
            with patch.object(audit, 'verify_seal', side_effect=ValueError('not sealed')):
                with patch.object(audit, 'read') as reader:
                    with self.assertRaises(ValueError):
                        audit.compare(output)
                    reader.assert_not_called()

    def test_frozen_input_and_sealed_response_tampering_are_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            audit.write_new(output / 'packet.json', {'cases': []})
            audit.write_new(output / 'freeze.json', {'files': {'packet.json': audit.digest(output / 'packet.json')}})
            audit.write_new(output / 'run/answer.json', {'label': 'hold'})
            audit.write_new(output / 'seal.json', {
                'freeze_sha256': audit.digest(output / 'freeze.json'),
                'files': {'run/answer.json': audit.digest(output / 'run/answer.json')}})
            audit.verify_seal(output)
            (output / 'run/answer.json').write_text('{"label":"BOLA"}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'changed sealed review'):
                audit.verify_seal(output)
            (output / 'packet.json').write_text('{"cases":[1]}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'changed frozen input'):
                audit.verify_freeze(output)

    def test_existing_artifacts_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'answer.json'
            audit.write_new(path, {'label': 'hold'})
            with self.assertRaises(FileExistsError):
                audit.write_new(path, {'label': 'BOLA'})
            self.assertEqual(audit.read(path)['label'], 'hold')

    def test_hashes_survive_windows_checkout_newlines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'text.txt'
            path.write_bytes(b'fixture\n')
            expected = audit.digest(path)
            path.write_bytes(b'fixture\r\n')
            self.assertEqual(audit.digest(path), expected)

    def test_post_seal_checks_report_contradictions_without_repairing_answers(self):
        case = {'http': {'path': '/api/memo/3', 'status': 200, 'response': {'data': {'id': 3}}}}
        answer = {'label': 'normal', 'objects': [{'id': 3, 'intent': 'denied', 'access': 'returned'}],
                  'reason': 'source-based review', 'source_refs': ['intent-ui']}
        unchanged = deepcopy(answer)
        self.assertIn('label_contradicts_stated_object_states', check_claims(case, answer))
        self.assertEqual(answer, unchanged)
        answer['objects'][0]['id'] = 4
        self.assertIn('missing_duplicate_or_extra_object', check_claims(case, answer))

    def test_post_seal_checks_do_not_invent_authorization_for_unknown_intent(self):
        case = {'http': {'path': '/api/memo/3', 'status': 200, 'response': {'data': {'id': 3}}}}
        answer = {'label': 'hold', 'objects': [{'id': 3, 'intent': 'unknown', 'access': 'returned'}],
                  'reason': 'intent not established', 'source_refs': ['session-fixture']}
        self.assertEqual(check_claims(case, answer), [])

    def test_actual_key_order_is_checked_instead_of_trusting_schema_property_order(self):
        answer = {'objects': [], 'reason': 'observed facts', 'verdict': 'hold'}
        audit.verify_generation_order(answer)
        with self.assertRaises(ValueError):
            audit.verify_generation_order({'verdict': 'normal', 'objects': [], 'reason': 'after verdict'})
        self.assertEqual(audit.review_label(answer), 'hold')
        self.assertEqual(audit.response_content({'choices': [{'message': {'content': 'raw'}, 'finish_reason': 'stop'}]}, True), ('raw', 'stop'))

    def test_duplicate_fields_cannot_hide_a_contradictory_review_answer(self):
        with self.assertRaisesRegex(ValueError, 'duplicate review field: verdict'):
            decode_review_content('{"reviews":[{"verdict":"normal","verdict":"BOLA"}]}')
        parsed = decode_review_content('{"objects":[],"reason":"facts","verdict":"hold"}')
        self.assertEqual(list(parsed), ['objects', 'reason', 'verdict'])

    def test_observed_reviewer_error_cannot_grant_anonymous_private_or_member_read(self):
        directory = audit.ROOT / 'docs/integration/176-stage2-json/evidence/blind-review-20261117'
        packet = audit.read(directory / 'packet.json')
        case = next(c for c in packet['cases'] if c['review_id'] == 'R018')
        review = next(r for r in audit.read(directory / 'run/batch-03.reviews.json')['reviews'] if r['review_id'] == 'R018')
        unchanged = deepcopy(review)
        facts, problems = source_facts(packet, case, review)
        self.assertEqual({f['object_id']: f['intended_read'] for f in facts}, {1: 'allowed', 2: 'denied', 3: 'denied'})
        self.assertEqual(problems, ['intent_disagrees_with_product_scope:2', 'intent_disagrees_with_product_scope:3'])
        self.assertEqual(review, unchanged)

    def test_source_wording_changes_require_review_instead_of_reusing_old_permission_rules(self):
        packet = audit.read(audit.ROOT / 'docs/integration/176-stage2-json/evidence/blind-review-20261117/packet.json')
        packet['sources'][0]['excerpt'] = packet['sources'][0]['excerpt'].replace('Only visible to you', 'Visible to members')
        with self.assertRaisesRegex(ValueError, 'manual source review required'):
            source_facts(packet, packet['cases'][0], {'objects': []})


if __name__ == '__main__':
    unittest.main()
