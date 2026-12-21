"""Local DB-IP country lookup, the gateway/collector boundary and the map aggregation (11/30 feedback)."""

import gzip
import tempfile
import unittest
from pathlib import Path

from ap_eye.collector import geoip
from ap_eye.collector.gateway import read_gateway_log
from ap_eye.ops import operations

CSV = b"0.0.0.0,0.255.255.255,ZZ\n8.8.8.0,8.8.8.255,US\n114.114.114.0,114.114.114.255,CN\n168.126.63.0,168.126.63.255,KR\n2001:4860::,2001:4860:ffff:ffff:ffff:ffff:ffff:ffff,US\n"


class GeoIPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        Path(self.directory.name, geoip.FILE).write_bytes(gzip.compress(CSV))
        self.geo = geoip.GeoIP(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_lookup(self):
        country = lambda ip: self.geo.lookup(ip).get('country') or self.geo.lookup(ip)['status']
        self.assertEqual([country(ip) for ip in ('168.126.63.1', '114.114.114.114', '8.8.8.8', '::ffff:8.8.8.8',
                                                 '2001:4860:4860::8888', '9.9.9.9', '10.0.0.1', '127.0.0.1', 'bad')],
                         ['KR', 'CN', 'US', 'US', 'US', 'not_found', 'not_applicable', 'not_applicable', 'invalid'])

    def test_missing_file_is_unavailable_not_safe(self):
        self.assertEqual(geoip.GeoIP(self.directory.name + '/none').lookup('8.8.8.8')['status'], 'unavailable')

    def test_rejects_unsorted_or_malformed_rows(self):
        for raw in (b"8.8.8.0,8.8.8.255,US\n1.0.0.0,1.0.0.255,AU\n", b"8.8.8.0,8.8.8.255,usa\n", b"x,y,US\n"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                geoip.parse(gzip.compress(raw))

    def test_sanitize_and_summarize(self):
        self.assertEqual(geoip.sanitize({'provider': 'DB-IP Lite', 'status': 'found', 'country': 'KR', 'ip': '1.2.3.4'}),
                         {'provider': 'DB-IP Lite', 'status': 'found', 'country': 'KR'})
        self.assertEqual(geoip.sanitize({'provider': 'DB-IP Lite', 'status': 'found', 'country': '<b>'})['status'], 'unavailable')
        self.assertEqual(geoip.summarize([{'provider': 'DB-IP Lite', 'status': 'found', 'country': 'CN'}] * 2 + [None]),
                         {'provider': 'DB-IP Lite', 'countries': {'CN': 2}, 'unknown': 1})

    def test_collector_keeps_only_sanitized_country(self):
        line = ('{"time":"2026-12-04T00:00:00+00:00","method":"GET","path":"/api/users/1","status":200,'
                '"client":{"ip":"hmac:abc","ip_kind":"public","ua":"","ua_kind":"unknown",'
                '"geo":{"provider":"DB-IP Lite","status":"found","country":"RU","raw":"77.88.8.8"}}}')
        events, _ = read_gateway_log([line])
        self.assertEqual(events[0]['geo'], {'provider': 'DB-IP Lite', 'status': 'found', 'country': 'RU'})


class GeoFlowTests(unittest.TestCase):
    def test_flows_mark_bola_from_stage2_and_suspect_from_first_stage(self):
        def row(key, countries, alert):
            return {'id': key, 'payload': {'api_id': 'GET /api/users/{id}', 'result': {'alert': alert},
                                           'geo': {'countries': countries, 'unknown': 1}}}
        analyses = [row('a', {'CN': 9}, True), row('b', {'CN': 3}, True), row('c', {'KR': 3}, False), row('d', {}, False)]
        decisions = {'a': 'BOLA', 'b': '보류'}
        jobs = {key: {'state': 'completed', 'result': {'status': 'ok', 'analysis': {'decision': label}}}
                for key, label in decisions.items()}
        result = operations.geo_flows(analyses, jobs)
        self.assertEqual(result['unknown_requests'], 4)
        self.assertEqual([(f['country'], f['requests'], f['windows'], f['suspect'], f['bola']) for f in result['flows']],
                         [('CN', 12, 2, 2, 1), ('KR', 3, 1, 0, 0)])
        self.assertEqual(result['flows'][1]['level'], 'undecided')

    def test_input_shortage_is_not_shown_as_normal(self):
        def row(country, count):
            return {'id': country, 'payload': {'api_id': 'GET /api/users/{id}', 'result': {'alert': False},
                                               'geo': {'countries': {country: count}}}}

        analyses = [row('KR', 2), row('PL', 1), row('DE', 4), row('JP', 1)]
        jobs = {
            'KR': {'state': 'completed', 'result': {'status': 'ok', 'analysis': {'decision': '정상'}}},
            'PL': {'state': 'held', 'reason': 'ml_unusable'},
            'DE': {'state': 'completed', 'result': {'status': 'ok', 'analysis': {'decision': 'BOLA'}}},
            'JP': {'state': 'held', 'reason': 'ml_unusable'},
        }
        flows = {flow['country']: flow for flow in operations.geo_flows(analyses, jobs)['flows']}
        self.assertEqual({country: flow['level'] for country, flow in flows.items()},
                         {'KR': 'normal', 'PL': 'held', 'DE': 'bola', 'JP': 'held'})
        self.assertEqual((flows['PL']['held'], flows['PL']['normal']), (1, 0))
        self.assertEqual((flows['JP']['held'], flows['JP']['normal']), (1, 0))


if __name__ == '__main__':
    unittest.main()
