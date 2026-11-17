"""Protect the independent review boundary, not the detector's chosen labels."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.tests import blind_review_stage2_memos as audit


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

    def test_all_labels_are_available_without_input_specific_expected_answer(self):
        from jsonschema import Draft202012Validator
        validator = Draft202012Validator(audit.schema(['R001']))
        for label in ('normal', 'hold', 'BOLA'):
            validator.validate({'reviews': [{'review_id': 'R001', 'label': label, 'objects': [],
                                             'reason': 'test', 'source_refs': [], 'limitations': []}]})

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


if __name__ == '__main__':
    unittest.main()
