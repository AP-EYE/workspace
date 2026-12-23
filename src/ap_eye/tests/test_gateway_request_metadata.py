"""Gateway capture for the /2 owner-aware request contract: ``evidence.js`` (primary) and ``metadata.js`` (degraded).

Both njs files are executed for real with node and a mocked njs request object (no nginx/njs binary, no docker,
no network, no DB). Their output line is parsed by the production ``read_gateway_log`` and projected/derived by the
production ``normalize_events``/``project_requests``. Verified here: measurements are *observed* (never synthesized),
ownership/login evidence uses one pseudonym domain and one token-fingerprint rule, and NOTHING sensitive crosses the
persistence boundary (leak matrix at the end). Filebeat is simulated by its documented rename mapping; Elasticsearch,
the AP-EYE database and a real nginx/njs engine are NOT exercised here.
"""
import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ap_eye.analyzers.ml_bundle import load_bundle
from ap_eye.analyzers.ml_request_adapter import project_requests, query_param_count, request_row
from ap_eye.analyzers.ml_request_scoring import score_requests
from ap_eye.collector.gateway import EVIDENCE_OWNER_STATUSES, EVIDENCE_SCHEMA, read_gateway_log, to_event
from ap_eye.collector.session import to_record
from ap_eye.model.routing import route_first_stage
from ap_eye.screening.ownership import OWNER_STATUSES, Ownership, response_owners
from ap_eye.tests.test_ml_request_unit import fitted

GATEWAY = Path(__file__).resolve().parents[1] / 'gateway'
METADATA = Path(os.environ.get('AP_EYE_METADATA_JS', GATEWAY / 'metadata.js'))  # override only to prove RED
EVIDENCE = Path(os.environ.get('AP_EYE_EVIDENCE_JS', GATEWAY / 'evidence.js'))
NODE = shutil.which('node')
LOG_KEY = 'test-key-0123456789abcdef'
SECRET_QUERY, SECRET_BODY, SECRET_TOKEN = 'secretq-91', 'secretbody-55', 'tok-live-77'

DRIVER = """
import gateway from './%(module)s';
import {readFileSync} from 'node:fs';
const cases = JSON.parse(process.env.CASES_FILE ? readFileSync(process.env.CASES_FILE, 'utf8') : process.env.CASES);
const out = cases.map(function (c) {
    const raw = c.headers.map(function (h) { return [h[0], h[1]]; });
    const hin = {};
    raw.forEach(function (h) { if (!(h[0] in hin)) hin[h[0]] = h[1]; });
    const r = {method: c.method, uri: c.uri.split('?')[0], headersIn: hin, rawHeadersIn: raw,
               headersOut: c.response_headers || {},
               rawHeadersOut: [].concat(c.set_cookies === undefined || c.set_cookies === null ? [] : c.set_cookies).map(function (v) { return ['Set-Cookie', v]; }), sendBuffer: function () {},
               variables: {time_iso8601: '2026-11-26T01:02:03+00:00', host: 'memos.test', status: String(c.status),
                           request_time: '0.012', request_uri: c.uri, server_protocol: c.protocol,
                           remote_addr: '203.0.113.9', remote_port: '5555', connection: '1',
                           connection_requests: '1', request_id: c.nginx_request_id,
                           request_body: c.request_body, body_bytes_sent: String(c.body_bytes_sent)}};
    if (c.stored_id !== undefined) r.variables.ap_eye_rid = c.stored_id;
    if (c.metadata_only) {
        for (const name of ['request_body', 'ap_eye_res_body', 'ap_eye_rid']) {
            Object.defineProperty(r.variables, name, {get() { throw new Error('metadata read ' + name); }});
        }
        Object.freeze(r.variables);
    }
    (c.chunks || []).forEach(function (b64) { gateway.capture(r, Buffer.from(b64, 'base64'), {}); });
    return gateway.line(r);
});
console.log(JSON.stringify(out));
"""


def run_module(path, cases, *, ownership=None, key=LOG_KEY):
    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        prefix = "import {createRequire} from 'node:module';\nconst require = createRequire(import.meta.url);\n"
        for source, name in ((path, path.name), (GATEWAY / 'origin.js', 'origin.js'), (GATEWAY / 'log.js', 'log.js')):
            text = source.read_text(encoding='utf-8').replace("from 'origin.js'", "from './origin.js'").replace("from 'log.js'", "from './log.js'")
            (tmp / name).write_text(prefix + text, encoding='utf-8')
        (tmp / 'driver.mjs').write_text(DRIVER % {'module': path.name}, encoding='utf-8')
        (tmp / 'cases.json').write_text(json.dumps(cases), encoding='utf-8')  # file, not env: big payloads overflow ARG_MAX on Linux
        env = {**os.environ, 'CASES_FILE': str(tmp / 'cases.json')}
        env.pop('CASES', None)
        env.pop('AP_EYE_LOG_KEY', None)
        env.pop('AP_EYE_OWNERSHIP', None)
        env.pop('AP_EYE_PREFIX_PREVIEWS', None)  # verify the default evidence-only mode
        if key is not None:
            env['AP_EYE_LOG_KEY'] = key
        if ownership is not None:
            env['AP_EYE_OWNERSHIP'] = ownership if isinstance(ownership, str) else json.dumps(ownership)
        done = subprocess.run([NODE, str(tmp / 'driver.mjs')], capture_output=True, text=True, env=env, timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        return json.loads(done.stdout)


def case(method='GET', uri='/api/v1/memos', headers=(), protocol='HTTP/1.1', nginx_request_id=None, status=200,
         body=None, chunk=None, content_type='application/json', body_bytes=None, request_body=None, response_headers=None, set_cookies=None):
    """One mocked request. ``body`` (str/bytes/dict/list) is the upstream response, delivered in ``chunk``-byte pieces."""
    data = b'' if body is None else body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
    size = chunk or max(len(data), 1)
    pieces = [base64.b64encode(data[i:i + size]).decode() for i in range(0, len(data), size)]
    out_headers = {**({'Content-Type': content_type} if content_type else {}), **(response_headers or {})}
    return {'method': method, 'uri': uri, 'headers': [list(h) for h in headers], 'protocol': protocol,
            'nginx_request_id': nginx_request_id, 'status': status, 'chunks': pieces, 'response_headers': out_headers,
            'body_bytes_sent': len(data) if body_bytes is None else body_bytes, 'request_body': request_body, 'set_cookies': set_cookies}


def raw_input_text(cases) -> str:
    """Everything the mocked nginx hands to the gateway script, decoded (to prove the markers are really present)."""
    parts = []
    for item in cases:
        parts += [item['uri'], json.dumps(item['headers']), item['request_body'] or '', json.dumps(item['response_headers']), json.dumps(item.get('set_cookies'))]
        parts += [base64.b64decode(chunk).decode() for chunk in item['chunks']]
    return '\n'.join(parts)


def parsed(module=EVIDENCE, ownership=None, key=LOG_KEY, **kwargs):
    lines = run_module(module, [case(**kwargs)], ownership=ownership, key=key)
    events, summary = read_gateway_log(lines)
    assert summary['failed'] == 0, summary
    return lines[0], events[0]


def features(event, flags=None):
    return project_requests([{'event': event, 'api_id': 'GET /x', 'actor': 'a', **(flags or {})}])[0]['features']


def jprint(text, key=LOG_KEY):
    return 'hmac:' + hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()[:16]


def pseud(value, key=LOG_KEY):
    return jprint('id:' + str(value), key)


OWNERSHIP = {'owners': {'GET /api/users/{id}': {'owner': '/user/id'},
                        'GET /api/notes': {'items': '/data', 'owner': '/owner', 'visibility': '/vis', 'public': ['PUBLIC']}},
             'logins': {'POST /api/login': {'token': '/token', 'user': '/user/id'}},
             'selves': {'GET /api/profile': {'user': '/user/id'}}}


# --------------------------------------------------------------------------------------------------------------
# evidence.js measurements
# --------------------------------------------------------------------------------------------------------------
@unittest.skipUnless(NODE, 'node is required to execute evidence.js')
class EvidenceMeasurementTests(unittest.TestCase):
    def test_line_has_only_the_fixed_safe_keys_and_collector_reads_a_derived_body(self):
        line, event = parsed(uri='/api/v1/memos?filter=' + SECRET_QUERY, body={'id': 1, 'text': SECRET_BODY},
                             headers=[('Authorization', 'Bearer ' + SECRET_TOKEN)])
        record = json.loads(line)
        self.assertEqual({'time', 'client', 'connection', 'method', 'host', 'path', 'status', 'duration_ms', 'request',
                          'response', 'evidence'}, set(record))
        self.assertEqual({'bytes', 'logged'}, set(record['request']['body']))
        self.assertEqual('derived', record['response']['body']['logged'])  # a reduced body is never "full"
        self.assertEqual('derived', event['response']['logged'])
        self.assertIsNone(event['response']['content'])
        self.assertIsNone(event['query'])  # the query text is not captured at all
        self.assertEqual(EVIDENCE_SCHEMA, event['evidence']['schema'])

    def test_response_bytes_are_the_original_size_not_a_redacted_length(self):
        body = {'note': 'x' * 500, 'email': 'a@b.example'}
        _, event = parsed(body=body)
        self.assertEqual(len(json.dumps(body).encode()), event['response']['bytes'])
        self.assertEqual(len(json.dumps(body)), features(event)['response_bytes'])

    def test_object_count_for_object_array_empty_array_and_chunked_bodies(self):
        cases = {'object': ({'a': 1}, 1), 'array3': ([{'a': 1}, {'a': 2}, {'a': 3}], 3), 'empty_array': ([], 0)}
        for name, (body, count) in cases.items():
            with self.subTest(name):
                _, event = parsed(body=body)
                self.assertEqual(count, features(event)['response_object_count'])
        big = [{'n': i, 'pad': 'x' * 40} for i in range(50)]
        _, whole = parsed(body=big)
        _, chunked = parsed(body=big, chunk=37)  # many body-filter calls, one JSON document
        self.assertEqual(50, features(chunked)['response_object_count'])
        self.assertEqual(features(whole), features(chunked))

    def test_unmeasurable_bodies_are_unknown_not_zero(self):
        over = {'rows': [{'p': 'y' * 100} for _ in range(900)]}  # > 64 KiB
        self.assertGreater(len(json.dumps(over)), 65536)
        for name, kwargs in {'over_limit': dict(body=over), 'malformed_json': dict(body='{"a": [1, 2'),
                             'html': dict(body='<html>1</html>', content_type='text/html'),
                             'scalar_json': dict(body='123'), 'no_content_type': dict(body='{"a":1}', content_type=None),
                             'empty': dict(body=None)}.items():
            with self.subTest(name):
                _, event = parsed(**kwargs)
                found = features(event)
                self.assertEqual(-1, found['response_object_count'])
                self.assertGreaterEqual(found['response_bytes'], 0)  # the byte count itself is still measured
        _, event = parsed(body=over)
        self.assertEqual(len(json.dumps(over)), event['response']['bytes'])

    def test_query_param_count_matches_the_python_definition(self):
        for query in ('', 'a=1', 'a=1&a=2', 'a&&b=', '&', 'a=1&b=2&c=3', 'x=%26&y'):
            with self.subTest(query):
                _, event = parsed(uri='/api/v1/memos' + ('?' + query if query else ''))
                self.assertEqual(query_param_count(query), features(event)['query_param_count'])
                self.assertEqual(query_param_count(query), event['evidence']['request']['query_params'])
        for uri in ('/api/v1/memos', '/api/v1/memos?'):
            self.assertEqual(0, features(parsed(uri=uri)[1])['query_param_count'])

    def test_request_bytes_from_length_framing_chunked_memory_or_unknown(self):
        self.assertEqual(321, features(parsed(method='POST', headers=[('Content-Length', '321')], body={})[1])['request_bytes'])
        self.assertEqual(0, features(parsed(body={})[1])['request_bytes'])  # HTTP/1 framed zero
        chunked = parsed(method='POST', headers=[('Transfer-Encoding', 'chunked')], request_body='hello', body={})[1]
        self.assertEqual(5, features(chunked)['request_bytes'])
        for name, kwargs in {'chunked_not_in_memory': dict(method='POST', headers=[('Transfer-Encoding', 'chunked')]),
                             'duplicate_length': dict(method='POST', headers=[('Content-Length', '5'), ('content-length', '6')]),
                             'malformed_length': dict(method='POST', headers=[('Content-Length', '12abc')]),
                             'http2_without_length': dict(method='POST', protocol='HTTP/2.0')}.items():
            with self.subTest(name):
                _, event = parsed(body={}, **kwargs)
                self.assertEqual(-1, features(event)['request_bytes'])
                self.assertIsNone(request_row(features(event)))  # unmeasured -> held, never zero

    def test_status_class_and_duration_are_measured_for_error_paths_too(self):
        for status in (200, 301, 404, 500):
            _, event = parsed(status=status, body={'e': 1})
            self.assertEqual((status // 100, 12), (features(event)['status_class'], features(event)['duration_ms']))
            self.assertIsNotNone(request_row(features(event)))

    def test_correlation_id_is_validated_and_opaque(self):
        uuid = '3f2b8c1e-5a7d-4e0f-9b6a-1c2d3e4f5a6b'
        self.assertEqual(uuid, parsed(headers=[('X-Request-ID', uuid)], body={})[1]['request_id'])
        self.assertEqual('a' * 32, parsed(headers=[('X-Request-ID', 'A' * 32)], body={})[1]['request_id'])
        good = 'fedcba9876543210fedcba9876543210'
        self.assertEqual(good, parsed(headers=[('X-Request-ID', SECRET_TOKEN)], nginx_request_id=good, body={})[1]['request_id'])
        for value in ('Bearer ' + SECRET_TOKEN, SECRET_TOKEN, '../../etc/passwd', 'g' * 32, 'a' * 33, '<script>'):
            with self.subTest(value[:12]):
                line, event = parsed(headers=[('X-Request-ID', value)], body={})
                self.assertNotIn('request_id', json.loads(line))
                self.assertIsNone(event['request_id'])
                self.assertNotIn(SECRET_TOKEN, line)


@unittest.skipUnless(NODE, 'node is required to execute evidence.js')
class EvidenceOwnershipTests(unittest.TestCase):
    """Login and owner pseudonyms share one domain; the issued token and the Bearer header share one fingerprint rule."""

    def lines(self, cases, **kw):
        return run_module(EVIDENCE, cases, ownership=OWNERSHIP, **kw)

    def login_case(self, user=7, token='ALICE-TOKEN-1'):
        return case(method='POST', uri='/api/login', body={'token': token, 'user': {'id': user}, 'email': 'a@x.example'},
                    headers=[('Content-Length', '0')])

    def test_token_fingerprint_rule_is_identical_with_and_without_the_bearer_prefix(self):
        lines = self.lines([self.login_case(),
                            case(uri='/api/users/7', body={'user': {'id': 7}}, headers=[('Authorization', 'Bearer ALICE-TOKEN-1')]),
                            case(uri='/api/users/7', body={'user': {'id': 7}}, headers=[('Authorization', 'ALICE-TOKEN-1')])])
        login, bearer, bare = (json.loads(line) for line in lines)
        self.assertEqual(jprint('ALICE-TOKEN-1'), login['evidence']['login']['token'])
        self.assertEqual(login['evidence']['login']['token'], bearer['request']['headers']['authorization'])
        self.assertEqual(bearer['request']['headers']['authorization'], bare['request']['headers']['authorization'])
        self.assertNotIn('Bearer', json.dumps(lines))
        self.assertEqual(pseud(7), login['evidence']['login']['user'])
        self.assertEqual([pseud(7)], bearer['evidence']['owners']['ids'])  # same domain: user id == owner id

    def test_self_endpoint_evidence_links_credential_to_user_end_to_end(self):
        from ap_eye.ops import operations
        lines = self.lines([
            case(uri='/api/profile', body={'user': {'id': 7, 'email': 'a@x.example'}},
                 headers=[('Authorization', 'Bearer ALICE-TOKEN-1')]),
            case(uri='/api/users/7', body={'user': {'id': 7}},
                 headers=[('Authorization', 'Bearer ALICE-TOKEN-1')]),
            case(uri='/api/users/8', body={'user': {'id': 8}},
                 headers=[('Authorization', 'Bearer ALICE-TOKEN-1')]),
        ])
        profile = json.loads(lines[0])
        self.assertEqual({'credential': jprint('ALICE-TOKEN-1'), 'user': pseud(7)}, profile['evidence']['self'])
        self.assertEqual(False, profile['evidence']['request']['query_present'])
        events, summary = read_gateway_log(lines)
        self.assertEqual(0, summary['failed'])
        projected = []
        with patch.object(operations, 'list_apis', return_value=[]):
            operations.normalize_events(None, events, ownership=Ownership(OWNERSHIP), projected=projected,
                                        evidence_config=(None,))
        self.assertEqual([0, 1], [row['features']['owner_is_other'] for row in projected[-2:]])
        for secret in ('ALICE-TOKEN-1', 'a@x.example'):
            self.assertNotIn(secret, '\n'.join(lines))

    def test_cookie_self_endpoint_uses_the_same_actor_as_the_collector(self):
        from ap_eye.ops import operations
        config = {**OWNERSHIP, 'selves': {'GET /api/profile': {'user': '/user/id'}}}
        cookie = 'memos_session=ALICE-SESSION; theme=dark'
        lines = run_module(EVIDENCE, [
            case(uri='/api/profile', body={'user': {'id': 7}}, headers=[('Cookie', cookie)]),
            case(uri='/api/users/8', body={'user': {'id': 8}}, headers=[('Cookie', cookie)]),
        ], ownership=config)
        events, _ = read_gateway_log(lines)
        expected = 'memos_session=' + jprint('ALICE-SESSION')
        self.assertEqual(expected, json.loads(lines[0])['evidence']['self']['credential'])
        self.assertEqual(expected, events[0]['actor'])
        projected = []
        with patch.object(operations, 'list_apis', return_value=[]):
            operations.normalize_events(None, events, ownership=Ownership(config), projected=projected,
                                        evidence_config=(None,))
        self.assertEqual(1, projected[-1]['features']['owner_is_other'])
        self.assertNotIn('ALICE-SESSION', '\n'.join(lines))

    def test_query_absent_self_rule_uses_only_query_presence_and_fails_closed(self):
        config = {'selves': {'GET /api/cart': {'user': '/user/id', 'query_absent': True}}}
        lines = run_module(EVIDENCE, [
            case(uri='/api/cart', body={'user': {'id': 7}}, headers=[('Authorization', 'Bearer T')]),
            case(uri='/api/cart?', body={'user': {'id': 7}}, headers=[('Authorization', 'Bearer T')]),
            case(uri='/api/cart?user=8', body={'user': {'id': 7}}, headers=[('Authorization', 'Bearer T')]),
        ], ownership=config)
        records = [json.loads(line) for line in lines]
        self.assertEqual([False, True, True], [row['evidence']['request']['query_present'] for row in records])
        self.assertEqual([False, True, True], [row['evidence']['self'] is None for row in records])
        self.assertNotIn('user=8', '\n'.join(lines))
        malformed, = run_module(EVIDENCE, [
            case(uri='/api/cart', body={'user': {'id': 7}}, headers=[('Authorization', 'Bearer T')]),
        ], ownership={'selves': {'GET /api/cart': {'user': '/user/id', 'query_absent': 'yes'}}})
        self.assertIsNone(json.loads(malformed)['evidence']['self'])

    COOKIE_OWNERSHIP = {'owners': OWNERSHIP['owners'],
                        'logins': {'POST /api/login': {'cookie': 'memos_session', 'user': '/user/id'}}}
    SESSION = 'SESSION-SECRET-ALICE-1'

    def cookie_flow(self, set_cookies, status=200, requester=None):
        from ap_eye.ops import operations
        cookie = requester or f'memos_session={self.SESSION}; theme=dark'
        lines = run_module(EVIDENCE, [
            case(method='POST', uri='/api/login', status=status, body={'user': {'id': 7}, 'email': 'a@x.example'},
                 headers=[('Content-Length', '0')], set_cookies=set_cookies),
            case(uri='/api/users/7', body={'user': {'id': 7}}, headers=[('Cookie', cookie)]),
            case(uri='/api/users/8', body={'user': {'id': 8}}, headers=[('Cookie', cookie)]),
            case(uri='/api/users/9', body={'user': {'id': 9}}, headers=[('Cookie', 'memos_session=FORGED-SESSION')]),
            case(uri='/api/users/10', body={'user': {}}, headers=[('Cookie', cookie)]),
            case(uri='/api/users/11', body={'user': {'id': 11}}, headers=[('Authorization', 'Bearer BEARER-BOB')]),
        ], ownership=self.COOKIE_OWNERSHIP)
        events, summary = read_gateway_log(lines)
        self.assertEqual(0, summary['failed'])
        projected = []
        with patch.object(operations, 'list_apis', return_value=[]):
            operations.normalize_events(None, events, ownership=Ownership(self.COOKIE_OWNERSHIP), projected=projected)
        return lines, [p['features']['owner_is_other'] for p in projected]

    def test_cookie_login_evidence_links_own_and_other_end_to_end(self):
        lines, flags = self.cookie_flow(f'memos_session={self.SESSION}; Path=/; HttpOnly; SameSite=Lax')
        self.assertEqual({'token': jprint(self.SESSION), 'user': pseud(7)}, json.loads(lines[0])['evidence']['login'])
        self.assertEqual([0, 1, -1, -1, -1], flags)  # own, other, forged cookie, no owner, bearer (not this session)
        joined = '\n'.join(lines)
        for secret in (self.SESSION, 'FORGED-SESSION', 'BEARER-BOB', 'a@x.example'):
            self.assertNotIn(secret, joined)
        self.assertNotIn('set-cookie', joined.lower())

    def test_cookie_login_without_trustworthy_set_cookie_stays_unknown(self):
        good = f'memos_session={self.SESSION}'
        bad = {'missing': None, 'other_name': 'sid=abc', 'malformed': 'memos_session', 'empty': 'memos_session=; Path=/',
               'overlong': 'memos_session=' + 'x' * 5000, 'duplicate': [good, 'memos_session=OTHER-SESSION'],
               'junk': [None]}
        for name, cookies in bad.items():
            with self.subTest(name):
                lines, flags = self.cookie_flow(cookies)
                self.assertIsNone(json.loads(lines[0])['evidence']['login'])
                self.assertEqual([-1] * 5, flags)
                self.assertNotIn(self.SESSION, '\n'.join(lines))
        _, flags = self.cookie_flow(good, status=401)  # failed login
        self.assertEqual([-1] * 5, flags)
        _, flags = self.cookie_flow([good, 'theme=dark'])  # unrelated cookies alongside are fine
        self.assertEqual([0, 1], flags[:2])

    def test_real_lines_flow_through_collector_and_causal_derivation(self):
        from ap_eye.ops import operations
        lines = self.lines([self.login_case(),
                            case(uri='/api/users/7', body={'user': {'id': 7}}, headers=[('Authorization', 'Bearer ALICE-TOKEN-1')]),
                            case(uri='/api/users/8', body={'user': {'id': 8}}, headers=[('Authorization', 'Bearer ALICE-TOKEN-1')]),
                            case(uri='/api/users/9', body={'user': {'id': 9}}, headers=[('Authorization', 'Bearer FORGED-TOKEN')]),
                            case(uri='/api/users/10', body={'user': {}}, headers=[('Authorization', 'Bearer ALICE-TOKEN-1')])])
        events, summary = read_gateway_log(lines)
        self.assertEqual(0, summary['failed'])
        projected = []
        with patch.object(operations, 'list_apis', return_value=[]):
            safe, anonymous = operations.normalize_events(None, events, ownership=Ownership(OWNERSHIP), projected=projected)
        self.assertEqual(1, anonymous)  # the login itself carries no token yet
        self.assertEqual([0, 1, -1, -1], [p['features']['owner_is_other'] for p in projected])
        self.assertEqual(['ok', 'ok', 'ok', 'no_owner'], [r['owner_status'] for r in safe])
        self.assertTrue(all(request_row(p['features']) is not None for p in projected))
        self.assertTrue(all(p['features']['response_object_count'] == 1 for p in projected[:3]))

    def test_python_and_njs_owner_extraction_agree(self):
        bodies = {'object': {'user': {'id': 7}}, 'string_id': {'user': {'id': 'u-9'}}, 'bool': {'user': {'id': True}},
                  'float': {'user': {'id': 1.5}}, 'empty': {'user': {'id': ''}}, 'null': {'user': {'id': None}},
                  'nested_missing': {'user': {}}, 'list_top': [{'user': {'id': 7}}], 'huge': {'user': {'id': 2 ** 60}}}
        lines = self.lines([case(uri='/api/users/1', body=b) for b in bodies.values()])
        rule = Ownership(OWNERSHIP).owner_rule('GET', '/api/users/1')
        for (name, body), line in zip(bodies.items(), lines):
            with self.subTest(name):
                owners, status = response_owners({'status': 200, 'response': {'logged': 'full', 'content': body}}, rule)
                js = json.loads(line)['evidence']['owners']
                self.assertIn(js['status'], EVIDENCE_OWNER_STATUSES)
                if name == 'huge':  # beyond 2**53 njs cannot hold the integer exactly: unknown, never a wrong id
                    self.assertEqual(('no_owner', []), (js['status'], js['ids']))
                    continue
                self.assertEqual(sorted({pseud(o) for o in owners}), js['ids'])
                self.assertEqual(status, js['status'])

    def test_notes_visibility_public_exclusion_matches_python(self):
        bodies = [{'data': [{'owner': 'bob', 'vis': 'PUBLIC'}]},
                  {'data': [{'owner': 'bob', 'vis': 'PUBLIC'}, {'owner': 'alice', 'vis': 'PRIVATE'}]},
                  {'data': [{'owner': 'alice', 'vis': 'PRIVATE'}, {'owner': 'bob', 'vis': 'PRIVATE'}, {'owner': 'alice'}]},
                  {'data': []}, {'other': 1}, {'data': 'x'}]
        lines = self.lines([case(uri='/api/notes', body=b) for b in bodies])
        rule = Ownership(OWNERSHIP).owner_rule('GET', '/api/notes')
        for body, line in zip(bodies, lines):
            owners, status = response_owners({'status': 200, 'response': {'logged': 'full', 'content': body}}, rule)
            js = json.loads(line)['evidence']['owners']
            self.assertEqual((sorted({pseud(o) for o in owners}), status), (js['ids'], js['status']), body)

    def test_non_success_and_unconfigured_routes_have_no_owner_evidence(self):
        lines = self.lines([case(uri='/api/users/7', status=403, body={'user': {'id': 7}}),
                            case(uri='/api/other/7', body={'user': {'id': 7}}),
                            case(method='POST', uri='/api/login', status=401, body={'token': 'T', 'user': {'id': 7}})])
        got = [(json.loads(line)['evidence']['owners']['status'], json.loads(line)['evidence']['login']) for line in lines]
        self.assertEqual([('no_success', None), ('not_configured', None), ('not_configured', None)], got)

    def test_without_a_key_there_are_no_fingerprints_and_no_ownership_evidence(self):
        lines = run_module(EVIDENCE, [self.login_case(), case(uri='/api/users/7', body={'user': {'id': 7}},
                                                              headers=[('Authorization', 'Bearer ALICE-TOKEN-1')])],
                           ownership=OWNERSHIP, key=None)
        for line in lines:
            record = json.loads(line)
            self.assertNotIn('authorization', record['request']['headers'])
            self.assertIsNone(record['evidence']['login'])
            self.assertEqual([], record['evidence']['owners']['ids'])
            self.assertEqual('', record['client']['ip'])
        self.assertNotIn('ALICE-TOKEN-1', ''.join(lines))

    def test_broken_ownership_config_means_not_configured_never_a_guess(self):
        lines = run_module(EVIDENCE, [case(uri='/api/users/7', body={'user': {'id': 7}})], ownership='{not json')
        self.assertEqual('not_configured', json.loads(lines[0])['evidence']['owners']['status'])


# --------------------------------------------------------------------------------------------------------------
# privacy: zero leakage matrix
# --------------------------------------------------------------------------------------------------------------
MARKERS = ('LEAKQ-1', 'LEAKQ-2', 'victim@example.com', 'victim%40example.com', 'MARKER-NOTE-777', '4111111111111111',
           '$2b$12$fixturehashABCDEFGHIJ', 'OWNERID-4242', 'LOGINTOKEN-abc', 'SECRETTOKEN-9', 'REQBODY-LEAK-31', '37.123456',
           'X-Secret-Header-Value', 'SETCOOKIE-LEAK', 'sessioncookie-SECRET', 'alice-the-user', 'plainpassword!')
FIXTURE_USER = {'user': {'id': 'OWNERID-4242', 'username': 'alice-the-user', 'email': 'victim@example.com',
                         'password': '$2b$12$fixturehashABCDEFGHIJ', 'credit_card': '4111111111111111',
                         'notes': 'MARKER-NOTE-777', 'lat': 37.123456, 'lng': 127.0}}
LEAK_OWNERSHIP = {'owners': {'GET /api/users/{id}': {'owner': '/user/id'}},
                  'logins': {'POST /api/login': {'token': '/token', 'user': '/user/id'}},
                  'selves': {'GET /api/profile': {'user': '/user/id'}}}


def leak_cases():
    auth = [('Authorization', 'Bearer SECRETTOKEN-9'), ('Cookie', 'sid=sessioncookie-SECRET; theme=dark'),
            ('X-Secret-Header', 'X-Secret-Header-Value'), ('User-Agent', 'curl/8.0 LEAKQ-2')]
    big = {'user': {**FIXTURE_USER['user'], 'pad': 'z' * 70000}}
    return {
        'ordinary_read': case(uri='/api/users/42?note=LEAKQ-1&email=victim%40example.com&q=plainpassword!', headers=auth,
                              body=FIXTURE_USER),
        'login': case(method='POST', uri='/api/login', headers=[('Content-Length', '60'), ('User-Agent', 'curl/8.0')],
                      body={'token': 'LOGINTOKEN-abc', **FIXTURE_USER}, response_headers={'Set-Cookie': 'sid=SETCOOKIE-LEAK; HttpOnly'}),
        'post_with_body': case(method='POST', uri='/api/users/42', headers=auth + [('Transfer-Encoding', 'chunked')],
                               request_body='{"password": "plainpassword!", "note": "REQBODY-LEAK-31"}', body=FIXTURE_USER),
        'array': case(uri='/api/users/42', headers=auth, body=[FIXTURE_USER, FIXTURE_USER]),
        'chunked_response': case(uri='/api/users/42', headers=auth, body=FIXTURE_USER, chunk=11),
        'over_64k': case(uri='/api/users/42', headers=auth, body=big),
        'malformed_json': case(uri='/api/users/42', headers=auth,
                               body='{"user": {"email": "victim@example.com", "notes": "MARKER-NOTE-777"'),
        'error_403': case(uri='/api/users/42', headers=auth, status=403, body={'error': 'victim@example.com', **FIXTURE_USER}),
        'error_500_html': case(uri='/api/users/42?x=LEAKQ-1', headers=auth, status=500, content_type='text/html',
                               body='<pre>OWNERID-4242 MARKER-NOTE-777 4111111111111111</pre>'),
    }


def leaks(text):
    return [marker for marker in MARKERS if marker in text]


def strings_of(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings_of(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings_of(value)


SAFE_STRING = re.compile(r'hmac:[0-9a-f]{16}|20\d\d-\d\d-\d\dT[0-9:]+\+00:00|memos\.test|derived|private|public|unknown|none|'
                         r'tool|browser|app|scanner|other|ok|no_body|no_owner|no_success|not_configured|GET|POST|'
                         r'ap-eye\.request-evidence/1|[0-9a-f]{32}|sid|theme|')


def as_filebeat_doc(line):
    """The documented ``filebeat.yml`` mapping (ndjson target ``gw`` -> http.* / url.* / ap_eye.*), reproduced in Python."""
    gw = json.loads(line)
    return {'@timestamp': gw['time'], 'http': {'request': {'id': gw.get('request_id'), 'method': gw['method']},
                                               'response': {'status_code': gw['status']}},
            'url': {'domain': gw.get('host'), 'path': gw['path'], 'query': gw.get('query')},
            'ap_eye': {name: gw[name] for name in ('client', 'connection', 'duration_ms', 'request', 'response', 'evidence')
                       if name in gw}}


@unittest.skipUnless(NODE, 'node is required to execute evidence.js')
class EvidenceLeakTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = leak_cases()
        cls.lines = dict(zip(cls.cases, run_module(EVIDENCE, list(cls.cases.values()), ownership=LEAK_OWNERSHIP)))

    def test_markers_really_are_in_the_input_so_the_matrix_can_fail(self):
        text = raw_input_text(self.cases.values())
        for marker in MARKERS:
            self.assertIn(marker, text + json.dumps(self.cases), marker)
        # the existing full-body logger masks by key NAME only: it would have persisted notes/email/card/owner id
        self.assertIn('const SECRET = /(password|passwd|pwd|secret|token', (GATEWAY / 'log.js').read_text(encoding='utf-8'))

    def test_profile_privacy_in_gateway_and_collector(self):
        for query in ("", "?email=victim%40example.com"):
            with self.subTest(query=query):
                profile = case(uri="/api/profile" + query, chunk=7, body=FIXTURE_USER, headers=[
                    ("Authorization", "Bearer SECRETTOKEN-9"), ("Cookie", "sid=sessioncookie-SECRET")])
                line, = run_module(EVIDENCE, [profile], ownership=LEAK_OWNERSHIP)
                self.assertEqual([], leaks(line))
                event = to_event(json.loads(line))
                self.assertEqual([], leaks(json.dumps(event)))
                self.assertIsNone(event["query"])
                self.assertEqual("derived", event["response"]["logged"])
                self.assertIsNone(event["response"]["content"])

    def test_v1_privacy_compatibility(self):
        record = json.loads(self.lines["ordinary_read"])
        evidence = record["evidence"]
        self.assertEqual("ap-eye.request-evidence/1", evidence["schema"])
        evidence.pop("config", None)
        expected = to_event(record)["evidence"]
        self.assertIsNotNone(expected)
        self.assertNotIn("config", expected)
        evidence["extra"] = FIXTURE_USER
        self.assertEqual(expected, to_event(record)["evidence"])
        for invalid in ({"schema": "unsupported"}, {"config": "invalid"}, {"owners": None},
                        {"self": {"credential": "raw-token", "user": pseud(7)}}):
            with self.subTest(invalid=invalid):
                event = to_event({**record, "evidence": {**evidence, **invalid}})
                self.assertIsNone(event["evidence"])
                self.assertEqual([], leaks(json.dumps(event)))

        profile, = run_module(EVIDENCE, [
            case(uri='/api/profile', body=FIXTURE_USER,
                 headers=[('Authorization', 'Bearer SECRETTOKEN-9')]),
        ], ownership=LEAK_OWNERSHIP)
        profile = json.loads(profile)
        profile['evidence']['self']['raw'] = FIXTURE_USER
        safe = to_event(profile)['evidence']['self']
        self.assertEqual({'credential', 'user'}, set(safe))
        self.assertEqual([], leaks(json.dumps(safe)))

    def test_gateway_file_line_has_no_marker_in_any_scenario(self):
        for name, line in self.lines.items():
            with self.subTest(name):
                self.assertEqual([], leaks(line))

    def test_only_fingerprints_numbers_and_fixed_words_cross_the_boundary(self):
        for name, line in self.lines.items():
            with self.subTest(name):
                record = json.loads(line)
                record.pop('path')  # persisted by design (needed for record_sequential), never query/body
                self.assertNotIn('?', json.loads(line)['path'])
                for text in strings_of(record):
                    self.assertRegex(text, '^(?:' + SAFE_STRING.pattern + ')$')

    def test_collector_event_rule_rows_projection_scoring_and_exports_have_no_marker(self):
        from ap_eye.model.stage2 import ml_observation
        from ap_eye.ops import operations
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            events, summary = read_gateway_log(list(self.lines.values()))
            self.assertEqual(0, summary['failed'])
            projected = []
            with patch.object(operations, 'list_apis', return_value=[]):
                safe, _ = operations.normalize_events(None, events, ownership=Ownership(LEAK_OWNERSHIP), projected=projected)
            with TemporaryDirectory() as tmp:
                _, path = fitted(Path(tmp), api='GET /api/users/{id}')
                projections = [p for p in projected if p['api_id'] == 'GET /api/users/{id}']
                result = score_requests(load_bundle(path), projections)
                exported = json.dumps({'api_id': 'GET /api/users/{id}', 'requests': projections})
            observation = ml_observation(result)
        artifacts = {'events': json.dumps(events), 'rule_rows': json.dumps(safe), 'projection': json.dumps(projected),
                     'ml_result': json.dumps(result), 'stage2_observation': json.dumps(observation or {}),
                     'training_export': exported, 'stdout': out.getvalue(), 'stderr': err.getvalue()}
        for name, text in artifacts.items():
            with self.subTest(name):
                self.assertEqual([], leaks(text))
        self.assertGreater(len(projected), 5)

    def test_filebeat_mapping_round_trip_is_lossless_and_leak_free(self):
        for name, line in self.lines.items():
            with self.subTest(name):
                doc = as_filebeat_doc(line)
                self.assertEqual([], leaks(json.dumps(doc)))
                self.assertEqual(to_event(json.loads(line)), to_event(to_record(doc)))  # ES _source -> same event
        mapping = (GATEWAY / 'filebeat' / 'filebeat.yml').read_text(encoding='utf-8')
        self.assertRegex(mapping, r'from: gw\.evidence, to: ap_eye\.evidence')

    def test_no_raw_owner_id_survives_but_pseudonyms_are_consistent(self):
        read = json.loads(self.lines['ordinary_read'])
        login = json.loads(self.lines['login'])
        self.assertEqual([pseud('OWNERID-4242')], read['evidence']['owners']['ids'])
        self.assertEqual(pseud('OWNERID-4242'), login['evidence']['login']['user'])
        self.assertEqual(jprint('LOGINTOKEN-abc'), login['evidence']['login']['token'])
        self.assertEqual(jprint('SECRETTOKEN-9'), read['request']['headers']['authorization'])

    def test_degenerate_and_over_limit_responses_degrade_to_unknown_not_to_a_leak(self):
        over = json.loads(self.lines['over_64k'])
        self.assertIsNone(over['evidence']['response']['objects'])
        self.assertEqual(('no_body', []), (over['evidence']['owners']['status'], over['evidence']['owners']['ids']))
        self.assertGreater(over['response']['body']['bytes'], 70000)
        malformed = json.loads(self.lines['malformed_json'])
        self.assertEqual(('no_body', None), (malformed['evidence']['owners']['status'], malformed['evidence']['response']['objects']))
        self.assertEqual('no_success', json.loads(self.lines['error_403'])['evidence']['owners']['status'])
        html = json.loads(self.lines['error_500_html'])
        self.assertEqual(('no_success', None), (html['evidence']['owners']['status'], html['evidence']['response']['objects']))


class EvidenceSchemaTests(unittest.TestCase):
    def test_collector_rejects_foreign_or_malformed_evidence_and_never_copies_extra_keys(self):
        good = {'schema': EVIDENCE_SCHEMA, 'request': {'query_params': 2}, 'response': {'objects': 3},
                'owners': {'status': 'ok', 'ids': ['hmac:0123456789abcdef']}, 'login': None}
        base = {'time': '2026-11-26T01:02:03+00:00', 'method': 'GET', 'path': '/x', 'status': 200}
        self.assertEqual(good, to_event({**base, 'evidence': {**good, 'body': 'LEAKED', 'email': 'a@b'}})['evidence'])
        for broken in ({**good, 'schema': 'other/1'}, {**good, 'owners': {'status': 'weird', 'ids': []}},
                       {**good, 'owners': {'status': 'ok', 'ids': ['plain-owner-id']}},
                       {**good, 'owners': {'status': 'ok', 'ids': ['hmac:%s' % ('a' * 100)]}},
                       {**good, 'login': {'token': 'raw-token', 'user': 'hmac:abc123'}},
                       {**good, 'owners': {'status': 'ok', 'ids': ['hmac:abcdef0123'] * 65}}, 'text', [], 7):
            with self.subTest(str(broken)[:50]):
                self.assertIsNone(to_event({**base, 'evidence': broken})['evidence'])
        self.assertIsNone(to_event(base)['evidence'])

    def test_status_vocabulary_matches_ownership_module(self):
        self.assertEqual(tuple(OWNER_STATUSES), tuple(EVIDENCE_OWNER_STATUSES))

    def test_session_grouping_sees_the_evidence_login_token(self):
        from ap_eye.collector import session
        issued = {'ap_eye': {'evidence': {'login': {'token': 'hmac:0123456789abcdef'}}}}
        self.assertTrue(session._someone_else(issued))
        self.assertFalse(session._someone_else({'ap_eye': {'evidence': {'login': None}}}))


# --------------------------------------------------------------------------------------------------------------
# metadata.js (target-app gateway): unchanged behaviour, now mapped to the /2 request fields
# --------------------------------------------------------------------------------------------------------------
@unittest.skipUnless(NODE, 'node is required to execute metadata.js')
class GatewayMetadataFeatureTests(unittest.TestCase):
    """metadata.js never logs response bytes or bodies, so under /2 its requests are HELD (unscorable), by design."""

    def meta(self, **kwargs):
        return parsed(module=METADATA, **kwargs)

    def test_only_evidence_uses_pinned_id_and_buffered_body(self):
        stored = 'b' * 32
        incoming = '3F2B8C1E-5A7D-4E0F-9B6A-1C2D3E4F5A6B'
        chunked = case(method='POST', headers=[('X-Request-ID', incoming), ('Transfer-Encoding', 'chunked')],
                       request_body='가나', nginx_request_id='C' * 32)
        fallback = case(headers=[('X-Request-ID', 'invalid')], nginx_request_id='D' * 32)
        evidence = run_module(EVIDENCE, [dict(chunked, stored_id=stored), dict(fallback, stored_id='invalid')])
        metadata = run_module(METADATA, [dict(chunked, metadata_only=True), dict(fallback, metadata_only=True)])
        self.assertEqual([stored, 'd' * 32], [json.loads(line)['request_id'] for line in evidence])
        self.assertEqual([incoming.lower(), 'd' * 32], [json.loads(line)['request_id'] for line in metadata])
        self.assertEqual(6, json.loads(evidence[0])['request']['body']['bytes'])
        self.assertNotIn('body', json.loads(metadata[0])['request'])

    def test_get_without_query_or_body_measures_request_side_only_and_is_held(self):
        _, event = self.meta(headers=[('Authorization', 'Bearer ' + SECRET_TOKEN)])
        found = features(event)
        self.assertEqual((0, 0, 2, 12, -1, -1), (found['request_bytes'], found['query_param_count'], found['status_class'],
                                                  found['duration_ms'], found['response_bytes'], found['response_object_count']))
        self.assertEqual((-1, -1), (found['record_sequential'], found['owner_is_other']))
        self.assertIsNone(request_row(found))  # no response size -> mandatory field missing -> held, not zero-filled

    def test_query_presence_without_text_is_not_a_count(self):
        line, event = self.meta(uri='/api/v1/memos?filter=' + SECRET_QUERY)
        self.assertIs(json.loads(line)['query_present'], True)
        self.assertIsNone(event['query'])
        self.assertEqual(-1, features(event)['query_param_count'])  # a query existed, how many parameters is unknown
        for uri in ('/api/v1/memos', '/api/v1/memos?'):
            self.assertEqual(0, features(self.meta(uri=uri)[1])['query_param_count'])

    def test_request_body_bytes_framing(self):
        line, event = self.meta(method='POST', headers=[('Content-Length', '321'), ('Content-Type', 'application/json')])
        self.assertEqual({'bytes': 321}, json.loads(line)['request']['body'])
        self.assertEqual(321, features(event)['request_bytes'])
        self.assertEqual(0, features(self.meta(method='DELETE')[1])['request_bytes'])
        for name, kwargs in {'chunked': dict(headers=[('Transfer-Encoding', 'chunked')]),
                             'duplicate_length': dict(headers=[('Content-Length', '5'), ('content-length', '6')]),
                             'malformed_length': dict(headers=[('Content-Length', '12abc')]),
                             'http2_without_length': dict(protocol='HTTP/2.0')}.items():
            with self.subTest(name):
                line, event = self.meta(method='POST', **kwargs)
                self.assertNotIn('body', json.loads(line)['request'])
                self.assertEqual(-1, features(event)['request_bytes'])

    def test_no_raw_query_body_or_credential_is_retained_and_its_fingerprint_rule_differs_from_evidence(self):
        line, _ = self.meta(method='POST', uri='/api/v1/memos?filter=' + SECRET_QUERY,
                            headers=[('Authorization', 'Bearer ' + SECRET_TOKEN), ('Cookie', 'memos_session=' + SECRET_TOKEN),
                                     ('Content-Length', str(len(SECRET_BODY)))])
        for secret in (SECRET_QUERY, SECRET_BODY, SECRET_TOKEN, 'filter='):
            self.assertNotIn(secret, line)
        record = json.loads(line)
        # metadata.js: hmac of the WHOLE header value (scheme included), 24 hex. evidence.js strips the scheme (16 hex);
        # the two loggers must never be mixed within one fixture (request_ml_targets.common.gateway_fingerprint selects).
        expected = hmac.new(LOG_KEY.encode(), ('Bearer ' + SECRET_TOKEN).encode(), hashlib.sha256).hexdigest()
        self.assertEqual('hmac:' + expected[:24], record['request']['headers']['authorization'])
        evidence_line = run_module(EVIDENCE, [case(headers=[('Authorization', 'Bearer ' + SECRET_TOKEN)])])[0]
        self.assertEqual(jprint(SECRET_TOKEN), json.loads(evidence_line)['request']['headers']['authorization'])

    def test_historical_metadata_without_the_new_fields_stays_held(self):
        old = {'time': '2026-11-26T01:02:03+00:00', 'method': 'GET', 'path': '/api/v1/memos', 'status': 200,
               'duration_ms': 12, 'request': {'headers': {}}}
        events, summary = read_gateway_log([json.dumps(old)])
        self.assertEqual(0, summary['failed'])
        self.assertIsNone(events[0]['query_present'])
        self.assertIsNone(events[0]['evidence'])
        found = features(events[0])
        self.assertEqual((-1, -1, -1), (found['query_param_count'], found['request_bytes'], found['response_bytes']))
        self.assertIsNone(request_row(found))

    def test_non_boolean_query_presence_is_unknown_not_coerced(self):
        for value in ('false', 0, 1, 'yes', None, []):
            with self.subTest(value=value):
                record = {'time': '2026-11-26T01:02:03+00:00', 'method': 'GET', 'path': '/x', 'status': 200,
                          'query_present': value, 'request': {'headers': {}, 'body': {'bytes': 0}}}
                events, _ = read_gateway_log([json.dumps(record)])
                self.assertIsNone(events[0]['query_present'])
                self.assertEqual(-1, features(events[0])['query_param_count'])

    def test_main_gateway_query_text_wins_over_query_present(self):
        record = {'time': '2026-11-26T01:02:03+00:00', 'method': 'GET', 'path': '/x', 'status': 200, 'query': 'a=1&b=2',
                  'query_present': False, 'duration_ms': 1, 'request': {'headers': {}, 'body': {'bytes': 0, 'logged': 'empty'}}}
        events, _ = read_gateway_log([json.dumps(record)])
        self.assertEqual(2, features(events[0])['query_param_count'])

    def test_validated_opaque_correlation_is_emitted(self):
        uuid = '3f2b8c1e-5a7d-4e0f-9b6a-1c2d3e4f5a6b'
        self.assertEqual(uuid, self.meta(headers=[('X-Request-ID', uuid)])[1]['request_id'])
        for value in ('Bearer ' + SECRET_TOKEN, SECRET_TOKEN, 'g' * 32, '../../etc/passwd'):
            line, _ = self.meta(headers=[('X-Request-ID', value)])
            self.assertNotIn('request_id', json.loads(line))
            self.assertNotIn(SECRET_TOKEN, line)


@unittest.skipUnless(NODE, 'node is required to execute evidence.js')
class EvidenceRoutingTests(unittest.TestCase):
    """Real evidence.js output scored by a TEST-ONLY fixture model; proves reachability, not detector quality."""
    API = 'GET /x'

    def projected(self, lines, **flags):
        events, _ = read_gateway_log(lines)
        return project_requests([{'event': e, 'api_id': self.API, 'actor': 'a', **flags} for e in events])

    def test_real_gateway_requests_are_scored_per_request_and_clear_routes_to_no_signal(self):
        lines = run_module(EVIDENCE, [case(uri=f'/x?p={i}' if i % 2 else '/x', body={'i': i},
                                            headers=[('Authorization', 'Bearer t')]) for i in range(3)])
        requests = self.projected(lines)
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp), api=self.API)
            result = score_requests(load_bundle(path), requests)
        self.assertEqual(('ok', 3, 3), (result['status'], result['request_count'], result['scored_count']))
        self.assertEqual({'owner_unknown': 3, 'owner_known': 0, 'owner_other': 0, 'sequence_unknown': 3,
                          'object_count_unknown': 0}, result['coverage'])
        for item in result['requests']:
            self.assertFalse({'path', 'query', 'request_id', 'actor'} & set(item))
        if not result['anomalous']:
            self.assertEqual('no_signal', route_first_stage({'status': 'ok', 'alert': False}, result)['state'])

    def test_one_unmeasurable_request_makes_the_window_unclearable(self):
        lines = run_module(EVIDENCE, [case(body={}), case(method='POST', headers=[('Transfer-Encoding', 'chunked')], body={})])
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp), api=self.API)
            result = score_requests(load_bundle(path), self.projected(lines))
        if result['status'] == 'ok':
            self.assertTrue(result['anomalous'])  # only a hit may survive an unmeasured sibling
        else:
            self.assertEqual('insufficient_data', result['status'])
            self.assertEqual({'missing_feature': 1}, result['held_reasons'])
            self.assertEqual('insufficient', route_first_stage({'status': 'ok', 'alert': False}, result)['state'])


# --------------------------------------------------------------------------------------------------------------
# real nginx + real njs (opt-in: needs a running Docker daemon and the nginx image; creates ONE uniquely named,
# labelled container of its own and removes it; never touches any other container, network or volume)
# --------------------------------------------------------------------------------------------------------------
NGINX_IMAGE = os.environ.get('AP_EYE_NGINX_IMAGE', 'nginx:1.31.5-alpine')


def docker_exe():
    for candidate in (shutil.which('docker'), 'C:/Users/imcas/AppData/Local/Programs/DockerDesktop/resources/bin/docker.exe'):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def docker_ready():
    exe = docker_exe()
    if exe is None or os.environ.get('AP_EYE_RUN_NGINX_PROBE') != '1':
        return False
    try:
        return subprocess.run([exe, 'image', 'inspect', NGINX_IMAGE], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


STUB = """
    server {
        listen 127.0.0.1:9000;
        access_log off;
        default_type application/json;
        location = /api/login { return 200 '{"token":"LOGINTOKEN-abc","user":{"id":"OWNERID-4242","email":"victim@example.com","password":"hashFIXTURE-abcdef"}}'; }
        location = /api/profile { return 200 '{"user":{"id":"OWNERID-4242","email":"victim@example.com","notes":"MARKER-NOTE-777"}}'; }
        location /api/users/ { return 200 '{"user":{"id":"OWNERID-4242","email":"victim@example.com","notes":"MARKER-NOTE-777","credit_card":"4111111111111111"}}'; }
        location /api/list { return 200 '[{"user":{"id":1}},{"user":{"id":2}},{"user":{"id":3}}]'; }
        location /api/bad { return 200 '{"user": {"email": "victim@example.com"'; }
        location /api/err { return 403 '{"error":"victim@example.com"}'; }
        location /api/big.json { root /srv; }
    }
}
"""


@unittest.skipUnless(docker_ready(), 'set AP_EYE_RUN_NGINX_PROBE=1 with a running Docker daemon and the nginx image to run')
class EvidenceRealNginxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import time
        import uuid
        cls.exe = docker_exe()
        cls.name = 'apeye-reqml-evidence-' + uuid.uuid4().hex[:12]
        cls.tmp = TemporaryDirectory()
        base = Path(cls.tmp.name)
        (base / 'logs').mkdir()
        conf = (GATEWAY / 'nginx.evidence.conf').read_text(encoding='utf-8').replace('${AP_EYE_UPSTREAM}', '127.0.0.1:9000')
        (base / 'nginx.conf').write_text(conf.rstrip().rstrip('}') + STUB, encoding='utf-8', newline='\n')
        ownership = json.dumps(LEAK_OWNERSHIP)
        cls.docker('run', '-d', '--name', cls.name, '--label', 'apeye.owner=reqml-evidence-test',
                   '-e', 'AP_EYE_LOG_KEY=' + LOG_KEY, '-e', 'AP_EYE_OWNERSHIP=' + ownership,
                   '-v', f'{(base / "nginx.conf").as_posix()}:/etc/nginx/nginx.conf:ro',
                   '-v', f'{(GATEWAY / "evidence.js").as_posix()}:/etc/nginx/njs/evidence.js:ro',
                   '-v', f'{(GATEWAY / "log.js").as_posix()}:/etc/nginx/njs/log.js:ro',
                   '-v', f'{(GATEWAY / "origin.js").as_posix()}:/etc/nginx/njs/origin.js:ro',
                   '-v', f'{(base / "logs").as_posix()}:/var/log/ap_eye', NGINX_IMAGE, check=True)
        cls.docker('exec', cls.name, 'sh', '-c',
                   'mkdir -p /srv/api && awk \'BEGIN{printf "{\\"user\\":{\\"id\\":\\"OWNERID-4242\\",\\"pad\\":\\""; '
                   'for(i=0;i<80000;i++) printf "z"; printf "\\"}}"}\' > /srv/api/big.json', check=True)
        for _ in range(30):
            if cls.curl('http://127.0.0.1:8080/api/list')[0].startswith('HTTP/1.1 200'):
                break
            time.sleep(0.5)
        (base / 'logs' / 'access.log').write_text('', encoding='utf-8')
        cls.replies = {}
        auth = ['-H', 'Authorization: Bearer SECRETTOKEN-9']
        for key, args in {
                'login': ['-X', 'POST', '-H', 'Content-Length: 0', 'http://127.0.0.1:8080/api/login'],
                'profile': [*auth, 'http://127.0.0.1:8080/api/profile'],
                'read': [*auth, 'http://127.0.0.1:8080/api/users/42?note=LEAKQ-1&email=victim%40example.com&a=2'],
                'list': [*auth, 'http://127.0.0.1:8080/api/list'], 'bad': [*auth, 'http://127.0.0.1:8080/api/bad'],
                'err': [*auth, 'http://127.0.0.1:8080/api/err'], 'big': [*auth, 'http://127.0.0.1:8080/api/big.json'],
                'chunked': ['-X', 'POST', *auth, '-H', 'Transfer-Encoding: chunked', '-d',
                            '{"password":"plainpassword!","note":"REQBODY-LEAK-31"}', 'http://127.0.0.1:8080/api/users/42'],
                'client_id': [*auth, '-H', 'X-Request-ID: 3f2b8c1e-5a7d-4e0f-9b6a-1c2d3e4f5a6b', 'http://127.0.0.1:8080/api/list'],
                'bad_client_id': [*auth, '-H', 'X-Request-ID: Bearer SECRETTOKEN-9', 'http://127.0.0.1:8080/api/list']}.items():
            cls.replies[key] = cls.curl(*args)[1]
        time.sleep(1)
        cls.lines = [json.loads(line) for line in (base / 'logs' / 'access.log').read_text(encoding='utf-8').splitlines()]
        cls.raw_log = (base / 'logs' / 'access.log').read_text(encoding='utf-8')
        cls.container_output = cls.docker('logs', cls.name)

    @classmethod
    def docker(cls, *args, check=False):
        done = subprocess.run([cls.exe, *args], capture_output=True, text=True, timeout=120)
        if check and done.returncode:
            raise AssertionError(done.stderr)
        return done.stdout + done.stderr

    @classmethod
    def curl(cls, *args):
        out = cls.docker('exec', cls.name, 'curl', '-s', '-i', '-m', '10', *args)
        head = out.split('\r\n\r\n')[0]
        ident = next((line.split(': ', 1)[1] for line in head.splitlines() if line.lower().startswith('x-request-id')), None)
        return out.replace('\r\n', '\n'), ident

    @classmethod
    def tearDownClass(cls):
        cls.docker('rm', '-f', cls.name)  # only the container this class created (unique name + label)
        cls.tmp.cleanup()

    def line(self, key):
        return self.lines[list(self.replies).index(key)]

    def test_one_log_line_per_request_and_the_echoed_correlation_id_is_the_logged_one(self):
        self.assertEqual(len(self.replies), len(self.lines))
        for key, ident in self.replies.items():
            with self.subTest(key):
                self.assertRegex(ident or '', r'^[0-9a-f-]{32,36}$')
                self.assertEqual(ident, self.line(key)['request_id'])
        self.assertEqual('3f2b8c1e-5a7d-4e0f-9b6a-1c2d3e4f5a6b', self.replies['client_id'])  # valid client id kept
        self.assertNotIn('SECRETTOKEN', self.replies['bad_client_id'] or '')  # an unsafe one is replaced, never echoed

    def test_real_nginx_measurements_and_ownership_evidence(self):
        events, summary = read_gateway_log([json.dumps(line) for line in self.lines])
        self.assertEqual(0, summary['failed'])
        found = dict(zip(self.replies, events))
        self.assertEqual((3, 3), (features(found['read'])['query_param_count'], features(found['list'])['response_object_count']))
        self.assertEqual(80039, found['big']['response']['bytes'])
        self.assertEqual(-1, features(found['big'])['response_object_count'])  # > 64 KiB: size known, objects unknown
        self.assertEqual(-1, features(found['bad'])['response_object_count'])
        self.assertEqual((4, 1), (features(found['err'])['status_class'], features(found['err'])['response_object_count']))
        self.assertEqual(54, features(found['chunked'])['request_bytes'])  # chunked body held in memory by nginx
        self.assertEqual([pseud('OWNERID-4242')], found['read']['evidence']['owners']['ids'])
        self.assertEqual(pseud('OWNERID-4242'), found['login']['evidence']['login']['user'])
        self.assertEqual(jprint('LOGINTOKEN-abc'), found['login']['evidence']['login']['token'])
        self.assertEqual({'credential': jprint('SECRETTOKEN-9'), 'user': pseud('OWNERID-4242')},
                         found['profile']['evidence']['self'])
        self.assertEqual(jprint('SECRETTOKEN-9'), self.line('read')['request']['headers']['authorization'])

    def test_no_marker_in_the_gateway_file_or_container_stdout_stderr(self):
        self.assertEqual([], leaks(self.raw_log))
        self.assertEqual([], leaks(self.container_output))


if __name__ == '__main__':
    unittest.main()
