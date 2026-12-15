from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.experiments import stage2_corrected_49 as replay
from ap_eye.experiments.table6_causal import canonical, file_digest
from ap_eye.model.stage2 import ANALYZER_VERSION


class CorrectedStage2ReplayTest(unittest.TestCase):
    def _write_json(self, path: Path, value) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')

    def _write_jsonl(self, path: Path, rows: list[dict]) -> None:
        path.write_bytes(b''.join(canonical(row) + b'\n' for row in rows))

    def _frozen(self, root: Path, *, scoring: bool = False, folder_name: str = 'inputs',
                marker: str = 'fixture') -> tuple[Path, list[str]]:
        _, case_ids = replay.load_cohort(replay.DEFAULT_COHORT)
        folder = root / folder_name
        folder.mkdir()
        rows = []
        records = []
        for position, case_id in enumerate(case_ids, 1):
            prepared = {'schema_version': marker, 'case': case_id}
            digest = replay._digest(prepared)
            rows.append({'case_id': case_id, 'input_sha256': digest, 'prepared_input': prepared})
            records.append({'position': position, 'case_id': case_id, 'input_sha256': digest,
                            'local_authorization_evidence': {}})
        self._write_jsonl(folder / 'inputs.jsonl', rows)
        lock = {'schema': replay.FREEZE_SCHEMA, 'cohort_id': 'fixture', 'case_count': replay.EXPECTED_CASES,
                'case_ids_sha256': replay.EXPECTED_IDS_SHA256, 'analyzer_version': ANALYZER_VERSION,
                'prefix_previews': False, 'inputs_sha256': file_digest(folder / 'inputs.jsonl'),
                'records': records}
        self._write_json(folder / 'inputs.lock.json', lock)
        if scoring:
            labels = ['bola'] * 23 + ['normal'] * 22 + ['pending'] * 4
            self._write_jsonl(folder / 'scoring.jsonl', [
                {'case_id': case_id, 'label': label} for case_id, label in zip(case_ids, labels)
            ])
            self._write_json(folder / 'freeze.json', {
                'schema': replay.FREEZE_SCHEMA, 'state': 'complete',
                'inputs_lock_sha256': file_digest(folder / 'inputs.lock.json'),
                'scoring_sha256': file_digest(folder / 'scoring.jsonl'),
            })
        return folder, case_ids

    def test_tracked_cohort_has_exact_order_and_distribution(self):
        cohort, case_ids = replay.load_cohort(replay.DEFAULT_COHORT)
        self.assertEqual(49, len(case_ids))
        self.assertEqual(replay.EXPECTED_IDS_SHA256, replay._ids_digest(case_ids))
        self.assertEqual({'bola': 23, 'normal': 22, 'pending': 4}, cohort['expected_labels'])

    def test_tracked_source_semantic_hashes_match_protocol(self):
        self.assertEqual(replay.EXPECTED_GT_CANONICAL_SHA256,
                         replay.canonical_jsonl_digest(replay.DEFAULT_GT))
        self.assertEqual(replay.EXPECTED_OWNERSHIP_CANONICAL_SHA256,
                         replay.canonical_json_digest(replay.DEFAULT_OWNERSHIP))

    def test_tampered_cohort_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'cohort.json'
            cohort = json.loads(replay.DEFAULT_COHORT.read_text(encoding='utf-8'))
            cohort['case_ids'][0] = '0' * 32
            self._write_json(path, cohort)
            with self.assertRaisesRegex(ValueError, 'cohort lock'):
                replay.load_cohort(path)

    def test_tampered_cohort_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'cohort.json'
            cohort = json.loads(replay.DEFAULT_COHORT.read_text(encoding='utf-8'))
            cohort['source_commit'] = '0000000'
            self._write_json(path, cohort)
            with self.assertRaisesRegex(ValueError, 'cohort lock'):
                replay.load_cohort(path)

    def test_cohort_semantic_lock_accepts_crlf_and_whitespace_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'cohort.json'
            cohort = json.loads(replay.DEFAULT_COHORT.read_text(encoding='utf-8'))
            formatted = json.dumps(cohort, ensure_ascii=False, sort_keys=False, indent=4) + '\n'
            path.write_bytes(formatted.replace('\n', '\r\n').encode('utf-8'))
            loaded, case_ids = replay.load_cohort(path)
            self.assertEqual(cohort, loaded)
            self.assertEqual(replay.EXPECTED_IDS_SHA256, replay._ids_digest(case_ids))

    def test_tracked_json_hashes_are_semantic_across_line_endings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            json_rows = [{'request_id': 'a', 'label': 'bola'}, {'request_id': 'b', 'label': 'normal'}]
            json_value = {'schema': 'fixture', 'rules': [{'path': 'owner.id'}]}
            jsonl_lf, jsonl_crlf = root / 'rows-lf.jsonl', root / 'rows-crlf.jsonl'
            json_lf, json_crlf = root / 'value-lf.json', root / 'value-crlf.json'
            jsonl_text = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in json_rows)
            json_text = json.dumps(json_value, ensure_ascii=False, indent=2) + '\n'
            jsonl_lf.write_bytes(jsonl_text.encode('utf-8'))
            jsonl_crlf.write_bytes(jsonl_text.replace('\n', '\r\n').encode('utf-8'))
            json_lf.write_bytes(json_text.encode('utf-8'))
            json_crlf.write_bytes(json_text.replace('\n', '\r\n').encode('utf-8'))
            self.assertEqual(replay.canonical_jsonl_digest(jsonl_lf),
                             replay.canonical_jsonl_digest(jsonl_crlf))
            self.assertEqual(replay.canonical_json_digest(json_lf), replay.canonical_json_digest(json_crlf))

    def test_freeze_rejects_prefix_preview_mode_before_reading_private_data(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
                os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '1'}):
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, 'prefix previews'):
                replay.freeze(private_bulk=root / 'missing.ndjson', output_dir=root / 'output')

    def test_public_error_fields_only_keep_contract_codes(self):
        self.assertEqual('model_timeout', replay._safe_code('model_timeout'))
        self.assertEqual({'code': 'invalid_stage2_json'}, replay._safe_validation_error(
            {'code': 'invalid_stage2_json', 'path': 'PRIVATE', 'message': 'PRIVATE'}))
        for value in ('PRIVATE', 'model_timeout PRIVATE', ['PRIVATE'], {}, None):
            self.assertIsNone(replay._safe_code(value))
            self.assertIsNone(replay._safe_validation_error({'code': value}))
            self.assertIsNone(replay._safe_telemetry([{'error_code': value}])[0]['error_code'])

    def test_score_redacts_legacy_error_fields(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            input_dir, _ = self._frozen(root, scoring=True)

            def analyzer(prepared, *, analysis_id, config):
                return {'result': {'status': 'error', 'error_code': 'PRIVATE'},
                        'model_calls': 1, 'elapsed_seconds': 0.01, 'analyzer_version': ANALYZER_VERSION,
                        'model_call_telemetry': [{'error_code': 'PRIVATE'}],
                        'validation_error': {'code': 'invalid_stage2_json', 'path': 'PRIVATE'}}

            with patch('builtins.print'):
                replay.run(input_dir=input_dir, output_dir=root / 'run', analyzer=analyzer,
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)
            path = root / 'run' / 'cases.jsonl'
            self.assertNotIn(b'PRIVATE', path.read_bytes())
            cases = replay._read_jsonl(path)
            cases[0].update(error_code='PRIVATE', validation_error={'code': 'PRIVATE'},
                            model_call_telemetry=[{'error_code': 'PRIVATE'}])
            self._write_jsonl(path, cases)
            manifest_path = root / 'run' / 'run.json'
            manifest = replay._read_json(manifest_path)
            manifest['cases_sha256'] = file_digest(path)
            self._write_json(manifest_path, manifest)
            replay.score(input_dir=input_dir, run_dir=root / 'run', output=root / 'summary.json')
            self.assertNotIn(b'PRIVATE', (root / 'summary.json').read_bytes())

    def test_run_reads_no_scoring_file_and_invokes_analyzer_once_per_case(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            input_dir, case_ids = self._frozen(root, scoring=True)
            opened = []
            original_open = Path.open

            def track_open(path, *args, **kwargs):
                opened.append(path)
                return original_open(path, *args, **kwargs)

            seen = []

            def analyzer(prepared, *, analysis_id, config):
                seen.append((analysis_id, prepared, config))
                return {'result': {'status': 'ok', 'analysis': {'decision': '보류'}, 'error_code': None},
                        'model_calls': 1, 'elapsed_seconds': 0.01,
                        'model_call_telemetry': [{'attempt': 1, 'elapsed_seconds': 0.01,
                                                  'outcome': 'accepted', 'error_code': None,
                                                  'input_tokens': 10, 'output_tokens': 5}],
                        'validation_error': None, 'analyzer_version': ANALYZER_VERSION}

            with patch('builtins.print'), patch.object(Path, 'open', track_open):
                manifest = replay.run(input_dir=input_dir, output_dir=root / 'run', analyzer=analyzer,
                                      model_probe=lambda endpoint, model: replay.MODEL_DIGEST)
            self.assertEqual('complete', manifest['state'])
            self.assertEqual(case_ids, [item[0] for item in seen])
            self.assertEqual(49, manifest['analyzer_invocations'])
            self.assertIn(input_dir / 'inputs.jsonl', opened)
            self.assertNotIn(input_dir / 'scoring.jsonl', opened)
            cases = replay._read_jsonl(root / 'run' / 'cases.jsonl')
            self.assertEqual(49, len(cases))
            self.assertNotIn('analysis', cases[0])
            self.assertNotIn('reason', cases[0])

    def test_run_rejects_non_protocol_endpoint_before_any_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_dir, _ = self._frozen(root)
            with self.assertRaisesRegex(ValueError, 'model endpoint'):
                replay.run(input_dir=input_dir, output_dir=root / 'run', endpoint='http://127.0.0.1:11434',
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)

    def test_tampered_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            input_dir, _ = self._frozen(root)
            with (input_dir / 'inputs.jsonl').open('ab') as stream:
                stream.write(b'{}\n')
            with self.assertRaisesRegex(ValueError, 'file hash'):
                replay.run(input_dir=input_dir, output_dir=root / 'run',
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)

    def test_run_records_analyzer_exception_as_incomplete(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            input_dir, _ = self._frozen(root)
            calls = 0

            def analyzer(prepared, *, analysis_id, config):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise RuntimeError('fixture failure')
                return {'result': {'status': 'ok', 'analysis': {'decision': '보류'}, 'error_code': None},
                        'model_calls': 1, 'elapsed_seconds': 0.01, 'model_call_telemetry': [],
                        'validation_error': None, 'analyzer_version': ANALYZER_VERSION}

            with patch('builtins.print'), self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                replay.run(input_dir=input_dir, output_dir=root / 'run', analyzer=analyzer,
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)
            manifest = replay._read_json(root / 'run' / 'run.json')
            self.assertEqual('incomplete', manifest['state'])
            self.assertEqual(1, manifest['completed_cases'])
            self.assertEqual(2, manifest['analyzer_invocations'])
            self.assertEqual('runner_exception:RuntimeError', manifest['error_code'])
            self.assertEqual(file_digest(root / 'run' / 'cases.jsonl'), manifest['cases_sha256'])
            with self.assertRaises(FileExistsError):
                replay.run(input_dir=input_dir, output_dir=root / 'run', analyzer=analyzer,
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)

    def test_score_opens_labels_only_after_complete_run(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            input_dir, case_ids = self._frozen(root, scoring=True)
            labels = ['BOLA'] * 23 + ['정상'] * 22 + ['보류'] * 4
            answer = dict(zip(case_ids, labels))

            def analyzer(prepared, *, analysis_id, config):
                return {'result': {'status': 'ok', 'analysis': {'decision': answer[analysis_id]}, 'error_code': None},
                        'model_calls': 0, 'elapsed_seconds': 0.01, 'model_call_telemetry': [],
                        'validation_error': None, 'analyzer_version': ANALYZER_VERSION}

            with patch('builtins.print'):
                replay.run(input_dir=input_dir, output_dir=root / 'run', analyzer=analyzer,
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)
            summary = replay.score(input_dir=input_dir, run_dir=root / 'run', output=root / 'summary.json')
            self.assertEqual(49, summary['exact_match'])
            self.assertEqual(1.0, summary['exact_match_rate'])
            self.assertEqual(49, summary['unique_input_sha256'])
            self.assertEqual(0, summary['model_calls'])
            with (input_dir / 'scoring.jsonl').open('ab') as stream:
                stream.write(b'{}\n')
            with self.assertRaisesRegex(ValueError, 'scoring key'):
                replay.score(input_dir=input_dir, run_dir=root / 'run', output=root / 'tampered.json')

    def test_score_rejects_run_from_another_valid_input_lock(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            first, _ = self._frozen(root, scoring=True, folder_name='first', marker='first')
            second, _ = self._frozen(root, scoring=True, folder_name='second', marker='second')

            def analyzer(prepared, *, analysis_id, config):
                return {'result': {'status': 'ok', 'analysis': {'decision': '보류'}, 'error_code': None},
                        'model_calls': 0, 'elapsed_seconds': 0.01, 'model_call_telemetry': [],
                        'validation_error': None, 'analyzer_version': ANALYZER_VERSION}

            with patch('builtins.print'):
                replay.run(input_dir=first, output_dir=root / 'run', analyzer=analyzer,
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)
            with self.assertRaisesRegex(ValueError, 'run input lock'):
                replay.score(input_dir=second, run_dir=root / 'run', output=root / 'summary.json')

    def test_score_rejects_tampered_case_input_hash(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'AP_EYE_STAGE2_PREFIX_PREVIEWS': '0'}):
            root = Path(temporary)
            input_dir, _ = self._frozen(root, scoring=True)

            def analyzer(prepared, *, analysis_id, config):
                return {'result': {'status': 'ok', 'analysis': {'decision': '보류'}, 'error_code': None},
                        'model_calls': 0, 'elapsed_seconds': 0.01, 'model_call_telemetry': [],
                        'validation_error': None, 'analyzer_version': ANALYZER_VERSION}

            with patch('builtins.print'):
                replay.run(input_dir=input_dir, output_dir=root / 'run', analyzer=analyzer,
                           model_probe=lambda endpoint, model: replay.MODEL_DIGEST)
            cases = replay._read_jsonl(root / 'run' / 'cases.jsonl')
            cases[0]['input_sha256'] = '0' * 64
            (root / 'run' / 'cases.jsonl').unlink()
            self._write_jsonl(root / 'run' / 'cases.jsonl', cases)
            manifest = replay._read_json(root / 'run' / 'run.json')
            manifest['cases_sha256'] = file_digest(root / 'run' / 'cases.jsonl')
            (root / 'run' / 'run.json').unlink()
            self._write_json(root / 'run' / 'run.json', manifest)
            with self.assertRaisesRegex(ValueError, 'case input hashes'):
                replay.score(input_dir=input_dir, run_dir=root / 'run', output=root / 'summary.json')


if __name__ == '__main__':
    unittest.main()
