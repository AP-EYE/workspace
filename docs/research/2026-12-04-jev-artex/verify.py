"""Audit frozen input/result alignment without printing private credentials."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))
from ap_eye.inventory.traffic import spec_templates  # noqa: E402


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_sha(path):  # runner snapshots: LF bytes, so a CRLF checkout on Windows gives the recorded hash
    return hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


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
    # #316 review: the projection kept word-like path segments, so object IDs in the path were sent as is.
    # A segment at an OpenAPI {parameter} position that is not a ref_ is an unpseudonymized path value.
    spec = json.loads((root.parents[2] / 'src/examples/artex.openapi.json').read_text(encoding='utf-8'))
    templates = spec_templates([{'path': p, 'method': m} for p, ops in spec['paths'].items() for m in ops])

    def matched(observation):
        return next((template for pattern, template, method in templates
                     if method == observation['method'] and pattern.fullmatch(observation['path'])), None)

    def path_values(observation):
        template = matched(observation) or ''
        return [v for t, v in zip(template.split('/'), observation['path'].split('/')) if t.startswith('{') and not v.startswith('{ref_')]
    by_template = {}
    for row in prepared:
        current = row['payload']['state']['current_request']
        if path_values(current):
            by_template[matched(current)] = by_template.get(matched(current), 0) + 1
    leaked = [row for row in prepared if any(path_values(o) for o in [row['payload']['state']['current_request'],
                                                                     *row['payload']['state']['previous_requests_same_run']])]
    report = {
        'input_count': len(prepared), 'label_count': len(labels), 'jev_count': len(jev), 'semif_count': len(semif),
        'unique_input_ids': len(record_ids),
        'all_sets_match': record_ids == {row['request_id'] for row in labels} == {row['request_id'] for row in jev} == {row['request_id'] for row in semif},
        'jev_payload_hashes_match': all(row['payload_sha256'] == expected_hash[row['request_id']] for row in jev),
        'semif_payload_hashes_match': all(row.get('payload_sha256') == expected_hash[row['request_id']] for row in semif),
        'label_keys_in_payload': [key for key in label_keys if json.dumps(key) in wire],
        'private_credential_values_checked': len(credentials),
        'private_credential_matches_in_payload': sum(value in wire for value in credentials),
        'raw_path_parameter_current_requests': sum(bool(path_values(row['payload']['state']['current_request'])) for row in prepared),
        'raw_path_parameter_payloads_incl_history': len(leaked),
        'raw_path_parameter_current_by_template': dict(sorted(by_template.items())),
        'get_only': all(row['payload']['state']['current_request']['method'] == 'GET' for row in prepared),
        'future_timestamp_violations': sum(
            any(past.get('timestamp', '') > row['payload']['state']['current_request'].get('timestamp', '')
                for past in row['payload']['state']['previous_requests_same_run']) for row in prepared),
        'private_sha256': sha(args.private_raw),
        'requests_sha256': sha(root / 'prepared/requests.jsonl'),
        'jev_results_sha256': sha(root / 'live-first/results.jsonl'),
        'semif_results_sha256': sha(root / 'semif-final/results.jsonl'),
        'jev_source_snapshot_matches': source_sha(root / 'provenance/live-runner.py') == json.loads((root / 'live-first/manifest.json').read_text())['runner_sha256'],
        'semif_source_snapshot_matches': source_sha(root / 'provenance/comparison-runner.py') == json.loads((root / 'semif-first/manifest.json').read_text())['runner_sha256'],
        'semif_retry_source_snapshot_matches': source_sha(root / 'provenance/retry-runner.py') == json.loads((root / 'semif-retry/manifest.json').read_text())['runner_sha256'],
    }
    (root / 'verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    assert report['all_sets_match'] and len(record_ids) == 656
    assert report['jev_payload_hashes_match'] and report['semif_payload_hashes_match']
    assert not report['label_keys_in_payload'] and report['private_credential_matches_in_payload'] == 0
    assert report['jev_source_snapshot_matches'] and report['semif_source_snapshot_matches']
    assert report['semif_retry_source_snapshot_matches']
    assert report['future_timestamp_violations'] == 0


if __name__ == '__main__':
    main()
