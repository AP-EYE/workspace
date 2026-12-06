"""Audit frozen input/result alignment without printing private credentials."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--private-raw', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    prepared = rows(root / 'prepared/requests.jsonl')
    labels = rows(root / 'prepared/labels.jsonl')
    jev = rows(root / 'live-first/results.jsonl')
    semif = rows(root / 'semif-final/results.jsonl')
    sensitive = re.compile(r'password|passwd|pwd|secret|token|authorization|cookie|api.?key|credential|private.?key|otp', re.I)
    credentials = set()

    def collect(value, key=''):
        if isinstance(value, str):
            if sensitive.search(key) and len(value) >= 8:
                credentials.add(value)
            try:
                nested = json.loads(value)
            except (ValueError, TypeError):
                return
            if isinstance(nested, (dict, list)):
                collect(nested)
        elif isinstance(value, dict):
            for k, v in value.items():
                collect(v, k)
        elif isinstance(value, list):
            for v in value:
                collect(v, key)

    raw_lines = args.private_raw.read_bytes().splitlines()
    for line in raw_lines[1::2]:
        collect(json.loads(line)['filebeat_source']['ap_eye'])
    wire = '\n'.join(json.dumps(row['payload'], ensure_ascii=False) for row in prepared)
    label_keys = ('outcome', 'behavior_intent', 'behavior_intent_basis', 'resource_owner_alias', 'actor_alias', 'planner_intent_direction')
    record_ids = {row['request_id'] for row in prepared}
    expected_hash = {row['request_id']: row['payload_sha256'] for row in prepared}
    report = {
        'input_count': len(prepared), 'label_count': len(labels), 'jev_count': len(jev), 'semif_count': len(semif),
        'unique_input_ids': len(record_ids),
        'all_sets_match': record_ids == {row['request_id'] for row in labels} == {row['request_id'] for row in jev} == {row['request_id'] for row in semif},
        'jev_payload_hashes_match': all(row['payload_sha256'] == expected_hash[row['request_id']] for row in jev),
        'semif_payload_hashes_match': all(row.get('payload_sha256') == expected_hash[row['request_id']] for row in semif),
        'label_keys_in_payload': [key for key in label_keys if json.dumps(key) in wire],
        'private_credential_values_checked': len(credentials),
        'private_credential_matches_in_payload': sum(value in wire for value in credentials),
        'get_only': all(row['payload']['state']['current_request']['method'] == 'GET' for row in prepared),
        'future_timestamp_violations': sum(
            any(past.get('timestamp', '') > row['payload']['state']['current_request'].get('timestamp', '')
                for past in row['payload']['state']['previous_requests_same_run']) for row in prepared),
        'private_sha256': sha(args.private_raw),
        'requests_sha256': sha(root / 'prepared/requests.jsonl'),
        'jev_results_sha256': sha(root / 'live-first/results.jsonl'),
        'semif_results_sha256': sha(root / 'semif-final/results.jsonl'),
        'jev_source_snapshot_matches': sha(root / 'provenance/live-runner.py') == json.loads((root / 'live-first/manifest.json').read_text())['runner_sha256'],
        'semif_source_snapshot_matches': sha(root / 'provenance/comparison-runner.py') == json.loads((root / 'semif-first/manifest.json').read_text())['runner_sha256'],
        'semif_retry_source_snapshot_matches': sha(root / 'provenance/retry-runner.py') == json.loads((root / 'semif-retry/manifest.json').read_text())['runner_sha256'],
    }
    # Files on disk vs the hashes frozen in the manifests (catches line-ending or content changes).
    prep = json.loads((root / 'prepared/manifest.json').read_text())
    report['file_hashes_match_manifests'] = {
        'prepared/requests.jsonl': report['requests_sha256'] == prep['requests_sha256'],
        'prepared/labels.jsonl': sha(root / 'prepared/labels.jsonl') == prep['labels_sha256'],
        'live-first/results.jsonl': report['jev_results_sha256'] == json.loads((root / 'live-first/manifest.json').read_text())['results_sha256'],
        'semif-final/results.jsonl': report['semif_results_sha256'] == json.loads((root / 'semif-final/manifest.json').read_text())['results_sha256'],
    }
    (root / 'verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    assert report['all_sets_match'] and len(record_ids) == 656
    assert report['jev_payload_hashes_match'] and report['semif_payload_hashes_match']
    assert not report['label_keys_in_payload'] and report['private_credential_matches_in_payload'] == 0
    assert report['jev_source_snapshot_matches'] and report['semif_source_snapshot_matches']
    assert report['semif_retry_source_snapshot_matches']
    assert report['future_timestamp_violations'] == 0
    assert all(report['file_hashes_match_manifests'].values()), report['file_hashes_match_manifests']


if __name__ == '__main__':
    main()
