"""Contract and fail-closed checks for the paid hosted pilot (no network)."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError

from ap_eye.research import jev_probe as probe


class JevProbeTests(unittest.TestCase):
    def test_payload_excludes_evaluation_metadata(self):
        record = json.loads(probe.SOURCE.read_text(encoding='utf-8').splitlines()[0])
        row = dict(record['row'], expected='secret-label', decision='secret-decision')
        payload = probe.payload_for(row)
        self.assertEqual(payload['state'], row['state'])
        self.assertEqual(payload['questions']['screening']['instructions'], row['question'])
        self.assertEqual(list(payload['questions']['screening']['criteria']),
                         [option['id'] for option in row['options']])
        self.assertNotIn('secret-', json.dumps(payload))
        self.assertEqual(set(payload), {'model', 'state', 'questions'})

    def test_usage_and_probabilities_must_be_valid(self):
        data = {'model': probe.MODEL, 'answers': {'screening': {
            'type': 'choice', 'choice': 'normal',
            'probabilities': {'normal': .9, 'suspect': .08, 'insufficient': .02}}},
            'usage': {'input_tokens': 123, 'output_tokens': 0}}
        self.assertEqual(probe.read_answer(data)[2], 123)
        data['usage']['input_tokens'] = None
        with self.assertRaises(ValueError):
            probe.read_answer(data)
        data['usage']['input_tokens'] = 123
        data['answers']['screening']['probabilities']['normal'] = float('nan')
        with self.assertRaises(ValueError):
            probe.read_answer(data)

    def test_dry_run_sends_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'prepared'
            with patch('sys.argv', ['probe', '--output', str(out)]), \
                    patch.object(probe, 'build_opener') as network, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(probe.main(), 0)
                network.assert_not_called()
            manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['selected'], 2)
            self.assertEqual(manifest['attempted'], 0)
            self.assertEqual(manifest['status'], 'prepared_not_executed')

    def test_auth_failure_stops_after_one_request_without_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'failure'
            opener = MagicMock()
            opener.open.side_effect = HTTPError(probe.ENDPOINT, 401, 'no', {}, None)
            with patch('sys.argv', ['probe', '--output', str(out), '--execute']), \
                    patch.dict('os.environ', {'TYPESAFE_API_KEY': 'test-private-key'}), \
                    patch.object(probe, 'build_opener', return_value=opener), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(probe.main(), 1)
            self.assertEqual(opener.open.call_count, 1)
            saved = (out / 'manifest.json').read_text(encoding='utf-8')
            self.assertNotIn('test-private-key', saved)
            manifest = json.loads(saved)
            self.assertEqual(manifest['successful'], 0)
            self.assertEqual(manifest['status'], 'stopped')
            self.assertEqual(manifest['unaccounted_attempts'], 1)

    def test_successful_responses_preserve_usage_and_comparison(self):
        data = {'model': probe.MODEL, 'answers': {'screening': {
            'type': 'choice', 'choice': 'suspect', 'confidence': .8,
            'probabilities': {'normal': .1, 'suspect': .8, 'insufficient': .1}}},
            'usage': {'input_tokens': 1000, 'output_tokens': 7}}
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'success'
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps(data).encode()
            opener = MagicMock()
            opener.open.return_value = response
            with patch('sys.argv', ['probe', '--output', str(out), '--execute']), \
                    patch.dict('os.environ', {'TYPESAFE_API_KEY': 'test-private-key'}), \
                    patch.object(probe, 'build_opener', return_value=opener), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(probe.main(), 0)
            manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['successful'], 2)
            self.assertEqual(manifest['unaccounted_attempts'], 0)
            self.assertEqual(manifest['known_input_tokens'], 2000)
            self.assertAlmostEqual(manifest['estimated_known_usage_usd'], .000084)
            results = [json.loads(line) for line in (out / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([r['case_id'] for r in results], ['usual', 'large-response'])
            self.assertTrue(all(r['jev_review_at_005'] for r in results))


if __name__ == '__main__':
    unittest.main()
