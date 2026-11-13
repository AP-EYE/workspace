"""FUR-API request-labelled CSV adapter. Source IP is only a proxy key."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import re
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..signatures import url_signature_match


def parse_fur(data: bytes, dataset_id: str, key: bytes, *, source_digest: str) -> tuple[list[dict], list[dict], dict]:
    if not key or not dataset_id or not source_digest:
        raise ValueError("source identity and local pseudonymization key required")
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    required = {"timestamp", "method", "request_url", "status", "source_ip", "type"}
    if not required.issubset(rows.fieldnames or []):
        raise ValueError("required FUR-API columns missing")
    events, labels, excluded = [], [], Counter()
    for index, row in enumerate(rows, 2):
        try:
            method = row["method"].strip().upper()
            status = int(row["status"])
            path = urlsplit(row["request_url"].strip()).path
            label = row["type"].strip()
            if not re.fullmatch(r"[A-Z]+", method) or not path or not 100 <= status <= 599:
                excluded["invalid_http"] += 1
                continue
            if label not in {"normal", "anomaly"}:
                excluded["unknown_label"] += 1
                continue
        except (KeyError, TypeError, ValueError, AttributeError):
            excluded["invalid_http"] += 1
            continue
        try:
            timestamp = datetime.strptime(row["timestamp"].strip(), "%Y/%m/%d %H:%M").replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError, AttributeError):
            excluded["invalid_timestamp"] += 1
            continue
        ip = (row.get("source_ip") or "").strip()
        principal = hmac.new(key, (dataset_id + "\0" + ip).encode(), hashlib.sha256).hexdigest()[:24] if ip else None
        event_id = hashlib.sha256(f"{dataset_id}:{source_digest}:{index}".encode()).hexdigest()[:24]
        events.append({"event_id": event_id, "dataset_id": dataset_id, "source_row_id": index,
                       "timestamp": timestamp.isoformat(), "time_basis": "request_minute_assumed_utc",
                       "time_resolution": "minute", "method": method,
                       "api_key": method + " path_sha256:" + hashlib.sha256(path.encode()).hexdigest()[:24],
                       "route_mapping_status": "no_spec", "principal_key": principal,
                       "principal_kind": "source_ip_proxy" if principal else "unavailable",
                       "record_key": None, "status": status,
                       "features": {"url_signature_candidate": url_signature_match(row["request_url"].strip())}})
        labels.append({"event_id": event_id, "original_label": label, "label_unit": "request",
                       "label_source": dataset_id})
    return events, labels, dict(excluded)
