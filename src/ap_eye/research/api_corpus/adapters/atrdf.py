"""ATRDF-1 JSON adapter: extract only bounded, non-secret evidence flags."""
from __future__ import annotations

import hashlib
import hmac
import re
from collections import Counter
from email.utils import parsedate_to_datetime
from urllib.parse import unquote, urlsplit

from ..signatures import url_signature_match

ATTACK_TYPES = {"SQL Injection", "Directory Traversal", "RCE", "Log Forging", "LOG4J", "Cookie Injection"}


def path_dotdot(url: str) -> bool:
    path = urlsplit(url).path
    for _ in range(4):
        if any(part == ".." for part in path.replace("\\", "/").split("/")):
            return True
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    return False


def parse_atrdf(rows: list[dict], dataset_id: str, key: bytes, *, source_digest: str) -> tuple[list[dict], list[dict], dict]:
    if not key or not dataset_id or not source_digest:
        raise ValueError("source identity and local pseudonymization key required")
    # This source marks attacks by adding an Attack_Tag key only to the attack
    # request; a benign request simply has no such key at all (verified: key
    # count + no-key count reproduces the known 2264/2018 train split). If NO
    # row in the whole file ever carries the key (e.g. the val export), the
    # file was never tagged and every row is genuinely unlabelled, not normal.
    any_tag_present = any("Attack_Tag" in row.get("request", {}) for row in rows)
    events, labels, excluded = [], [], Counter()
    for index, row in enumerate(rows, 1):
        try:
            req, res = row["request"], row["response"]
            method, url = req["method"].strip().upper(), req["url"]
            status = int(res["status_code"])
            if not re.fullmatch(r"[A-Z]+", method) or not 100 <= status <= 599 or not urlsplit(url).path:
                excluded["invalid_http"] += 1
                continue
        except (KeyError, ValueError, AttributeError, TypeError):
            excluded["invalid_http"] += 1
            continue
        try:
            stamp = parsedate_to_datetime(req["headers"]["Date"])
            if stamp.utcoffset() is None:
                raise ValueError("timezone absent")
        except (KeyError, ValueError, TypeError, AttributeError):
            excluded["missing_or_invalid_request_date"] += 1
            continue
        cookie = req["headers"].get("Cookie") or ""
        principal = hmac.new(key, (dataset_id + "\0" + cookie).encode(), hashlib.sha256).hexdigest()[:24] if cookie else None
        path = urlsplit(url).path
        event_id = hashlib.sha256(f"{dataset_id}:{source_digest}:{index}".encode()).hexdigest()[:24]
        event = {"event_id": event_id, "dataset_id": dataset_id, "source_row_id": index,
                 "timestamp": stamp.isoformat(), "time_basis": "request_date_header",
                 "time_resolution": "second", "method": method, "status": status,
                 "api_key": method + " path_sha256:" + hashlib.sha256(path.encode()).hexdigest()[:24],
                 "route_mapping_status": "no_spec", "principal_key": principal,
                 "principal_kind": "cookie_fingerprint_not_account" if principal else "unavailable",
                 "record_key": None, "features": {"path_dotdot_segment": path_dotdot(url),
                                                   "url_signature_candidate": url_signature_match(url)}}
        tagged = "Attack_Tag" in req
        tag = req.get("Attack_Tag")
        events.append(event)
        labels.append({"event_id": event_id,
                       "original_label": ("anomaly" if tagged else "normal") if any_tag_present else None,
                       "original_attack_type": (tag if tag in ATTACK_TYPES else "unrecognized_tag") if tagged else None,
                       "label_unit": "request" if any_tag_present else "unlabelled", "label_source": dataset_id})
    return events, labels, dict(excluded)
