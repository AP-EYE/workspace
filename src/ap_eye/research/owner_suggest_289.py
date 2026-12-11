"""Score the owner field suggestion (#235) on the #289 dataset: a baseline for #309 and the re-test of #308.

From src/: python -m ap_eye.research.owner_suggest_289 [--split train] [--sessions 300] [--half tune] [--before old.py]
           [--json out.json]

The #289 files keep no response text: each response is a list of pseudonymized leaves (JSON pointer, kind,
value_key). Equal values share a value_key, which is all the suggestion needs. This module rebuilds log.js-shaped
gateway records from those leaves and runs the suggestion as the dashboard does, then compares the first
candidate with the owner pointers recorded in `policy-observation-config.json` (the configuration used during
collection, not a BOLA label).

Two choices here are this adapter's, not facts of the dataset:
* Login responses lost their token (removed as sensitive) and their path (OTHER_CONFIG_UNMAPPED). A POST whose
  leaves hold the app's configured login user pointer is taken as the login, and its token is the auth
  fingerprint the same session's later requests carry (session_key grouping). Likewise a masked, authorized
  GET whose leaves hold the configured self-endpoint user pointer (`selves`, crAPI's dashboard `/email`) is
  taken as that self endpoint.
* Paths are rebuilt from `api_id`: each `{name}` becomes the first 24 characters of the request's `path_key`
  (a pseudonym). Masked paths (OTHER_CONFIG_UNMAPPED) are dropped except the logins above. The configured APIs are
  passed as spec templates, as on a server with the OpenAPI spec registered: without one the dashboard hides fixed
  paths with little per-requester traffic (#292), which would leave e.g. `GET /api/cart` unscored.

`--half` splits the rows into "tune", used while improving the suggestion (#309), and "report", kept for the
final comparison (#308) so the numbers are not fitted to it. The unit is the run (`run_key`, a stable hash), so
an attack run never lands in both halves; a run of more than BIG_RUN sessions (the development split keeps all
its 100 normal sessions per app in one run) is split by session instead, or one half would have no normal use.

`--before` scores another owner_suggest.py instead (e.g. `git show 62489e6:src/ap_eye/screening/owner_suggest.py`, the
code before #309), with the given and no login rules only: it has no login inference.

Truth labels (`*-truth`) are never read. Synthetic apps only; this is no detection measurement.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from ap_eye.collector.gateway import read_gateway_log
from ap_eye.inventory.traffic import spec_templates
from ap_eye.screening.owner_suggest import draft, inferred_logins, rank

ROOT = Path(__file__).resolve().parents[3]
DATASET = ROOT / 'docs' / 'dataset' / 'issue289-development-v1'
MASKED = 'OTHER_CONFIG_UNMAPPED'
LOGIN_PATH = '/__login__'  # stands in for the masked login path; the login rule below uses the same key
SELF_PATH = '/__self__'  # likewise for the masked self endpoint


def load_module(path: Path):
    """An owner_suggest.py from another commit, loaded under its own name (dataclasses need it in sys.modules)."""
    spec = importlib.util.spec_from_file_location(f'owner_suggest_{path.stem}', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _body(leaves: list[dict]):
    root: dict = {}
    for leaf in leaves:
        tokens = [token.replace('~1', '/').replace('~0', '~') for token in leaf['field'].split('/')[1:]]
        if not tokens or tokens == ['']:
            continue
        node = root
        for token in tokens[:-1]:
            child = node.get(token)
            if not isinstance(child, dict):
                child = node[token] = {}
            node = child
        node[tokens[-1]] = None if leaf['kind'] == 'NoneType' else leaf['value_key']

    def lists(node):
        if isinstance(node, dict):
            node = {key: lists(value) for key, value in node.items()}
            if node and all(key.isdigit() for key in node):
                return [node[key] for key in sorted(node, key=int)]
        return node
    return lists(root)


def _path(api_id: str, path_key: str | None) -> str:
    template = api_id.split(' ', 1)[1]
    return re.sub(r'\{[^{}/]+\}', (path_key or 'x' * 24)[:24], template)


def _login_user(config: dict) -> str | None:
    """The user pointer of the app's single configured login, if any."""
    logins = config.get('logins') or {}
    return next(iter(logins.values()))['user'] if len(logins) == 1 else None


def _self_user(config: dict) -> str | None:
    selves = config.get('selves') or {}
    return next(iter(selves.values()))['user'] if len(selves) == 1 else None


def records(rows: list[dict], config: dict) -> list[dict]:
    """log.js-shaped records for one app, in time order (see the module docstring for the two adapter choices)."""
    user, self_user = _login_user(config), _self_user(config)
    sessions: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        sessions[row['session_key']].append(row)
    out = []
    for events in sessions.values():
        events.sort(key=lambda row: row['time'])
        auth = next((row['auth_key'] for row in events if row.get('auth_key')), None)
        for row in events:
            leaves = (row.get('response_evidence') or {}).get('leaves') or []
            fields = {leaf['field'] for leaf in leaves}
            headers = {'authorization': 'hmac:' + row['auth_key'][:16]} if row.get('auth_key') else {}
            if row['api_id'] == MASKED:
                ok = 200 <= row['status'] < 300
                if user and row['method'] == 'POST' and ok and user in fields and auth:
                    path, content, headers = LOGIN_PATH, {**_body(leaves), 'token': 'hmac:' + auth[:16]}, {}
                elif self_user and row['method'] == 'GET' and ok and self_user in fields and headers:
                    path, content = SELF_PATH, _body(leaves)
                else:
                    continue
            else:
                path, content = _path(row['api_id'], row.get('path_key')), (_body(leaves) if leaves else None)
            body = {'bytes': (row.get('features') or {}).get('response_bytes') or 0,
                    'logged': 'full' if content is not None else 'skipped'}
            if content is not None:
                body['content'] = content
            out.append({'time': row['time'], 'method': row['method'], 'path': path, 'status': row['status'],
                        'duration_ms': (row.get('features') or {}).get('duration_ms') or 0,
                        'request': {'headers': headers},
                        'response': {'headers': {'content-type': 'application/json'}, 'body': body}})
    out.sort(key=lambda record: record['time'])
    return out


def same_value(rows: list[dict], api_id: str, left: str, right: str) -> bool | None:
    """Whether two response pointers hold the same value in every 2xx response that has both (None: never both).

    Picking either then yields the same owners, so a candidate equal to the truth this way is the same answer
    under another name (e.g. VulnBank `/debug_info/looked_up_by_merchant/id` beside `/merchant_id`).
    """
    both = 0
    for row in rows:
        if row['api_id'] != api_id or not 200 <= row['status'] < 300:
            continue
        leaves = {leaf['field']: leaf['value_key'] for leaf in (row.get('response_evidence') or {}).get('leaves') or ()}
        if left in leaves and right in leaves:
            if leaves[left] != leaves[right]:
                return False
            both += 1
    return True if both else None


BIG_RUN = 20


def half(key: str) -> str:
    """'tune' or 'report' for a run (or a session of a big run), fixed by a stable hash."""
    return 'tune' if hashlib.sha256(key.encode()).digest()[0] % 2 == 0 else 'report'


def halves(rows: list[dict]) -> list[str]:
    """The half of each row: by run, or by session inside a run of more than BIG_RUN sessions."""
    sessions: dict = defaultdict(set)
    for row in rows:
        sessions[(row['app'], row['run_key'])].add(row['session_key'])
    return [half(row['session_key'] if len(sessions[(row['app'], row['run_key'])]) > BIG_RUN else row['run_key'])
            for row in rows]


def _pointer(rule: dict) -> str:
    return (rule.get('items') or '') + (rule.get('owner') or '?' + str(rule.get('query')))


def score(app: str, rows: list[dict], config: dict, *, logins_mode: str, module=None) -> list[dict]:
    """One line per owner API of the app's configuration: truth, first candidate, confident or not."""
    events, counts = read_gateway_log([json.dumps(record) for record in records(rows, config)])
    user, self_user = _login_user(config), _self_user(config)
    logins = {}
    if logins_mode == 'given' and user:
        logins['logins'] = {f'POST {LOGIN_PATH}': {'token': '/token', 'user': user}}
    if logins_mode == 'given' and self_user:
        logins['selves'] = {f'GET {SELF_PATH}': {'user': self_user}}
    logins = logins or None
    if logins_mode == 'inferred':  # #309: what the log itself shows, as the dashboard does with no rules
        logins = inferred_logins(events)
    templates = spec_templates([{'method': key.split(' ', 1)[0], 'path': key.split(' ', 1)[1]}
                                for key in config.get('owners') or {}])
    ranker, drafter = (module.rank, module.draft) if module is not None else (rank, draft)
    report = ranker(events, ownership=logins, templates=templates)
    configuration, review = drafter(report['apis'], logins, events=events, templates=templates)
    by_api = {api['api_id']: api for api in report['apis']}
    reviewed = {item['api_id']: item.get('reason') for item in review}
    lines = []
    for api_id, rule in (config.get('owners') or {}).items():
        truth = _pointer(rule)
        found = by_api.get(api_id)
        top = found['candidates'][0] if found and found['candidates'] else None
        chosen = (configuration or {}).get('owners', {}).get(api_id)
        top_pointer = _pointer(top['rule']) if top else None
        same = (top_pointer == truth or (top is not None and not top['rule'].get('items') and 'owner' in rule
                                         and same_value(rows, api_id, top_pointer, truth) is True))
        chosen_same = chosen is not None and (_pointer(chosen) == truth or (
            not chosen.get('items') and 'owner' in rule and same_value(rows, api_id, _pointer(chosen), truth) is True))
        lines.append({'app': app, 'api_id': api_id, 'truth': truth, 'query_rule': 'query' in rule,
                      'reads': found['reads'] if found else 0, 'actors': found['actors'] if found else 0,
                      'status': found['status'] if found else 'not_seen',
                      'top': _pointer(top['rule']) if top else None,
                      'top_score': round(top['score'], 3) if top else None,
                      'top_correct': bool(top) and top_pointer == truth,
                      'top_same_value': bool(same),
                      'confident': chosen is not None,
                      'confident_wrong': chosen is not None and not chosen_same,
                      'review': reviewed.get(api_id), 'login_rule': logins_mode,
                      'others_owned': ','.join(_pointer(r) for r in (found or {}).get('others_owned', [])),
                      'login_found': json.dumps((logins or {}).get('logins') or {}, ensure_ascii=False)
                      if logins_mode == 'inferred' else ''})
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split', default='train', choices=('train', 'calibration', 'development'))
    parser.add_argument('--sessions', type=int, default=300, help='sessions per app (sorted by key), 0 = all')
    parser.add_argument('--half', default='all', choices=('all', 'tune', 'report'))
    parser.add_argument('--before', type=Path, help='another owner_suggest.py to score, e.g. the code before #309')
    parser.add_argument('--json', type=Path)
    args = parser.parse_args()
    module = load_module(args.before) if args.before else None
    policy = json.loads((DATASET / 'policy-observation-config.json').read_text(encoding='utf-8'))
    with gzip.open(DATASET / f'{args.split}-input.jsonl.gz', 'rt', encoding='utf-8') as stream:
        rows = [json.loads(line) for line in stream]
    if args.half != 'all':
        rows = [row for row, part in zip(rows, halves(rows)) if part == args.half]
    results = []
    for app, config in sorted(policy.items()):
        app_rows = [row for row in rows if row['app'] == app]
        if args.sessions:
            keep = set(sorted({row['session_key'] for row in app_rows})[:args.sessions])
            app_rows = [row for row in app_rows if row['session_key'] in keep]
        for mode in ('given', 'none') if module else ('given', 'inferred', 'none'):
            results += score(app, app_rows, config, logins_mode=mode, module=module)
    header = ('app', 'api_id', 'login_rule', 'truth', 'top', 'top_score', 'top_correct', 'top_same_value', 'confident',
              'confident_wrong', 'status', 'review', 'actors', 'reads', 'login_found', 'others_owned')
    print('\t'.join(header))
    for line in results:
        print('\t'.join(str(line[key]) for key in header))
    if args.json:
        args.json.write_text(json.dumps({'split': args.split, 'sessions': args.sessions, 'half': args.half,
                                         'before': str(args.before or ''), 'results': results},
                                        ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
