"""Queue status across the v2/v3 boundary. Only synthetic metadata and temporary tables."""
from datetime import datetime, timezone
import os
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ap_eye.ops import stage2_jobs as jobs


SOURCE = {'environment': 'observed', 'batch_id': 'batch', 'anchor_request_id': 'sample',
          'rules_revision': 1, 'input_digest': 'metadata-only'}
# Fixed independently of the new reader using the v2 layout at 3221a26.
V2 = '26910cfab3cb0ec01b528f71cd9a269426f9343db14b94d0f5102440e2bf1902'
REASON = 'signature_v2_requeue_required'


def job(**extra):
    return {'analysis_id': 'sample', 'environment': 'observed', 'attempt': 1,
            'signature_version': 2, 'source_signature': V2, 'state': 'pending',
            'model_calls': 0, 'input': {'session': {'test': 'private'}}, **extra}


def status(source, *records):
    rows = [{'id': str(i), 'at': datetime.now(timezone.utc), 'payload': item}
            for i, item in enumerate(records)]
    with patch.object(jobs, '_rows', return_value=rows):
        return jobs.current(None, 'sample', source)


class VersionStatusTests(unittest.TestCase):
    def test_ownership_snapshot_roundtrip_keeps_query_absent(self):
        config = {'selves': {'GET /api/cart': {'user': '/user_id', 'query_absent': True}}}
        ownership = jobs.Ownership(config)
        restored = jobs.Ownership(ownership.to_dict())
        self.assertEqual((restored.revision, restored.to_dict()), (ownership.revision, config))
        self.assertTrue(restored.self_rule('GET', '/api/cart').query_absent)

    def test_pending_and_failure_are_status_only(self):
        for record in (job(), job(state='failed', reason=REASON)):
            self.assertFalse(jobs.matches_source(record, SOURCE))
            view = status(SOURCE, record)
            self.assertIsNotNone(view)
            self.assertEqual((view['state'], view['reason']), (record['state'], REASON))
            self.assertNotIn('session', view)
            self.assertIsNone(view['result'])

    def test_v2_cannot_supply_old_outputs_or_replace_a_current_attempt(self):
        self.assertIsNone(status(SOURCE, job(state='completed', result={'old': True})))
        self.assertIsNone(status(SOURCE, job(state='failed', reason='other')))
        newer = job(signature_version=3, source_signature=jobs.source_signature(SOURCE),
                    attempt=2, state='completed', input=None)
        self.assertEqual(status(SOURCE, job(), newer)['attempt'], 2)
        self.assertEqual(status(SOURCE, newer, job())['attempt'], 2)

    def test_changed_source_and_invalid_versions_are_not_displayed(self):
        for key in SOURCE:
            with self.subTest(key=key):
                self.assertIsNone(status({**SOURCE, key: None}, job()))
        for version in ('2', 2.0, 4, None):
            self.assertIsNone(status(SOURCE, job(signature_version=version)))
        self.assertIsNone(status(SOURCE, job(source_signature='bad')))


@unittest.skipUnless(os.getenv('AP_EYE_TEST_DATABASE_URL'), 'dedicated PostgreSQL test URL required')
class VersionTransitionTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['AP_EYE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute("SET LOCAL search_path TO pg_temp")
        self.conn.execute("CREATE TEMP TABLE ops_records (id text PRIMARY KEY, kind text, "
                          "username text, payload jsonb, at timestamptz DEFAULT now())")
        self.conn.execute("CREATE TEMP TABLE audit_log (username text, action text, target text, "
                          "result text, detail jsonb)")

    def seed(self, source):
        self.conn.execute("INSERT INTO ops_records(id,kind,payload) VALUES ('sample','analysis',%s)",
                          (Jsonb(source),))
        self.conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES ('old',%s,'test',%s)",
                          (jobs.KIND, Jsonb(job(session_required=True, input={}))))

    def test_worker_records_one_explicit_failure_and_no_new_work(self):
        self.seed(SOURCE)
        with patch.object(jobs, 'analyze_stage2', side_effect=AssertionError('unexpected processing')):
            self.assertTrue(jobs.process_one(self.conn, 'observed'))
            self.assertFalse(jobs.process_one(self.conn, 'observed'))
        view = jobs.current(self.conn, 'sample', SOURCE)
        self.assertIsNotNone(view)
        self.assertEqual((view['id'], view['state'], view['reason'], view['model_calls']),
                         ('old', 'failed', REASON, 0))
        rows = jobs._rows(self.conn, 'sample')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['payload'], job(session_required=True, input={}, state='failed', reason=REASON))
        logs = self.conn.execute('SELECT result,detail FROM audit_log').fetchall()
        self.assertEqual(logs, [{'result': 'failed', 'detail': {'job_id': 'old', 'reason': REASON}}])

    def test_changed_source_still_supersedes_pending_job(self):
        changed = {**SOURCE, 'rules_revision': 2}
        self.seed(changed)
        self.assertTrue(jobs.process_one(self.conn, 'observed'))
        self.assertEqual(jobs._rows(self.conn, 'sample')[0]['payload']['state'], 'superseded')
        self.assertIsNone(jobs.current(self.conn, 'sample', changed))
        self.assertEqual(self.conn.execute('SELECT * FROM audit_log').fetchall(), [])

    def test_failed_audit_write_does_not_lose_pending_row(self):
        self.seed(SOURCE)
        with patch.object(jobs.auth, 'audit', side_effect=RuntimeError('audit write failed')):
            with self.assertRaisesRegex(RuntimeError, 'audit write failed'):
                jobs.process_one(self.conn, 'observed')
        self.assertEqual(jobs._rows(self.conn, 'sample')[0]['payload'],
                         job(session_required=True, input={}))
        self.assertEqual(self.conn.execute('SELECT * FROM audit_log').fetchall(), [])

    def test_missing_source_is_not_a_migration_failure(self):
        self.seed(SOURCE)
        self.conn.execute("DELETE FROM ops_records WHERE id='sample'")
        self.assertTrue(jobs.process_one(self.conn, 'observed'))
        self.assertEqual(jobs._rows(self.conn, 'sample')[0]['payload']['state'], 'superseded')
        self.assertEqual(self.conn.execute('SELECT * FROM audit_log').fetchall(), [])
