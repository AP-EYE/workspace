"""Audit frozen input/result alignment without printing private credentials."""
import argparse
from collections import defaultdict, deque
import hashlib
import json
from pathlib import Path
import re

from ap_eye.research.jev_artex import artex_templates
from ap_eye.screening.jev import PATH_REFERENCE, path_segments


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def observation_sources(private):
    recent = defaultdict(lambda: deque(maxlen=3))
    sources = {}
    for record in sorted(private, key=lambda r: (r['campaign_run_id'], r['@timestamp'], r['campaign_request_id'])):
        source = record['filebeat_source']
        history = recent[record['campaign_run_id']]
        sources[record['campaign_request_id']] = (source, list(history))
        history.append(source)
    return sources


def paired_observations(row, sources):
    current, history = sources[row['request_id']]
    state = row['payload']['state']
    previous = state['previous_requests_same_run']
    if len(previous) > len(history):
        raise ValueError('Public history is longer than its source history')
    return zip([state['current_request'], *previous],
               [current, *history[len(history) - len(previous):]], strict=True)


def unsafe_path_observations(prepared, sources, templates):
    def valid_segment(original, static, published):
        if static or not original:
            return published == original
        return PATH_REFERENCE.fullmatch(published) is not None

    unsafe = 0
    for row in prepared:
        for observation, source in paired_observations(row, sources):
            method = source['http']['request']['method']
            if observation['method'] != method or observation['timestamp'] != source['@timestamp']:
                raise ValueError('Public observation does not match its source')
            parts = path_segments(source.get('url', {}).get('path', ''), method, templates)
            published = observation['path'].split('/')
            if len(parts) != len(published) or any(
                not valid_segment(original, static, actual)
                for (original, static), actual in zip(parts, published)
            ):
                unsafe += 1
    return unsafe


def payload_hash(row):
    return hashlib.sha256(json.dumps(row['payload'], ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def original_hashes(inputs):
    return {r['request_id']: r.get('original_payload_sha256', r['payload_sha256']) for r in inputs}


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
    private = [json.loads(line) for line in raw_lines[1::2]]
    for record in private:
        collect(record['filebeat_source']['ap_eye'])
    wire = '\n'.join(json.dumps(row['payload'], ensure_ascii=False) for row in prepared)
    label_keys = ('outcome', 'behavior_intent', 'behavior_intent_basis', 'resource_owner_alias', 'actor_alias', 'planner_intent_direction')
    record_ids = {row['request_id'] for row in prepared}
    expected_hash = original_hashes(prepared)
    templates = artex_templates()
    sources = observation_sources(private)
    policy = root.with_name('2026-12-04-jev-policy-screening') / 'jev-policy'
    published = {'prepared/requests.jsonl': prepared}
    for name in ('requests.jsonl', 'requests-extra.jsonl', 'semif-input/requests.jsonl', 'semif-input-extra/requests.jsonl'):
        published['jev-policy/' + name] = rows(policy / name)
    policy_runs = {
        'requests.jsonl': ('results.jsonl', 'results-r2.jsonl', 'results-r3.jsonl', 'results-r4.jsonl'),
        'requests-extra.jsonl': ('results-extra.jsonl', 'results-extra-r2.jsonl', 'results-extra-r3.jsonl'),
        'semif-input/requests.jsonl': ('semif-run/results.jsonl',),
        'semif-input-extra/requests.jsonl': ('semif-run-extra/results.jsonl',),
    }
    report = {
        'input_count': len(prepared), 'label_count': len(labels), 'jev_count': len(jev), 'semif_count': len(semif),
        'unique_input_ids': len(record_ids),
        'all_sets_match': record_ids == {row['request_id'] for row in labels} == {row['request_id'] for row in jev} == {row['request_id'] for row in semif},
        'jev_payload_hashes_match': all(row['payload_sha256'] == expected_hash[row['request_id']] for row in jev),
        'semif_payload_hashes_match': all(row.get('payload_sha256') == expected_hash[row['request_id']] for row in semif),
        'policy_original_payload_hashes_match': all(
            original_hashes(published['jev-policy/' + name]) ==
            {r['request_id']: r['payload_sha256'] for r in rows(policy / run)}
            for name, runs in policy_runs.items() for run in runs),
        'public_payload_hashes_match': all(row['payload_sha256'] == payload_hash(row)
                                           for requests in published.values() for row in requests),
        'unsafe_path_observations': {name: unsafe_path_observations(requests, sources, templates)
                                     for name, requests in published.items()},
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
    for name in ('semif-input', 'semif-input-extra'):
        manifest = json.loads((policy / name / 'manifest.json').read_text(encoding='utf-8'))
        report['file_hashes_match_manifests']['jev-policy/' + name + '/requests.jsonl'] = (
            sha(policy / name / 'requests.jsonl') == manifest['requests_sha256'])
    report['original_requests_manifest_matches'] = all(
        prep['original_requests_sha256'] == json.loads((root / run / 'manifest.json').read_text())['prepared_requests_sha256']
        for run in ('live-first', 'semif-first', 'semif-retry'))
    print(json.dumps(report, indent=2))
    assert report['all_sets_match'] and len(record_ids) == 656
    assert report['jev_payload_hashes_match'] and report['semif_payload_hashes_match']
    assert report['policy_original_payload_hashes_match'] and report['public_payload_hashes_match']
    assert report['original_requests_manifest_matches']
    assert report['private_sha256'] == prep['private_sha256']
    assert not any(report['unsafe_path_observations'].values()), report['unsafe_path_observations']
    assert not report['label_keys_in_payload'] and report['private_credential_matches_in_payload'] == 0
    assert report['jev_source_snapshot_matches'] and report['semif_source_snapshot_matches']
    assert report['semif_retry_source_snapshot_matches']
    assert report['future_timestamp_violations'] == 0
    assert all(report['file_hashes_match_manifests'].values()), report['file_hashes_match_manifests']
    (root / 'verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
