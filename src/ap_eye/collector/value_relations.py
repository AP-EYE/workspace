"""Bounded value-flow observations. Equality is not identity, ownership or policy."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote

from ap_eye.collector.masking import prefix_field

SAFE_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]{0,63}$')
SECRET = re.compile(r'password|passwd|secret|token|authorization|cookie|api.?key', re.I)
LIMIT = 32


def _safe_key(key: str) -> bool:
    return SAFE_KEY.fullmatch(key) is not None and not SECRET.search(key) and not prefix_field(key)


def _values(node, pointer='', depth=0):
    if depth > 4:
        return
    if isinstance(node, dict):
        for key, value in list(node.items())[:64]:
            if isinstance(key, str) and _safe_key(key):
                yield from _values(value, pointer + '/' + key, depth + 1)
    elif isinstance(node, list):
        for n, value in enumerate(node[:10]):
            yield from _values(value, pointer + '/' + str(n), depth + 1)
    elif type(node) in (str, int):
        value = str(node)
        if (value and len(value) <= 256 and not value.startswith(('hmac:', 'Bearer ', 'Basic '))
                and value.lower() not in ('true', 'false', 'ok', 'success', 'null', 'none')):
            yield pointer, value


def value_relations(events, pseudonym):
    """Only earlier responses -> later requests, with event/pointer provenance.

    Identifiers are compared in memory and emitted as existing session aliases.
    Field names and app paths do not select candidates. No JWT claims are read.
    """
    prior = {}
    links = []
    truncated = False
    for n, event in enumerate(events, 1):
        inputs = []
        path = event.get('path')
        if isinstance(path, str):
            inputs.extend(('path', '/segments/' + str(n), unquote(part))
                          for n, part in enumerate(path.split('/')) if part and len(part) <= 256)
        query = event.get('query')
        if isinstance(query, str):
            inputs.extend(('query', '/' + k, v) for k, v in parse_qsl(query)
                          if _safe_key(k) and len(v) <= 256)
        request = event.get('request') or {}
        if request.get('logged') == 'full':
            inputs.extend(('request', pointer, value) for pointer, value in _values(request.get('content')))
        for location, pointer, value in inputs[:64]:
            if value in prior and not value.startswith(('hmac:', 'Bearer ', 'Basic ')):
                seq, source = prior[value]
                if len(links) < LIMIT:
                    links.append({'value': pseudonym(value), 'from': {'seq': seq, 'pointer': source},
                                  'to': {'seq': n, 'location': location, 'pointer': pointer}})
                else:
                    truncated = True
        response = event.get('response') or {}
        if 200 <= event.get('status', 0) < 300 and response.get('logged') == 'full':
            for pointer, value in list(_values(response.get('content')))[:64]:
                prior[value] = n, pointer
    return links, truncated
