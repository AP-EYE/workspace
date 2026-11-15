"""Pinned ARTEX lifecycle API contract; no Docker, model calls or credentials."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ap_eye.scanner.artex_worker import task_snapshot
from ap_eye.scanner.artex_runtime import DockerArtex


def intent(number, state, **extra):
    return {'id': str(number), 'type': 'intent', 'state': state, **extra}


class TaskStatusTests(unittest.TestCase):
    def snapshot(self, status='running', rows=None):
        client = Mock()
        client.request.side_effect = [
            {'id': '7', 'status': status, 'goal': 'private-task-text'},
            rows if rows is not None else [],
        ]
        with patch('ap_eye.scanner.artex_worker.client', return_value=client):
            result = task_snapshot({'task_id': '7'})
        return result, client

    def test_native_terminal_and_paused_states_need_no_intent_read(self):
        for state in ('done', 'failed', 'timeout', 'paused'):
            with self.subTest(state=state):
                result, client = self.snapshot(status=state)
                self.assertEqual(result, {'task_status': state, 'worker_status': 'unknown',
                                         'intent_counts': {}, 'intent_limit_reached': False})
                client.request.assert_called_once_with('GET', '/api/tasks/7')

    def test_current_intents_exclude_activity_and_arbitrary_model_output(self):
        result, client = self.snapshot(rows=[intent(1, 'done', payload='private-model-result',
                                                    origin='private-task-text')])
        self.assertEqual(result['worker_status'], 'done')
        self.assertEqual(result['intent_counts'], {'done': 1})
        self.assertNotIn('private', json.dumps(result))
        self.assertEqual([c.args[1] for c in client.request.call_args_list], [
            '/api/tasks/7', '/api/exploration/intents?task=7&limit=500'])

    def test_one_finished_worker_does_not_end_other_running_or_queued_work(self):
        for finished in ('done', 'blocked', 'exhausted', 'stopped'):
            for active in ('open', 'running'):
                with self.subTest(finished=finished, active=active):
                    result, _ = self.snapshot(rows=[intent(2, active), intent(1, finished)])
                    self.assertEqual(result['worker_status'], 'running')
                    self.assertEqual(result['intent_counts'], {active: 1, finished: 1})

    def test_reused_worker_slot_and_reopened_intent_use_current_state(self):
        # work#1 can process successive intents or a reopened intent. Old activity
        # result events are irrelevant to the second snapshot's current state.
        result, _ = self.snapshot(rows=[intent(1, 'done')])
        self.assertEqual(result['worker_status'], 'done')
        for rows in ([intent(2, 'running'), intent(1, 'done')], [intent(1, 'open')]):
            result, _ = self.snapshot(rows=rows)
            self.assertEqual(result['worker_status'], 'running')

    def test_all_finished_intents_are_aggregated(self):
        result, _ = self.snapshot(rows=[intent(2, 'done'), intent(1, 'done')])
        self.assertEqual(result['worker_status'], 'done')
        for state in ('blocked', 'exhausted', 'stopped', 'paused', 'deleted'):
            with self.subTest(state=state):
                result, _ = self.snapshot(rows=[intent(2, 'done'), intent(1, state)])
                self.assertEqual(result['worker_status'], 'failed')

    def test_no_intents_is_not_proof_of_completion(self):
        result, _ = self.snapshot(rows=[])
        self.assertEqual(result['worker_status'], 'unknown')

    def test_saturated_intent_list_cannot_prove_all_work_has_ended(self):
        result, _ = self.snapshot(rows=[intent(n, 'done') for n in range(1, 501)])
        self.assertTrue(result['intent_limit_reached'])
        self.assertEqual(result['worker_status'], 'running')

    def test_rejects_wrong_task_unknown_state_and_malformed_intents(self):
        for task, rows in (
            ({'id': '8', 'status': 'done'}, []),
            ({'id': '7', 'status': 'private-unknown-state'}, []),
            ({'id': '7', 'status': 'running'}, {}),
            ({'id': '7', 'status': 'running'}, [intent(n, 'done') for n in range(1, 502)]),
            ({'id': '7', 'status': 'running'}, [intent(1, 'unknown')]),
            ({'id': '7', 'status': 'running'}, [intent(1, 'done'), intent(1, 'done')]),
            ({'id': '7', 'status': 'running'}, [intent('../1', 'done')]),
            ({'id': '7', 'status': 'running'}, [intent(1, 'done', inherited=True)]),
            ({'id': '7', 'status': 'running'}, [intent(1, 'done', source_task_id='8')]),
            ({'id': '7', 'status': 'running'}, [{'id': '1', 'type': 'goal', 'state': 'done'}]),
        ):
            with self.subTest(task=task, rows=rows[:2] if isinstance(rows, list) else rows):
                client = Mock()
                client.request.side_effect = [task, rows]
                with patch('ap_eye.scanner.artex_worker.client', return_value=client), self.assertRaises(ValueError):
                    task_snapshot({'task_id': '7'})

    def test_invalid_task_id_makes_no_api_call(self):
        for task_id in ('../7', '7?task=8', '0', 7, True):
            with self.subTest(task_id=task_id):
                with patch('ap_eye.scanner.artex_worker.client') as client, self.assertRaises(ValueError):
                    task_snapshot({'task_id': task_id})
                client.assert_not_called()

    def test_docker_snapshot_preserves_intent_counts_and_accounting(self):
        runtime = DockerArtex.__new__(DockerArtex)
        runtime.task_id, runtime.run_id = '7', 'a' * 24
        runtime.usage = {'admitted_calls': 0, 'input_tokens': None, 'output_tokens': None}
        runtime.heartbeat = Mock()
        runtime.lab = SimpleNamespace(remote_model=None, name=lambda role: 'owned-' + role)
        runtime.docker = Mock()
        task, _ = self.snapshot(rows=[intent(2, 'running'), intent(1, 'done')])
        runtime.docker.execute.side_effect = [SimpleNamespace(stdout=json.dumps(v).encode()) for v in (
            {'admitted_calls': 2}, task,
        )]
        result = runtime.snapshot()
        self.assertEqual(result['worker_status'], 'running')
        self.assertEqual(result['intent_counts'], {'running': 1, 'done': 1})
        self.assertEqual(result['usage']['admitted_calls'], 2)
        self.assertIsNone(result['usage']['input_tokens'])
        self.assertEqual(json.loads(runtime.docker.execute.call_args_list[1].kwargs['data']), {'task_id': '7'})


if __name__ == '__main__':
    unittest.main()
