"""RESTCov Petstore HTTP transcript + Swagger 2.0 adapter (no attack truth)."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections import Counter
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from ..signatures import url_signature_match


def _headers(text: str) -> dict[str, str]:
    headers = {}
    for line in text.splitlines()[1:]:
        if not line.strip():
            break
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    return headers


def _template_match(path: str, template: str) -> bool:
    parts = []
    for part in template.split("/"):
        parts.append("[^/]+" if re.fullmatch(r"\{[^{}]+\}", part) else re.escape(part))
    return bool(re.fullmatch("/".join(parts), path))


def parse_restcov(pairs: list[tuple[str, str]], spec: dict, key: bytes, *, source_digest: str) -> tuple[list[dict], list[dict], dict]:
    if not key or not source_digest or not isinstance(spec.get("paths"), dict):
        raise ValueError("key, source digest and Swagger paths required")
    base = spec.get("basePath", "").rstrip("/")
    routes = [(method.upper(), base + template, template)
              for template, operations in spec["paths"].items()
              for method in operations if method.upper() in {"GET", "PUT", "POST", "DELETE", "PATCH", "HEAD", "OPTIONS"}]
    spec_id = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:24]
    events, labels, excluded = [], [], Counter()
    for index, (request, response) in enumerate(pairs, 1):
        if request is None or response is None:
            excluded["oversized_http_pair"] += 1
            continue
        try:
            method, url, protocol = request.splitlines()[0].split(" ", 2)
            status = int(response.splitlines()[0].split(" ", 2)[1])
            path = urlsplit(url).path
            if not protocol.startswith("HTTP/") or not path or not 100 <= status <= 599:
                raise ValueError("invalid request/response line")
        except (IndexError, ValueError, TypeError, AttributeError):
            excluded["invalid_http_pair"] += 1
            continue
        matched = next((full for verb, full, _ in routes if verb == method.upper() and _template_match(path, full)), None)
        headers = _headers(request)
        authorization = headers.get("authorization")
        principal = hmac.new(key, ("restcov\0" + authorization).encode(), hashlib.sha256).hexdigest()[:24] if authorization else None
        date = _headers(response).get("date")
        timestamp = None
        if date:
            try:
                parsed = parsedate_to_datetime(date)
                timestamp = parsed.isoformat() if parsed.utcoffset() is not None else None
            except (TypeError, ValueError, IndexError):
                pass
        event_id = hashlib.sha256(f"restcov-petstore:{source_digest}:{index}".encode()).hexdigest()[:24]
        events.append({"event_id": event_id, "dataset_id": "restcov-petstore", "source_row_id": index,
                       "timestamp": timestamp, "time_basis": "response_date_header" if timestamp else "unavailable",
                       "time_resolution": "second" if timestamp else None,
                       "method": method.upper(), "status": status,
                       "api_key": method.upper() + " " + (matched or "path_sha256:" + hashlib.sha256(path.encode()).hexdigest()[:24]),
                       "route_mapping_status": "matched" if matched else "unmatched", "spec_id": spec_id,
                       "principal_key": principal,
                       "principal_kind": "authorization_fingerprint_not_account" if principal else "unavailable",
                       "record_key": None, "features": {"spec_operation_mismatch": matched is None,
                                                         "url_signature_candidate": url_signature_match(url)}})
        labels.append({"event_id": event_id, "original_label": None, "original_attack_type": None,
                       "label_unit": "unlabelled", "label_source": "no_attack_labels"})
    return events, labels, dict(excluded)
