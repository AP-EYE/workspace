import json
from pathlib import Path
import tempfile
import unittest

from ap_eye.experiments.stage2_model_compare import (
    EvaluationError, ProviderReply, build_schedule, canonical, digest, load_cohort,
    run_experiment, score_experiment,
)
from ap_eye.model.contract import STAGE2_SCHEMA_VERSION
from ap_eye.model.stage2_generation import REASONS


HOLD = json.dumps({
    'schema_version': STAGE2_SCHEMA_VERSION,
    'evidence': [],
    'basis': {kind: {'state': 'unknown', 'refs': []}
              for kind in ('identity', 'object', 'authorization', 'access')},
    'decision': '보류', 'reason': REASONS['hold'], 'confidence': -1,
    'context': {'refs': [], 'limitations': ['확정에 필요한 인가 근거가 없다.'], 'suggested_checks': []},
}, ensure_ascii=False)


class FakeProvider:
    def __init__(self, name, fail_on=()):
        self.name, self.fail_on, self.calls = name, set(fail_on), 0

    def invoke(self, shared_request):
        self.calls += 1
        envelope = digest(canonical({'provider': self.name, 'request': shared_request}))
        if self.calls in self.fail_on:
            return ProviderReply(envelope, 'call_failed', 'fixture_failure')
        return ProviderReply(envelope, response_text=HOLD, model_version=self.name + '-fixture',
                             model_digest='d' * 64 if self.name == 'qwen' else None,
                             input_tokens=10, output_tokens=5, total_tokens=15,
                             total_duration_seconds=.1 if self.name == 'qwen' else None,
                             load_duration_seconds=.01 if self.name == 'qwen' else None)


def fixture(root: Path, count=4):
    common = {'log_facts': {}, 'observations': {}, 'conclusion_reasons': REASONS}
    source_hash = digest(canonical(common))
    source = {'batch': 'fixture', 'raw_sha256': 'a' * 64, 'manifest_sha256': 'b' * 64,
              'requests_csv_sha256': 'c' * 64}
    records, rows, scores = [], [], []
    for index in range(count):
        case_id, stored = f'case-{index}', f'{index:064x}'
        base = {'case_id': case_id, 'shared_input_sha256': source_hash,
                'source_manifest': source, 'stored_input_digest': stored}
        records.append(base)
        rows.append({**base, 'common_input': common})
        scores.append({'case_id': case_id, 'label': 'pending',
                       'operational_model_called': index % 2 == 0})
    lock, inputs, scoring = root / 'inputs.lock.json', root / 'inputs.jsonl', root / 'scoring.jsonl'
    lock.write_text(json.dumps({'schema_version': 1, 'cohort_id': 'fixture', 'records': records}),
                    encoding='utf-8')
    inputs.write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows) + '\n',
                      encoding='utf-8')
    scoring.write_text('\n'.join(json.dumps(row) for row in scores) + '\n', encoding='utf-8')
    return lock, inputs, scoring


class Stage2ModelCompareTests(unittest.TestCase):
    def test_schedule_is_deterministic_and_counterbalanced(self):
        with tempfile.TemporaryDirectory() as folder:
            lock, inputs, _ = fixture(Path(folder))
            cohort = load_cohort(lock, inputs)
            first, second = build_schedule(cohort.cases, 342), build_schedule(cohort.cases, 342)
            self.assertEqual(first, second)
            self.assertEqual(len(first['entries']), 2 + 6 * len(cohort.cases))
            for purpose in ('quality', 'timing'):
                entries = [row for row in first['entries'] if row['purpose'] == purpose]
                for provider in ('azure', 'qwen'):
                    positions = [row['provider_position'] for row in entries if row['provider'] == provider]
                    self.assertLessEqual(abs(positions.count(1) - positions.count(2)), 1)

    def test_run_is_no_retry_and_score_uses_case_medians(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lock, inputs, scoring = fixture(root, 2)
            azure, qwen = FakeProvider('azure', fail_on={2}), FakeProvider('qwen')
            output = root / 'new-output'
            manifest = run_experiment(lock, output, {'azure': azure, 'qwen': qwen}, inputs_path=inputs)
            self.assertTrue(manifest['run_complete'])
            self.assertEqual((azure.calls, qwen.calls), (7, 7))
            calls = [json.loads(line) for line in (output / 'calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(sum('response_text' in row for row in calls), 3)
            self.assertTrue(all('system' not in row and 'user' not in row and 'api-key' not in row
                                for row in calls))
            self.assertTrue(all(row['source_summary_sha256'] and row['shared_request_sha256'] for row in calls))
            summary = score_experiment(lock, output, scoring, inputs_path=inputs, bootstrap_samples=50)
            self.assertEqual(summary['comparison_status'], 'verified')
            self.assertEqual(summary['quality']['azure']['failures'], 1)
            self.assertEqual(summary['quality']['qwen']['hold_retention'], 1)
            self.assertEqual(summary['quality_operational']['qwen']['total'], 1)
            self.assertEqual(summary['timing']['azure']['cases'], 2)
            self.assertEqual(summary['paired_timing']['cases'], 2)

    def test_score_checks_closed_digest_before_opening_bad_gold(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lock, inputs, scoring = fixture(root, 1)
            output = root / 'new-output'
            run_experiment(lock, output, {'azure': FakeProvider('azure'), 'qwen': FakeProvider('qwen')},
                           inputs_path=inputs)
            with (output / 'calls.jsonl').open('a', encoding='utf-8') as stream:
                stream.write('{}\n')
            scoring.write_text('not-json\n', encoding='utf-8')
            with self.assertRaisesRegex(EvaluationError, 'closed run artifact hash mismatch'):
                score_experiment(lock, output, scoring, inputs_path=inputs, bootstrap_samples=10)


if __name__ == '__main__':
    unittest.main()
