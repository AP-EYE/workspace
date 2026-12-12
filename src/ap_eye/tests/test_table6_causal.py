"""Causal Table 6 cohort freezing without a scoring file or live target."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from ap_eye.collector.session import group_session
from ap_eye.experiments.table6_causal import RawSearch, build, canonical, digest, file_digest
from ap_eye.tests.test_collector_session import JOHN, doc


def raw_row(identifier: str, source: dict, *, case_id: str | None = None) -> dict:
    row = {'origin_filebeat_doc_id': identifier, 'filebeat_source': source}
    if case_id is not None:
        row['campaign_request_id'] = case_id
    return row


class RawSearchTests(unittest.TestCase):
    def test_group_session_never_uses_a_future_self_response(self):
        anchor = doc(10, '/api/users/2', 'anchor', auth=JOHN, body={'user': {'id': 2}})
        future = doc(11, '/api/cart', 'future-self', auth=JOHN, body={'user_id': 1, 'items': []})
        search = RawSearch([raw_row('anchor-doc', anchor), raw_row('future-doc', future)])
        events = group_session(search, 'anchor', through_anchor=True)
        self.assertEqual([event['request_id'] for event in events], ['anchor'])

    def test_query_evaluator_sorts_limits_and_rejects_duplicate_ids(self):
        older = doc(10, '/a', 'older', auth=JOHN)
        newer = doc(11, '/a', 'newer', auth=JOHN)
        search = RawSearch([raw_row('one', older), raw_row('two', newer)])
        hits = search({'query': {'bool': {'filter': [
            {'term': {'ap_eye.request.headers.authorization': JOHN}},
            {'terms': {'http.request.method': ['GET']}},
            {'exists': {'field': 'http.request.id'}},
            {'range': {'@timestamp': {'gte': older['@timestamp'], 'lte': newer['@timestamp']}}},
        ]}}, 'sort': [{'@timestamp': 'desc'}], 'size': 1})
        self.assertEqual([hit['_source']['http']['request']['id'] for hit in hits], ['newer'])
        with self.assertRaises(ValueError):
            RawSearch([raw_row('same', older), raw_row('same', newer)])


class BuilderTests(unittest.TestCase):
    def test_builder_preserves_order_and_freezes_four_categories(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cart = doc(10, '/api/cart', 'self', auth=JOHN, body={'user_id': 1, 'items': []})
            anchor = doc(11, '/api/users/2', 'anchor', auth=JOHN, body={'user': {'id': 2}})
            rows = [raw_row('self-doc', cart), raw_row('anchor-doc', anchor, case_id='case-1')]
            raw_path = root / 'raw.ndjson'
            with raw_path.open('w', encoding='utf-8', newline='\n') as stream:
                for row in rows:
                    stream.write(json.dumps({'index': {'_index': 'filebeat-test'}}, sort_keys=True) + '\n')
                    stream.write(json.dumps(row, sort_keys=True) + '\n')

            source_manifest_path = root / 'source-manifest.json'
            source_manifest = {'batch': 'fixture', 'parsed': len(rows), 'raw_sha256': file_digest(raw_path)}
            source_manifest_path.write_text(json.dumps(source_manifest, sort_keys=True), encoding='utf-8')
            source_manifest_sha = digest(source_manifest_path.read_bytes())
            source_lock_path = root / 'source-lock.json'
            source_lock_path.write_text(json.dumps({
                'cohort_id': 'source-fixture',
                'records': [{'case_id': 'case-1', 'source_manifest': {
                    'raw_sha256': source_manifest['raw_sha256'],
                    'manifest_sha256': source_manifest_sha,
                }}],
            }, sort_keys=True), encoding='utf-8')
            ownership_path = root / 'ownership.json'
            ownership_path.write_text(json.dumps({
                'owners': {'GET /api/users/{id}': {'owner': '/user/id', 'owner_only': True}},
                'selves': {'GET /api/cart': {'user': '/user_id', 'query_absent': True}},
            }, sort_keys=True), encoding='utf-8')
            output = root / 'out'

            manifest = build(raw_path=raw_path, source_manifest_path=source_manifest_path,
                             source_lock_path=source_lock_path, ownership_path=ownership_path,
                             output_dir=output)
            input_row = json.loads((output / 'inputs.jsonl').read_text(encoding='utf-8'))
            lock = json.loads((output / 'inputs.lock.json').read_text(encoding='utf-8'))
            self.assertEqual((manifest['cases'], lock['records'][0]['case_id']), (1, 'case-1'))
            self.assertEqual(input_row['local_authorization_evidence'], {
                'identity_state': 'confirmed',
                'object_relation': 'other',
                'authorization_expected': 'denied',
                'access_result': 'returned',
            })
            self.assertEqual(input_row['shared_input_sha256'], digest(canonical(input_row['common_input'])))
            self.assertEqual(input_row['ownership_revision'], manifest['ownership']['revision'])
            with self.assertRaises(FileExistsError):
                build(raw_path=raw_path, source_manifest_path=source_manifest_path,
                      source_lock_path=source_lock_path, ownership_path=ownership_path,
                      output_dir=output)


if __name__ == '__main__':
    unittest.main()
