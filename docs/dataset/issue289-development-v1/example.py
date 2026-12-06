"""Small consumer example: join label-free input to separate truth by request ID."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def records(name):
    with gzip.open(HERE / name, 'rt', encoding='utf-8') as stream:
        for line in stream:
            yield json.loads(line)


def main():
    truth = {row['request_id']: row for row in records('development-truth.jsonl.gz')}
    for item in records('development-input.jsonl.gz'):
        label = truth[item['request_id']]
        if label['truth_status'] == 'confirmed_exposure':
            print(json.dumps({'request_id': item['request_id'],
                              'session_key': item['session_key'],
                              'route': item['api_id'],
                              'response_fields': [leaf['field'] for leaf in
                                                  item['response_evidence']['leaves'][:6]],
                              'truth_status_from_separate_file': label['truth_status']},
                             ensure_ascii=False, sort_keys=True))
            return
    raise RuntimeError('no development exposure found')


if __name__ == '__main__':
    main()
