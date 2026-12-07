import unittest
from ap_eye.ops.finding_summary import summarize


def row(key, rid='r1', source='s1', **extra):
    return {'id': key, 'at': '2026-12-04T10:00:00Z', 'payload': {
        'anchor_request_id': rid, 'source_id': source, 'environment': 'test', **extra}}


def job(label='BOLA', at='2026-12-04T10:00:00Z', state='completed'):
    return {'state': state, 'saved_at': at, 'result': {'status': 'ok', 'analysis': {'decision': label}}}


class FindingSummaryTests(unittest.TestCase):
    def test_evaluation_is_included_and_reanalysis_is_deduplicated(self):
        rows = [row('original'), row('jev', origin='jev_demo_replay'), row('gold', rid='gold', gold_truth={'outcome': 'confirmed_exposure'})]
        s = summarize(rows, {'original': job(), 'jev': job(at='2026-12-04T10:01:00Z'), 'gold': job()})
        self.assertEqual((s['total_bola'], s['duplicates_removed'], s['evaluation_bola']), (2, 1, 1))
        self.assertEqual(s['items'][0]['analysis_id'], 'jev')
        self.assertEqual(s['selected_analysis_ids'], ['jev', 'gold'])

    def test_latest_normal_replaces_previous_bola_for_same_request(self):
        s = summarize([row('old'), row('new')], {'old': job(), 'new': job('정상', at='2026-12-04T10:01:00Z')})
        self.assertEqual(s['total_bola'], 0)

    def test_other_sources_and_other_requests_are_distinct(self):
        rows = [row('a'), row('b', source='s2'), row('c', rid='r2')]
        self.assertEqual(summarize(rows, {r['id']: job() for r in rows})['total_bola'], 3)

    def test_scan_traffic_and_unknown_country_sum_together(self):
        rows = [row('a', geo={'countries': {'CN': 2}}), row('b', rid='r2')]
        scans = [row('scan', result={'findings': [{'verdict': 'BOLA'}]})]
        s = summarize(rows, {'a': job(), 'b': job()}, scans)
        self.assertEqual((s['total_bola'], s['traffic_bola'], s['scan_bola']), (3, 2, 1))
        self.assertEqual(s['known_country_bola'] + s['unknown_country_bola'], s['total_bola'])
        self.assertEqual(s['unknown_country_bola'], 2)

    def test_failed_execution_does_not_become_bola(self):
        self.assertEqual(summarize([row('a')], {'a': job(state='failed')})['total_bola'], 0)

    def test_scan_with_same_explicit_gateway_request_is_deduplicated(self):
        scans = [row('scan', result={'findings': [{'verdict': 'BOLA', 'gateway_request_id': 'r1'}]})]
        s = summarize([row('a')], {'a': job()}, scans)
        self.assertEqual((s['total_bola'], s['duplicates_removed']), (1, 1))
