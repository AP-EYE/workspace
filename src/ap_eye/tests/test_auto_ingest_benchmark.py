"""Benchmark safety, statistics and generated-report contract."""
import unittest

from ap_eye.tests.benchmark_auto_ingest import validate_test_dsn, summarize_ms, run_benchmark


class BenchmarkContractTests(unittest.TestCase):
    def test_rejects_observed_and_remote_database(self):
        for dsn in ('postgresql://user:secret@127.0.0.1:55432/ap_eye',
                    'postgresql://user:secret@remote.example:55432/probe_test',
                    'postgresql://user:secret@127.0.0.1:55432/postgres'):
            with self.subTest(dsn=dsn.rsplit('/', 1)[-1]):
                with self.assertRaises(ValueError):
                    validate_test_dsn(dsn)
        self.assertEqual(validate_test_dsn('postgresql://user:secret@127.0.0.1:55432/probe_test'),
                         'probe_test')

    def test_summary_uses_interpolated_p95_and_reports_extrema(self):
        self.assertEqual(summarize_ms([1, 2, 3, 4, 5]),
                         {'count': 5, 'p50_ms': 3, 'p95_ms': 4.8, 'max_ms': 5})
        with self.assertRaises(ValueError):
            summarize_ms([])

    def test_rendered_table_rejects_missing_cases_and_markers(self):
        from ap_eye.tests.render_auto_ingest_benchmark import render_table, insert_table, START, END
        with self.assertRaises(ValueError):
            render_table({'repeats': 2, 'cases': []})
        cases = [{'seed_events': size, 'mode': mode,
                  'timing': {'count': 2, 'p50_ms': 1, 'p95_ms': 1.5, 'max_ms': 2},
                  'cursor_updates': 2, 'traffic_updates': int(mode != 'idle') * 2,
                  'cursor_payload_bytes': 4096, 'traffic_payload_bytes': 2048,
                  'ops_records_size_delta_bytes': 8192}
                 for size in (0, 1000, 5000) for mode in ('idle', 'append_one')]
        table = render_table({'repeats': 2, 'cases': cases})
        self.assertIn('| 5,000 | 매번 1건 | 1.000 / 1.500 / 2.000 | 2 / 2 | 4,096 / 2,048 | 8,192 |', table)
        self.assertEqual(insert_table('before\n'+START+'\nold\n'+END+'\nafter', table),
                         'before\n'+START+'\n'+table+'\n'+END+'\nafter')
        with self.assertRaises(ValueError):
            insert_table('no markers', table)

    def test_probe_uses_and_removes_its_own_database(self):
        from ap_eye.tests.test_inventory_store import ADMIN_DSN, database_up
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        import psycopg
        if not database_up():
            self.skipTest('isolated local PostgreSQL unavailable')
        result = run_benchmark(repeats=2, sizes=(0, 3))
        self.assertEqual(len(result['cases']), 4)
        self.assertTrue(all(case['timing']['count'] == 2 for case in result['cases']))
        self.assertTrue(all(case['cursor_payload_bytes'] > 0 for case in result['cases']))
        admin = {**conninfo_to_dict(ADMIN_DSN), 'dbname': 'postgres'}
        with psycopg.connect(make_conninfo(**admin)) as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM pg_database WHERE datname=%s',
                                           (result['temporary_database'],)).fetchone())
