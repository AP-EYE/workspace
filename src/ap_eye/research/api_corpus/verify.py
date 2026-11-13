"""Verify a locally produced corpus without exposing original traffic."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ARTIFACTS = {"events.jsonl", "labels.jsonl", "audit.json", "splits.json", "manifest.json", "exclusions.csv"}
FORBIDDEN_EVENT_KEYS = {"label", "original_label", "Attack_Tag", "request_url", "headers", "body", "source_ip", "cookie", "authorization"}
ALLOWED_FEATURES = {"path_dotdot_segment", "spec_operation_mismatch", "url_signature_candidate"}


def verify_run(root: Path) -> dict:
    """Validate checksums, event-label bijection, declared counts, and safe key allowlist."""
    expected = {}
    for line in (root / "checksums.sha256").read_text(encoding="utf-8").splitlines():
        digest, sep, name = line.partition("  ")
        if not sep or name not in ARTIFACTS or name in expected or len(digest) != 64:
            raise ValueError("unexpected checksum entry")
        expected[name] = digest
    if set(expected) != ARTIFACTS:
        raise ValueError("missing checksum entry")
    for name, digest in expected.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError("checksum mismatch: " + name)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    audit = json.loads((root / "audit.json").read_text(encoding="utf-8"))
    splits = json.loads((root / "splits.json").read_text(encoding="utf-8"))
    events = {}
    with (root / "events.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if (FORBIDDEN_EVENT_KEYS & event.keys() or
                    set(event.get("features", {})) - ALLOWED_FEATURES or
                    event["event_id"] in events):
                raise ValueError("unsafe/duplicate event")
            events[event["event_id"]] = event
    label_ids = set()
    with (root / "labels.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event_id = json.loads(line)["event_id"]
            if event_id in label_ids:
                raise ValueError("duplicate label")
            label_ids.add(event_id)
    if set(events) != label_ids or audit["events"] != len(events):
        raise ValueError("event/label accounting mismatch")
    if set(splits) != set(manifest["sources"]):
        raise ValueError("split/source mismatch")
    for name, source in manifest["sources"].items():
        if (source["source_rows"] != source["retained"] + sum(source["excluded"].values()) or
                source["retained"] != sum(event["dataset_id"] == name for event in events.values())):
            raise ValueError("source accounting mismatch: " + name)
    return {"events": len(events), "sources": {name: stat["source_rows"] for name, stat in manifest["sources"].items()},
            "verified_files": len(expected)}
