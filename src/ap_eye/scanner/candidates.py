"""Passive candidate discovery. Observations never establish access policy."""
from __future__ import annotations

import copy
import re
from urllib.parse import urlsplit

from ap_eye.targets import parse_config


def suspicious(path: str) -> bool:
    words = re.sub(r'([a-z])([A-Z])', r'\1/\2', path).lower()
    return bool(set(re.findall(r'[a-z]+', words)) & {
        'delete', 'remove', 'logout', 'reset', 'execute', 'purchase', 'pay',
        'send', 'cancel', 'update', 'create', 'trigger', 'start', 'stop', 'revoke'})


def matches(path: str, patterns: list[str]) -> bool:
    return any(path == p or (p.endswith('/*') and path.startswith(p[:-1])) for p in patterns)


def validate_scope(scope: dict) -> dict:
    data = copy.deepcopy(scope)
    allowed = data.pop('allow_paths')
    excluded = data.pop('exclude_paths', [])
    for paths in (allowed, excluded):
        if not isinstance(paths, list) or len(paths) > 100:
            raise ValueError('Invalid path scope')
        for p in paths:
            if (not isinstance(p, str) or not re.fullmatch(r'/[A-Za-z0-9_/{ }.*~-]*', p)
                    or ' ' in p or '//' in p or any(x in {'.', '..'} for x in p.split('/'))
                    or ('*' in p and (not p.endswith('/*') or p.count('*') != 1))):
                raise ValueError('Use exact paths or a trailing /* prefix')
    if not allowed or 'apis' in data:
        raise ValueError('Explicit allowed paths required')
    names = [a['name'] for a in data['accounts']]
    probe = {'key': 'validation', 'method': 'GET', 'path': '/validation/{id}',
             'response': {'id': '/id', 'owner': '/owner'},
             'objects': [{'id': '1', 'owner_account': names[0], 'reader_accounts': names[1:2]}]}
    config = parse_config({**data, 'apis': [probe]})
    if config.max_requests > 200 or config.max_duration_seconds > 60:
        raise ValueError('Maximum 200 requests / 60 seconds')
    if any(not a.auth_env.startswith('AP_EYE_TARGET_') for a in config.accounts):
        raise ValueError('Target credentials namespace required')
    return data


def discover(scope: dict, inventory: list[dict], events: list[dict]) -> dict:
    validate_scope(scope)
    origin = urlsplit(scope['base_url']).netloc
    candidates, excluded = [], []
    for row in inventory:
        path = row['path']
        if row['method'] != 'GET':
            continue
        if row.get('host') and row['host'] not in {origin, scope['base_url'].rstrip('/')}:
            excluded.append({'api_id': row['api_id'], 'reason': 'host_unconfirmed'})
            continue
        if not matches(path, scope['allow_paths']) or matches(path, scope.get('exclude_paths', [])):
            continue
        if suspicious(path):
            excluded.append({'api_id': row['api_id'], 'reason': 'suspected_side_effect'})
            continue
        ids = list(dict.fromkeys(str(e['record_id']) for e in events
                                if e['api_id'] == row['api_id'] and e.get('record_id') is not None))[:100]
        candidates.append({'api_id': row['api_id'], 'path': path, 'sources': row['sources'],
                           'observed_ids': ids, 'unconfirmed': ['actual_object_id', 'owner',
                               'reader_accounts', 'response_selectors', 'access_policy', 'policy_source',
                               'target_origin_binding']})
        if len(candidates) >= 200:
            break
    return {'candidates': candidates, 'excluded': excluded, 'requests_sent': 0,
            'limitations': ['Passive stored inputs only; origin binding must be confirmed by operator',
                            'Observed IDs may be pseudonyms; never infer permission from HTTP status']}


def build_plan(scope: dict, selections: list[dict], available: dict, username: str) -> tuple[dict, list]:
    data = validate_scope(scope)
    if not 1 <= len(selections) <= 100:
        raise ValueError('Select 1..100 candidates')
    rows = {r['api_id']: r for r in available['candidates']}
    apis, provenance = [], []
    for i, selection in enumerate(selections):
        row = rows[selection['api_id']]
        source = selection.get('policy_source', '').strip()
        confirmed = selection.get('policy_confirmed') is True and bool(source)
        obj = copy.deepcopy(selection['object'])
        if not confirmed:
            obj.pop('policy', None)
        apis.append({'key': f'candidate-{i}', 'method': 'GET', 'path': row['path'],
                     'response': selection['response'], 'objects': [obj]})
        provenance.append({**row, 'object_id': obj['id'], 'policy_source': source,
                           'policy_confirmed': confirmed, 'confirmed_by': username})
    config = {**data, 'apis': apis}
    parsed = parse_config(config)
    paths = [urlsplit(api.request_path(obj.object_id)).path for api in parsed.apis for obj in api.objects]
    if any(suspicious(path) for path in paths):
        raise ValueError('Object path may have side effects')
    # The template passed discover(); the object-substituted path must be inside the scope too.
    if any(not matches(path, scope['allow_paths']) or matches(path, scope.get('exclude_paths', []))
           for path in paths):
        raise ValueError('Object path is outside the allowed scope')
    return config, provenance
