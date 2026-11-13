"""Load only pinned parsing/decision helpers, never the original model runner."""
import ast
import json
from pathlib import Path

FUNCTIONS = {
    'parse', 'is_code_quote', 'similar_in', 'verified', 'decide', 'squash',
    'unit_code', 'endpoint_context', 'same_class_queryset',
}
CONSTANTS = {
    'ANSWER', 'QUOTE', 'PLACEHOLDER', 'WRAPPED_ANSWER', 'HANGUL', 'CODE_MARK',
    'ITEM', 'QUOTE_SIMILARITY', 'SYSTEM', 'NUM_CTX', 'NUM_PREDICT', 'SEED',
}


def load_baseline(cache):
    path = cache / 'pr151/draft_policy.py'
    selected = []
    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Import):
            if all(alias.name in {'re', 'json'} for alias in node.names):
                selected.append(node)
        elif isinstance(node, ast.ImportFrom) and node.module in {'difflib', 'pathlib'}:
            selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS:
            selected.append(node)
        elif isinstance(node, ast.Assign):
            names = {n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)}
            if names and names <= CONSTANTS:
                selected.append(node)
    namespace = {}
    exec(compile(ast.Module(body=selected, type_ignores=[]), 'pinned-pr151-helpers', 'exec'), namespace)
    return namespace


def records(cache):
    return [json.loads(path.read_text(encoding='utf-8'))
            for path in sorted((cache / 'pr151').glob('tune-*.json'))]


def row_key(row):
    return row['app'] + '/' + row['endpoint']


def context(cache, baseline, candidates, row):
    units = candidates[row['app']]['units']
    handler = next(u for u in units if u['kind'] == 'handler' and u['name'] == row['endpoint'])
    root = cache / 'sources' / row['app']
    target_text, body = baseline['unit_code'](root, handler)
    sent = {handler['file']: dict(body)}
    blocks = []
    for unit in baseline['endpoint_context'](units, handler):
        text, context_body = baseline['unit_code'](root, unit)
        blocks.append(text)
        sent.setdefault(unit['file'], {}).update(context_body)
    prompt = ('[대상 경로]\n' + target_text + '\n\n[참고]\n' +
              ('\n\n'.join(blocks) or '(없음)') + '\n\n[대상 경로]에 대해 1~5번을 답해줘.')
    return handler, sent, body, prompt


def linked(rows, raw):
    """Reproduce original linking for an ablation, not a new framework guarantee."""
    output = {}
    for row in rows:
        key = row_key(row)
        source = row['app'] + '/' + str(row['class']) + '.get_queryset'
        output[key] = raw[source] if row['uses_get_object'] and source in raw else raw[key]
    return output
