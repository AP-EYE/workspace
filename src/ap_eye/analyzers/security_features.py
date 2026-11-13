"""Reduce a collector request to bounded, non-secret features before security rules.

This is an independent single-request signal, not a BOLA/vulnerability verdict.
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from urllib.parse import unquote

_BAD_PERCENT = re.compile(r'%(?![0-9a-fA-F]{2})')
_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'}
_LOGGED = {'full', 'empty', 'skipped', 'none', 'withheld'}


def _path_traversal(path: object) -> bool | None:
    if not isinstance(path, str) or not path.startswith('/') or len(path) > 4096:
        return None
    # Collector supplies the request-target path, not a URL with an authority.
    # urlsplit('//../private') would treat '..' as the host and miss the segment.
    decoded = path
    for depth in range(3):
        if _BAD_PERCENT.search(decoded):
            return None
        if '..' in decoded.replace('\\', '/').split('/'):
            return True
        if '%' not in decoded:
            return False
        if depth == 2:
            return None
        try:
            decoded = unquote(decoded, errors='strict')
        except UnicodeDecodeError:
            return None
    return None


def _bounded_number(value: object, maximum: float) -> float | None:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximum:
        return None
    return value


def _logged(part: object) -> str:
    if not isinstance(part, dict):
        return 'unknown'
    value = part.get('logged')
    return value if isinstance(value, str) and value in _LOGGED else 'unknown'


def _content_type(part: object) -> str:
    if not isinstance(part, dict):
        return 'unknown'
    value = part.get('content_type')
    if value is None:
        return 'unknown'
    if not isinstance(value, str):
        return 'unknown'
    name = value.split(';', 1)[0].strip().lower()
    if name == 'application/json' or name.endswith('+json'):
        return 'json'
    if name == 'application/x-www-form-urlencoded':
        return 'form'
    return 'other'


def filter_event(event: dict) -> dict:
    """Use raw collector data transiently; never copy path/query/header/body values."""
    request, response = event.get('request'), event.get('response')
    query = event.get('query')
    method = event.get('method')
    return {'timestamp': event['time'], 'method': method if isinstance(method, str) and method in _METHODS else 'OTHER',
            'status': event['status'],
            'features': {'path_traversal': _path_traversal(event.get('path')),
                         'has_query': bool(query) if isinstance(query, str) else None,
                         'duration_ms': _bounded_number(event.get('duration_ms'), 86_400_000),
                         'request_body_bytes': _bounded_number(request.get('bytes') if isinstance(request, dict) else None, 1_000_000_000),
                         'response_body_bytes': _bounded_number(response.get('bytes') if isinstance(response, dict) else None, 1_000_000_000),
                         'request_body_logged': _logged(request), 'response_body_logged': _logged(response),
                         'request_content_type': _content_type(request),
                         'response_content_type': _content_type(response)}}


def _validate_filtered(data: dict) -> None:
    if not isinstance(data, dict) or set(data) != {'timestamp', 'method', 'status', 'features'}:
        raise ValueError('invalid filtered event')
    try:
        moment = datetime.fromisoformat(data['timestamp'].replace('Z', '+00:00'))
    except (AttributeError, TypeError, ValueError) as error:
        raise ValueError('invalid filtered timestamp') from error
    if moment.utcoffset() is None or type(data['method']) is not str or data['method'] not in _METHODS | {'OTHER'}:
        raise ValueError('invalid filtered identity')
    if type(data['status']) is not int or not 100 <= data['status'] <= 599:
        raise ValueError('invalid filtered status')
    fields = {'path_traversal', 'has_query', 'duration_ms', 'request_body_bytes',
              'response_body_bytes', 'request_body_logged', 'response_body_logged',
              'request_content_type', 'response_content_type'}
    features = data['features']
    if not isinstance(features, dict) or set(features) != fields:
        raise ValueError('invalid filtered features')
    if any(features[key] is not None and type(features[key]) is not bool
           for key in ('path_traversal', 'has_query')):
        raise ValueError('invalid filtered boolean')
    for key, maximum in (('duration_ms', 86_400_000), ('request_body_bytes', 1_000_000_000),
                         ('response_body_bytes', 1_000_000_000)):
        if features[key] is not None and _bounded_number(features[key], maximum) is None:
            raise ValueError('invalid filtered number')
    if any(type(features[key]) is not str or features[key] not in _LOGGED | {'unknown'}
           for key in ('request_body_logged', 'response_body_logged')):
        raise ValueError('invalid filtered body state')
    if any(type(features[key]) is not str or features[key] not in {'json', 'form', 'other', 'unknown'}
           for key in ('request_content_type', 'response_content_type')):
        raise ValueError('invalid filtered content type')


def evaluate_filtered(data: dict) -> dict:
    """Built-in path traversal candidate on typed sanitized input, including anonymous requests."""
    _validate_filtered(data)
    features = data['features']
    match = features['path_traversal']
    return {'rule_id': 'path_traversal_attempt',
            'status': 'alert' if match is True else 'insufficient_data' if match is None else 'no_match',
            'matched': match,
            'evidence': {'path_traversal': match},
            'timestamp': data['timestamp'], 'method': data['method'], 'http_status': data['status']}


def summarize_security(events: list[dict]) -> dict:
    """Keep bounded, non-secret alert evidence; do not persist raw or filtered requests."""
    alerts = []
    undecided = 0
    alert_count = 0
    for event in events:
        result = evaluate_filtered(filter_event(event))
        if result['status'] == 'insufficient_data':
            undecided += 1
        elif result['status'] == 'alert':
            alert_count += 1
            alerts.append(result)
    return {'evaluated': len(events), 'alert_count': alert_count,
            'unavailable': undecided, 'alerts': alerts[-5000:]}
