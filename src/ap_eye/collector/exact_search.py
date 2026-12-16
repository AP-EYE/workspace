"""Resolve exact-match queries against each concrete ES mapping, never analyzed text.

Mappings are supplied by the transport. No application routes or identity field names
are interpreted here. A text field without an exact subfield is a collection error.
"""
from __future__ import annotations

from copy import deepcopy


class CollectionError(OSError):
    """A collection failure must never become evidence that no traffic exists."""


class NoIndexMappings(CollectionError):
    """No concrete index exists yet, so the first exact lookup may be retried."""


EXACT_TYPES = frozenset({'keyword', 'constant_keyword', 'wildcard', 'ip', 'boolean',
                         'byte', 'short', 'integer', 'long', 'unsigned_long', 'date', 'date_nanos'})


def exact_field(mapping: dict, field: str, values: list) -> str | None:
    """None means unmapped; incompatible/ignored values fail rather than broaden."""
    if field == '_index':
        return field
    node = mapping
    parts = field.split('.')
    for n, part in enumerate(parts):
        node = node.get('properties', {}).get(part, node.get('fields', {}).get(part))
        if node is None:
            return None
        if node.get('type') == 'flattened':
            # ES flattened roots and their keys support keyword-style term/terms.
            if node.get('index') is False or any(isinstance(v, str) and len(v) > node.get('ignore_above', float('inf')) for v in values):
                raise CollectionError(f'unsearchable flattened field: {field}')
            return field
        if node.get('type') == 'alias':
            raise CollectionError(f'unsupported exact field alias: {field}')
        if n < len(parts) - 1 and node.get('type') == 'nested':
            raise CollectionError(f'nested exact field needs an explicit nested query: {field}')
    target = field
    if node.get('type') == 'text':
        candidates = [(k, v) for k, v in node.get('fields', {}).items() if v.get('type') in EXACT_TYPES]
        candidates.sort(key=lambda pair: (pair[0] != 'keyword', pair[0]))
        if not candidates:
            raise CollectionError(f'no exact subfield: {field}')
        name, node = candidates[0]
        target = field + '.' + name
    if node.get('type') not in EXACT_TYPES or node.get('index') is False:
        raise CollectionError(f'unsearchable exact field: {field}')
    # A normalizer may collapse distinct credential fingerprints/identifiers.
    if node.get('normalizer'):
        raise CollectionError(f'normalized exact field needs explicit handling: {field}')
    if any(isinstance(v, str) and len(v) > node.get('ignore_above', float('inf')) for v in values):
        raise CollectionError(f'exact field value exceeds indexing limit: {field}')
    return target


def mapped_query(query: dict, mapping: dict) -> dict:
    if 'term' in query or 'terms' in query:
        kind = 'term' if 'term' in query else 'terms'
        if len(query[kind]) != 1:
            raise CollectionError('invalid exact query')
        field, value = next(iter(query[kind].items()))
        values = value if kind == 'terms' else [value.get('value') if isinstance(value, dict) else value]
        target = exact_field(mapping, field, values)
        return {kind: {target: deepcopy(value)}} if target else {'match_none': {}}
    if 'bool' in query:
        result = deepcopy(query['bool'])
        for key in ('filter', 'must', 'must_not', 'should'):
            if key in result:
                clauses = result[key] if isinstance(result[key], list) else [result[key]]
                result[key] = [mapped_query(clause, mapping) for clause in clauses]
        return {'bool': result}
    return deepcopy(query)


def mapped_body(body: dict, mappings: dict) -> dict:
    """Bind each rewritten query to its concrete index so mixed mappings cannot leak."""
    if not mappings:
        raise NoIndexMappings('no index mappings available')
    branches = []
    for index, definition in mappings.items():
        mapping = definition.get('mappings', {})
        branches.append({'bool': {'filter': [{'term': {'_index': index}}, mapped_query(body['query'], mapping)]}})
    if all(branch['bool']['filter'][1] == {'match_none': {}} for branch in branches):
        raise CollectionError('exact query field unmapped across indices')
    return {**deepcopy(body), 'query': {'bool': {'should': branches, 'minimum_should_match': 1}}}
