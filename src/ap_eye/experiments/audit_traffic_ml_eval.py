"""Independent split/GT audit of the saved corpus, with optional exact ES joins."""
import argparse
from collections import Counter
import hashlib
import json
from datetime import datetime
from pathlib import Path


def audit(directory, *, check_es=False):
    root = Path(directory)
    public = root / 'public'
    rows = json.loads((public / 'windows.json').read_text())
    owners = json.loads((public / 'policy.json').read_text())['owners']
    raw = {item['request_id']: item for item in
           (json.loads(line) for line in (root / 'private/access.log').read_text().splitlines())}
    groups = {split: [row for row in rows if row['split'] == split]
              for split in ('train', 'validation', 'test')}
    assert [len(groups[split]) for split in groups] == [48, 24, 28]
    for left, right in (('train', 'validation'), ('train', 'test'), ('validation', 'test')):
        for getter in (lambda row: row['actor_alias'], lambda row: row['events'][0]['actor']):
            assert not {getter(row) for row in groups[left]} & {getter(row) for row in groups[right]}
        assert not {e['record_id'] for r in groups[left] for e in r['events']} & {e['record_id'] for r in groups[right] for e in r['events']}
        assert max(row['start'] for row in groups[left]) < min(row['start'] for row in groups[right])
    ids = [request_id for row in rows for request_id in row['request_ids']]
    assert len(ids) == len(set(ids))
    checked = 0
    for row in rows:
        actual_labels = []
        for request_id, event in zip(row['request_ids'], row['events']):
            record = raw[request_id]
            assert datetime.fromisoformat(record['time']) == datetime.fromisoformat(event['timestamp'])
            assert record['status'] == event['status'] == 200
            returned = record['response']['body']['content']['user']['id']
            requested = int(record['path'].rsplit('/', 1)[-1])
            assert returned == requested
            assert hashlib.sha256(('GET /api/users/{id}' + '\0' + str(requested)).encode()).hexdigest() == event['record_id']
            actual_labels.append(returned != owners[row['actor_alias']])
            checked += 1
        assert actual_labels == row['request_gold'] and any(actual_labels) == row['gold']
        if row['split'] != 'test': assert not any(actual_labels)
    result = {'split_sizes': {split: len(group) for split, group in groups.items()},
              'disjoint_actor_aliases_and_fingerprints': True, 'disjoint_profile_objects': True,
              'disjoint_wall_clock_buckets': True, 'unique_request_ids': len(ids),
              'request_response_owner_policy_checks': checked,
              'normal_only_train_and_validation': True}
    if check_es:
        from ap_eye.collector.session import es_search
        hits = es_search()({'query': {'terms': {'http.request.id': ids}}, 'size': len(ids) + 1})
        counts = Counter(hit['_source']['http']['request']['id'] for hit in hits)
        assert counts == Counter(ids)
        result['es_exact_one_to_one'] = len(hits)
    (public / 'audit.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('directory')
    parser.add_argument('--es', action='store_true')
    args = parser.parse_args()
    print(json.dumps(audit(args.directory, check_es=args.es), indent=2))
