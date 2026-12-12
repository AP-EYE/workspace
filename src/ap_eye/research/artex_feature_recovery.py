"""Offline recovery of #338 ARTEX request features; never sends traffic or trains models.

Extraction reads raw observations and an allowlist of public grouping metadata only.
Ground truth and saved Jev answers are opened only by the separate evaluation step.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import importlib.metadata
import importlib.util
import json
import math
from pathlib import Path
import platform
import warnings

from ap_eye.analyzers.ml_request_adapter import REQUEST_FEATURES, request_row, safe_features, unscorable_reason
from ap_eye.collector.gateway import to_event
from ap_eye.inventory.traffic import spec_templates
from ap_eye.screening.features import collector_events, request_object_id, sequential_flags, stamp
from ap_eye.screening.ownership import Ownership, login_identity, self_identity

ROOT = Path(__file__).resolve().parents[3]
DATASET = Path('docs/dataset/issue214-autonomous-campaign-20261126')
REPORT = Path('docs/research/2026-12-13-artex-ml-features')
GROUND_TRUTH = Path('docs/research/2026-12-04-artex-ground-truth/ground-truth-656.jsonl')
JEV = Path('docs/research/2026-12-04-jev-artex/live-first/results.jsonl')
MODELS = Path('src/ap_eye/analyzers/ml_assets/request_bola_multimodel_v1/model')
POLICY = Path('docs/research/2026-12-04-jev-policy-screening')
PUBLIC_METADATA = ('request_id', 'app', 'run_id', 'actor_alias', '@timestamp', 'http_method', 'http_status')


def digest(path: Path, *, normalize_newlines: bool = False) -> str:
    data = path.read_bytes()
    return hashlib.sha256(data.replace(b'\r\n', b'\n') if normalize_newlines else data).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line]


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n',
                    encoding='utf-8', newline='\n')


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(''.join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n'
                            for row in rows), encoding='utf-8', newline='\n')


def unique(rows: list[dict], key='request_id') -> dict:
    result = {row[key]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError('duplicate request IDs')
    return result


def event_from_source(source: dict, request_id: str) -> dict:
    """Map Filebeat fields into the existing gateway adapter; keep bodies only in memory."""
    ap = source['ap_eye']
    return to_event({'request_id': request_id, 'time': source['@timestamp'],
                     'method': source['http']['request']['method'], 'path': source['url']['path'],
                     'query': source['url'].get('query'), 'status': source['http']['response']['status_code'],
                     'duration_ms': ap.get('duration_ms'), 'request': ap.get('request'),
                     'response': ap.get('response')})


def recover(private: list[dict], public: list[dict], configs: dict) -> list[dict]:
    # This explicit copy excludes resource_owner_alias, outcome, intent and all truth columns.
    metadata = unique([{key: row[key] for key in PUBLIC_METADATA} for row in public])
    raw = unique(private, 'campaign_request_id')
    if set(raw) != set(metadata):
        raise ValueError('public/private request ID sets differ')
    groups = defaultdict(list)
    for request_id, record in raw.items():
        meta = metadata[request_id]
        if (record['campaign_app'], record['campaign_run_id']) != (meta['app'], meta['run_id']):
            raise ValueError('public/private grouping mismatch')
        event = event_from_source(record['filebeat_source'], request_id)
        if (event['method'], event['status']) != (meta['http_method'], meta['http_status']):
            raise ValueError('public/private HTTP metadata mismatch')
        groups[(meta['app'], meta['run_id'])].append((meta, event))
    rows = []
    for (app, run_id), members in sorted(groups.items()):
        # Gateway response-completion order, including non-GET login/self observations.
        members.sort(key=lambda pair: (stamp(pair[1]['time']), pair[0]['request_id']))
        config = configs[app]
        ownership = Ownership(config)
        operations = [{'method': route.split(' ', 1)[0], 'path': route.split(' ', 1)[1]}
                      for kind in ('owners', 'logins', 'selves') for route in config.get(kind, {})]
        events = [event for _, event in members]
        safe = collector_events(events, pseudonym_key=b'issue338-offline-public-domain',
                                ownership=ownership, templates=spec_templates(operations), path_query_routes=[])
        # Sequence groups use the observed public actor alias, isolated by app/run. Anonymous
        # credentials never become an authenticated actor just because the harness assigned an alias.
        sequence = [{'timestamp': e['time'], 'actor': m['actor_alias'] if e['actor'] else None,
                     'api_id': s['api_id']} for (m, e), s in zip(members, safe)]
        ids = []
        for event, row in zip(events, safe):
            rule = ownership.owner_rule(event['method'], event['path'])
            ids.append(request_object_id(event, row['api_id'].split(' ', 1)[1], rule.query if rule else None))
        sequential_flags(sequence, ids)
        for (meta, event), observed, seq, object_id in zip(members, safe, sequence, ids):
            if event['method'] != 'GET':
                continue
            values = safe_features(event, record_sequential=seq['record_sequential'],
                                   owner_is_other=observed['owner_is_other'])
            missing = {name: 'not_captured_or_invalid' for name, value in values.items() if value == -1}
            if values['response_object_count'] == -1:
                missing['response_object_count'] = 'response_not_fully_captured_json'
            if values['owner_is_other'] == -1:
                missing['owner_is_other'] = (observed['owner_status'] if observed['owner_status'] != 'ok'
                                             else 'requester_not_linked_yet')
            if values['record_sequential'] == -1:
                missing['record_sequential'] = ('anonymous' if not event['actor'] else
                                                'no_object_id' if object_id is None else
                                                'non_numeric_object_id' if not object_id.isdecimal() else
                                                'no_prior_numeric_object_in_300s')
            rule = ownership.owner_rule(event['method'], event['path'])
            rows.append({'request_id': meta['request_id'], 'app': app, 'run_id': run_id,
                         'actor_alias': meta['actor_alias'], 'timestamp': event['time'],
                         'api_id': observed['api_id'], 'features': values, 'missing': missing,
                         'owner_only_policy': bool(rule and rule.owner_only),
                         'unscorable_reason': unscorable_reason(values)})
    return sorted(rows, key=lambda row: row['request_id'])


def coverage(rows: list[dict]) -> dict:
    return {'requests': len(rows), 'scorable': sum(row['unscorable_reason'] is None for row in rows),
            'missing': {name: sum(row['features'][name] == -1 for row in rows) for name in REQUEST_FEATURES},
            'owner_values': dict(sorted(Counter(str(row['features']['owner_is_other']) for row in rows).items())),
            'owner_missing_reasons': dict(sorted(Counter(row['missing']['owner_is_other'] for row in rows
                                                         if 'owner_is_other' in row['missing']).items())),
            'sequence_values': dict(sorted(Counter(str(row['features']['record_sequential']) for row in rows).items())),
            'sequence_missing_reasons': dict(sorted(Counter(row['missing']['record_sequential'] for row in rows
                                                            if 'record_sequential' in row['missing']).items()))}


def identity_audit(private: list[dict], configs: dict) -> dict:
    groups = defaultdict(list)
    for record in private:
        groups[(record['campaign_app'], record['campaign_run_id'])].append(
            event_from_source(record['filebeat_source'], record['campaign_request_id']))
    result = {app: {'login_identity_observations': 0, 'login_linked_to_later_credential': 0,
                    'self_identity_observations': 0} for app in sorted(configs)}
    for (app, _), events in groups.items():
        rules = Ownership(configs[app])
        for event in events:
            login = login_identity(event, rules.login_rule(event['method'], event['path']))
            if login:
                result[app]['login_identity_observations'] += 1
                result[app]['login_linked_to_later_credential'] += any(
                    later['actor'] == login[0] and stamp(later['time']) >= stamp(event['time']) for later in events)
            result[app]['self_identity_observations'] += self_identity(
                event, rules.self_rule(event['method'], event['path'])) is not None
    return result


def extract(raw_path: Path, output: Path, root: Path = ROOT) -> list[dict]:
    manifest = json.loads((root / DATASET / 'private-raw-manifest.json').read_text(encoding='utf-8'))
    if digest(raw_path) != manifest['bulk_sha256']:
        raise ValueError('private bulk SHA256 mismatch')
    lines = raw_path.read_bytes().splitlines()
    if len(lines) != manifest['bulk_lines'] or len(lines) % 2:
        raise ValueError('private bulk line count mismatch')
    private = [json.loads(line) for line in lines[1::2]]
    if len(private) != manifest['documents']:
        raise ValueError('private document count mismatch')
    public_path = root / DATASET / 'request-records.jsonl'
    if digest(public_path) != manifest['source_export_sha256']:
        raise ValueError('public metadata SHA256 mismatch')
    config_path = root / REPORT / 'ownership.json'
    configs = json.loads(config_path.read_text(encoding='utf-8'))
    rows = recover(private, read_jsonl(public_path), configs)
    if len(rows) != 656:
        raise ValueError('expected the original 656 GET requests')
    output.mkdir(parents=True, exist_ok=True)
    write_jsonl(output / 'features.jsonl', rows)
    report = {'schema': 'artex-feature-recovery/1', 'raw_documents': len(private), 'get_requests': len(rows),
              'raw_sha256': digest(raw_path), 'public_sha256': digest(public_path),
              'ownership_sha256': digest(config_path), 'features_sha256': digest(output / 'features.jsonl'),
              'identity_observations': identity_audit(private, configs),
              'public_metadata_allowlist': list(PUBLIC_METADATA), 'overall': coverage(rows),
              'by_app': {app: coverage([r for r in rows if r['app'] == app]) for app in sorted({r['app'] for r in rows})},
              'timing': 'response completion; ownership uses only earlier/same-completion login or self evidence; isolated per app/run',
              'sequence': 'shared 300s causal numeric-object rule, grouped by app/run/actor_alias/API',
              'source_hash_encoding': 'UTF-8 bytes with CRLF normalized to LF',
              'source_hashes': {path: digest(root / path, normalize_newlines=True) for path in (
                  'src/ap_eye/research/artex_feature_recovery.py', 'src/ap_eye/collector/gateway.py',
                  'src/ap_eye/screening/features.py', 'src/ap_eye/screening/ownership.py',
                  'src/ap_eye/analyzers/ml_request_adapter.py')}}
    write_json(output / 'extraction.json', report)
    return rows


def measure(rows: list[dict], truth: dict, decisions: dict) -> dict:
    counts = Counter()
    for row in rows:
        label = truth[row['request_id']]['label']
        decision = decisions[row['request_id']]
        if label not in ('bola', 'normal', 'pending') or decision not in ('alert', 'clear', 'held'):
            raise ValueError('unsupported evaluation label or decision')
        counts[(label, decision)] += 1
    matrix = {label: {decision: counts[(label, decision)] for decision in ('alert', 'clear', 'held')}
              for label in ('bola', 'normal', 'pending')}
    positive, negative = sum(matrix['bola'].values()), sum(matrix['normal'].values())
    return {'requests': len(rows), 'bola': positive, 'normal': negative, 'pending': sum(matrix['pending'].values()),
            'matrix': matrix,
            'alert_recall': matrix['bola']['alert'] / positive if positive else None,
            'alert_fpr': matrix['normal']['alert'] / negative if negative else None,
            'retained_recall': (positive - matrix['bola']['clear']) / positive if positive else None,
            'normal_review_rate': (negative - matrix['normal']['clear']) / negative if negative else None,
            'review_requests': sum(decisions[row['request_id']] != 'clear' for row in rows)}


def saved_policy_decisions(root: Path, ids: set) -> tuple[dict, dict]:
    """Replay #304's saved 127-request selection and ID rule, keeping its post-hoc identity caveat."""
    script = root / POLICY / 'id_mismatch_rule.py'
    spec = importlib.util.spec_from_file_location('artex_saved_id_rule', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    paths = [POLICY / 'jev-policy' / f'{name}.jsonl' for name in ('requests', 'requests-extra')]
    selected = unique([row for path in paths for row in read_jsonl(root / path)])
    if len(selected) != 127 or not set(selected) <= ids:
        raise ValueError('saved policy selection differs from the original population')
    mismatch = {}
    for rid, row in selected.items():
        state = row['payload']['state']
        own, requester = module.owner_ref(state), state['ownership']['requester_identity']
        mismatch[rid] = bool(requester.startswith('ref_') and isinstance(own, str)
                             and own.startswith('ref_') and own != requester)
    decisions = {}
    for suffix in ('', '-r2', '-r3'):
        pair = [POLICY / 'jev-policy' / f'results{part}{suffix}.jsonl' for part in ('', '-extra')]
        paths.extend(pair)
        answers = unique([row for path in pair for row in read_jsonl(root / path)])
        if set(answers) != set(selected):
            raise ValueError('saved policy result IDs differ from selection')
        plain = {rid: 'clear' for rid in ids}  # original prefilter excluded the other 529
        combined = dict(plain)
        for rid, row in answers.items():
            plain[rid] = {'suspect': 'alert', 'normal': 'clear', 'insufficient': 'held'}[row['choice']]
            combined[rid] = 'alert' if mismatch[rid] else plain[rid]
        decisions[f'jev_saved_policy{suffix or "-r1"}'] = plain
        decisions[f'jev_saved_policy_id_rule{suffix or "-r1"}'] = combined
    paths.append(POLICY / 'id_mismatch_rule.py')
    return decisions, {path.as_posix(): digest(root / path) for path in paths}


def evaluate(rows: list[dict], output: Path, root: Path = ROOT) -> dict:
    """Frozen-bundle scoring, followed by label joins. Never alters a model or its threshold."""
    from ap_eye.analyzers.ml_bundle import load_bundle
    from ap_eye.analyzers.ml_request_scoring import incompatible_reason
    from sklearn.exceptions import InconsistentVersionWarning

    truth = unique(read_jsonl(root / GROUND_TRUTH))
    jev = unique(read_jsonl(root / JEV))
    ids = set(unique(rows))
    if ids != set(truth) or ids != set(jev):
        raise ValueError('features/truth/Jev request ID sets differ')
    if any(row['app'] != truth[row['request_id']]['app'] or row['app'] != jev[row['request_id']]['app'] for row in rows):
        raise ValueError('features/truth/Jev app mismatch')
    decisions = {
        'owner_signal': {r['request_id']: 'alert' if r['features']['owner_is_other'] == 1 else
                         'clear' if r['features']['owner_is_other'] == 0 else 'held' for r in rows},
        'owner_only_rule': {r['request_id']: 'alert' if r['features']['owner_is_other'] == 1 and r['owner_only_policy'] else
                            'clear' if r['features']['owner_is_other'] in (0, 1) else 'held' for r in rows},
        'jev_original': {rid: {'suspect': 'alert', 'normal': 'clear', 'insufficient': 'held'}[r['choice']]
                         for rid, r in jev.items()}}
    policy_decisions, policy_hashes = saved_policy_decisions(root, ids)
    decisions.update(policy_decisions)
    scores, bundles = [], {}
    for name in ('cblof', 'ocsvm'):
        path = root / MODELS / f'{name}.skops'
        with warnings.catch_warnings():
            warnings.simplefilter('error', InconsistentVersionWarning)
            bundle = load_bundle(path, detector_name=name)
        trained_versions = {package: getattr(bundle, attribute) for package, attribute in (
            ('scikit-learn', 'sklearn_version'), ('numpy', 'numpy_version'),
            ('pyod', 'pyod_version'), ('joblib', 'joblib_version'))}
        if any(importlib.metadata.version(package) != version for package, version in trained_versions.items()):
            raise ValueError('evaluation dependencies must match the committed bundle provenance')
        if incompatible_reason(bundle):
            raise ValueError('incompatible request bundle')
        threshold = float(bundle.model.threshold_)
        transfer, operational = {}, {}
        vectors = [request_row(row['features']) for row in rows]
        indices = [i for i, vector in enumerate(vectors) if vector is not None]
        # Per-request evaluation matches serving. Batch equivalence is checked separately.
        one = [float(bundle.model.decision_function([vectors[i]])[0]) for i in indices]
        batch = [float(x) for x in bundle.model.decision_function([vectors[i] for i in indices])] if indices else []
        if not all(math.isfinite(value) for value in one + batch):
            raise ValueError('non-finite model score')
        score_by_index = dict(zip(indices, one))
        for i, row in enumerate(rows):
            rid = row['request_id']
            score = score_by_index.get(i)
            choice = 'held' if score is None else 'alert' if score > threshold else 'clear'
            in_scope = row['app'] == 'vulnshop' and row['api_id'] == bundle.api_id
            transfer[rid], operational[rid] = choice, choice if in_scope else 'held'
            scores.append({'request_id': rid, 'model': name, 'score': score, 'threshold': threshold,
                           'offline_transfer': choice, 'within_training_app_api': in_scope,
                           'scoped_decision': operational[rid]})
        decisions[f'{name}_offline_transfer'] = transfer
        decisions[f'{name}_scoped'] = operational
        bundles[name] = {'sha256': digest(path), 'api_id': bundle.api_id, 'training_app': 'vulnshop',
                         'threshold': threshold, 'threshold_source': bundle.threshold_source,
                         'threshold_validated': bundle.threshold_validated,
                         'trained_versions': trained_versions,
                         'feature_schema': bundle.feature_schema, 'features': list(bundle.features),
                         'batch_matches_per_request': all(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) for a, b in zip(one, batch)),
                         'in_scope_requests': sum(r['app'] == 'vulnshop' and r['api_id'] == bundle.api_id for r in rows)}
    result = {'schema': 'artex-frozen-model-evaluation/1', 'ground_truth_sha256': digest(root / GROUND_TRUTH),
              'jev_results_sha256': digest(root / JEV), 'features_sha256': digest(output / 'features.jsonl'),
              'bundles': bundles, 'saved_policy_hashes': policy_hashes, 'python': platform.python_version(),
              'versions': {name: importlib.metadata.version(name) for name in ('numpy', 'pyod', 'scikit-learn', 'skops', 'joblib', 'scipy')},
              'comparisons': {name: {'overall': measure(rows, truth, choices),
                                     'by_app': {app: measure([r for r in rows if r['app'] == app], truth, choices)
                                                for app in sorted({r['app'] for r in rows})},
                                     'by_owner_presence': {key: measure([r for r in rows if (r['features']['owner_is_other'] != -1) == known], truth, choices)
                                                           for key, known in (('known', True), ('unknown', False))}}
                              for name, choices in decisions.items()},
              'limitations': ['Existing synthetic development corpus; not a sealed final evaluation.',
                              'Offline transfer scores deliberately exceed the training app/API scope; not production activation.',
                              'Unknown ownership may be scored using a missing indicator; a clear score is not authorization proof.',
                              'Owner signal alone ignores sharing/public policy; owner_only_rule applies configured owner-only policy.',
                              'Query-owner rules follow the common layer and can signal a different target even with no object returned.',
                              'Jev insufficient and unavailable ML are held, not alerts or normal; pending gold labels are outside recall/FPR.',
                              'Saved Jev policy pipelines use the original 127 selection plus 529 prefilter clears, and may use later self observations; not the same causal information as recovered ML.',
                              'Ownership rules and labels describe related semantics; no independent superiority claim.',
                              'No training, threshold tuning, hosted model/API calls, or traffic collection.']}
    write_jsonl(output / 'scores.jsonl', scores)
    write_json(output / 'evaluation.json', result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--raw', type=Path)
    source.add_argument('--features', type=Path, help='Re-score a safe exported features.jsonl without private raw access')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--extract-only', action='store_true')
    args = parser.parse_args()
    if args.out.exists() and any(args.out.iterdir()):
        parser.error('--out must be a new or empty directory')
    if args.raw:
        rows = extract(args.raw, args.out)
    else:
        rows = read_jsonl(args.features)
        if len(rows) != 656 or len(unique(rows)) != 656:
            parser.error('expected 656 unique exported request rows')
        if any(row['unscorable_reason'] != unscorable_reason(row['features']) for row in rows):
            parser.error('exported feature validity metadata mismatch')
        args.out.mkdir(parents=True, exist_ok=True)
        write_jsonl(args.out / 'features.jsonl', rows)
    print(json.dumps(coverage(rows), ensure_ascii=False))
    if not args.extract_only:
        result = evaluate(rows, args.out)
        print(json.dumps({name: comparison['overall'] for name, comparison in result['comparisons'].items()},
                         ensure_ascii=False))


if __name__ == '__main__':
    main()
