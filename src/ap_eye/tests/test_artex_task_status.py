"""Pinned ARTEX lifecycle API contract; no Docker, model calls or credentials."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ap_eye.scanner.artex_worker import task_snapshot
from ap_eye.scanner.artex_runtime import DockerArtex


class TaskStatusTests(unittest.TestCase):
    def snapshot(self, status='running', rows=None, cursor=12, since=0):
        client = Mock()
        client.request.side_effect = [
            {'id': '7', 'status': status, 'goal': 'private-task-text'},
            {'items': rows or [], 'cursor': cursor},
        ]
        with patch('ap_eye.scanner.artex_worker.client', return_value=client):
            result = task_snapshot({'task_id': '7', 'since': since})
        return result, client

    def test_native_terminal_and_paused_states_need_no_activity_read(self):
        for state in ('done', 'failed', 'timeout', 'paused'):
            with self.subTest(state=state):
                result, client = self.snapshot(status=state, since=9)
                self.assertEqual(result, {'task_status': state, 'worker_status': 'running', 'activity_cursor': 9})
                client.request.assert_called_once_with('GET', '/api/tasks/7')

    def test_planner_and_tool_results_are_not_worker_termination(self):
        result, _ = self.snapshot(rows=[
            {'kind': 'result', 'worker': 'planner', 'is_error': True},
            {'kind': 'tool_result', 'worker': 'work#1', 'is_error': True},
            {'kind': 'text', 'worker': 'work#1', 'summary': 'DONE'},
        ])
        self.assertEqual(result['worker_status'], 'running')

    def test_worker_success_and_failure_exclude_arbitrary_model_output(self):
        for is_error in (True, False):
            with self.subTest(is_error=is_error):
                result, _ = self.snapshot(rows=[{'kind': 'result', 'worker': 'work#1',
                    'is_error': is_error, 'summary': 'private-summary', 'detail': 'private-response'}])
                self.assertEqual(result['worker_status'], 'failed' if is_error else 'done')
                self.assertNotIn('private', json.dumps(result))
                self.assertEqual(set(result), {'task_status', 'worker_status', 'activity_cursor'})

    def test_cursor_advances_past_full_page_to_terminal_event(self):
        result, client = self.snapshot(rows=[{'kind': 'text'} for _ in range(100)], cursor=100)
        self.assertEqual(result['worker_status'], 'running')
        result, client = self.snapshot(since=result['activity_cursor'], cursor=101,
            rows=[{'kind': 'result', 'worker': 'work#1', 'is_error': False}])
        self.assertEqual(result['worker_status'], 'done')
        client.request.assert_any_call('GET', '/api/exploration/activity?task=7&since=100&limit=100')

    def test_rejects_wrong_task_unknown_state_and_malformed_activity(self):
        for task, page in (
            ({'id': '8', 'status': 'done'}, {}),
            ({'id': '7', 'status': 'private-unknown-state'}, {}),
            ({'id': '7', 'status': 'running'}, {'items': [], 'cursor': -1}),
            ({'id': '7', 'status': 'running'}, {'items': [{}] * 101, 'cursor': 101}),
            ({'id': '7', 'status': 'running'}, {'items': [
                {'kind': 'result', 'worker': 'work#1', 'is_error': 'false'}], 'cursor': 1}),
        ):
            with self.subTest(task=task, page=page):
                client = Mock()
                client.request.side_effect = [task, page]
                with patch('ap_eye.scanner.artex_worker.client', return_value=client), self.assertRaises(ValueError):
                    task_snapshot({'task_id': '7', 'since': 0})

    def test_invalid_task_id_or_cursor_makes_no_api_call(self):
        for task_id, cursor in (('../7', 0), ('7?task=8', 0), ('0', 0), ('7', -1), ('7', True)):
            with self.subTest(task_id=task_id, cursor=cursor):
                with patch('ap_eye.scanner.artex_worker.client') as client, self.assertRaises(ValueError):
                    task_snapshot({'task_id': task_id, 'since': cursor})
                client.assert_not_called()

    def test_docker_snapshot_passes_task_cursor_and_preserves_accounting(self):
        runtime = DockerArtex.__new__(DockerArtex)
        runtime.task_id, runtime.run_id, runtime.activity_cursor = '7', 'a' * 24, 0
        runtime.usage = {'admitted_calls': 0, 'input_tokens': None, 'output_tokens': None}
        runtime.heartbeat = Mock()
        runtime.lab = SimpleNamespace(remote_model=None, name=lambda role: 'owned-' + role)
        runtime.docker = Mock()
        runtime.docker.execute.side_effect = [SimpleNamespace(stdout=json.dumps(v).encode()) for v in (
            {'admitted_calls': 1}, {'task_status': 'running', 'worker_status': 'running', 'activity_cursor': 100},
            {'admitted_calls': 2}, {'task_status': 'running', 'worker_status': 'done', 'activity_cursor': 101},
        )]
        self.assertEqual(runtime.snapshot()['worker_status'], 'running')
        result = runtime.snapshot()
        self.assertEqual(result['worker_status'], 'done')
        self.assertEqual(result['usage']['admitted_calls'], 2)
        self.assertIsNone(result['usage']['input_tokens'])
        calls = runtime.docker.execute.call_args_list
        self.assertEqual(json.loads(calls[1].kwargs['data']), {'task_id': '7', 'since': 0})
        self.assertEqual(json.loads(calls[3].kwargs['data']), {'task_id': '7', 'since': 100})


if __name__ == '__main__':
    unittest.main()
