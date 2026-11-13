"""Offline FUR-API corpus builder. Never writes original traffic or secrets."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from .adapters.fur_api import parse_fur
from .adapters.atrdf import parse_atrdf
from .adapters.restcov import parse_restcov

FUR_COMMIT = "fe63412637b60f7273d71613d9b8d39acd286187"
SOURCE_URLS = {
    "fur-train": f"https://raw.githubusercontent.com/yijunL/FUR-API/{FUR_COMMIT}/dataset/train.csv",
    "fur-test": f"https://raw.githubusercontent.com/yijunL/FUR-API/{FUR_COMMIT}/dataset/test.csv",
}
SOURCE_HASHES = {
    "fur-train": "b86549a4e3167754cf747d7a12c704a40a6bb36560818d27e2fa4ad55fe02acb",
    "fur-test": "7a71ae7ca2a7a54efb1507c7d3c05ca8963c313b676ae2c3be397be016809a1c",
}
ATRDF_COMMIT = "9494785a35dfa447bedddd80c0bb3fff3f0f464a"
ATRDF_URL = f"https://raw.githubusercontent.com/ArielCyber/Cisco_Ariel_Uni_API_security_challenge/{ATRDF_COMMIT}/Datasets/dataset_1_train.7z"
ATRDF_SHA256 = "29af96d8f701370aa12b3ca770ed23bb0963d76fe2506aa642a8f50350aa32f9"
ATRDF_VAL_URL = f"https://raw.githubusercontent.com/ArielCyber/Cisco_Ariel_Uni_API_security_challenge/{ATRDF_COMMIT}/Datasets/dataset_1_val.7z"
ATRDF_VAL_SHA256 = "fda545233a94fb5c028d2ea5788031eac88d8fda548d00c7d842d6953a613b69"
RESTCOV_COMMIT = "db317405ee48a8e8a33df814dd3d50bc5dbde469"
RESTCOV_URL = f"https://codeload.github.com/2tolgahan2/RESTCov/zip/{RESTCOV_COMMIT}"
RESTCOV_SHA256 = "0a9c8b4a0c72d4fb253998a65f7a6f55d56f1278d6e77a1bd4891ced734d360c"


def _json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_fur_corpus(sources: dict[str, bytes], out: Path, key: bytes) -> dict:
    """Create an offline, previously-inspected corpus. Refuses non-empty destinations."""
    if not sources or set(sources) - SOURCE_URLS.keys():
        raise ValueError("unrecognized or empty source selection")
    if not key:
        raise ValueError("local pseudonymization key required")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("corpus output directory must be empty")
    events, labels, source_stats = [], [], {}
    for dataset_id in sorted(sources):
        content = sources[dataset_id]
        digest = hashlib.sha256(content).hexdigest()
        observed, ground_truth, excluded = parse_fur(content, dataset_id, key, source_digest=digest)
        # Line counts here refer to parsed CSV rows, including explicitly excluded rows.
        source_stats[dataset_id] = {"url": SOURCE_URLS[dataset_id], "sha256": digest,
                                    "source_rows": len(observed) + sum(excluded.values()),
                                    "retained": len(observed), "excluded": excluded,
                                    "redistribution": "license_not_confirmed"}
        events.extend(observed)
        labels.extend(ground_truth)
    splits = {name: ("discovery_previously_inspected" if name == "fur-train"
                     else "check_previously_inspected_not_blind") for name in sources}
    return _finish(events, labels, source_stats, splits, out)


def build_atrdf_corpus(rows: list[dict], out: Path, key: bytes, *, source_digest: str,
                       dataset_id: str = "atrdf-1-train") -> dict:
    """Build ATRDF request corpus; same-generator validation is not external evidence."""
    if dataset_id not in {"atrdf-1-train", "atrdf-1-val"}:
        raise ValueError("unknown ATRDF dataset")
    if not key:
        raise ValueError("local pseudonymization key required")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("corpus output directory must be empty")
    events, labels, excluded = parse_atrdf(rows, dataset_id, key, source_digest=source_digest)
    stats = {dataset_id: {"url": ATRDF_URL if dataset_id == "atrdf-1-train" else ATRDF_VAL_URL,
                          "sha256": source_digest,
                          "source_rows": len(rows), "retained": len(events), "excluded": excluded,
                          "redistribution": "license_not_confirmed"}}
    splits = {dataset_id: ("discovery_previously_inspected" if dataset_id == "atrdf-1-train"
                           else "check_same_generator_previously_unexamined")}
    return _finish(events, labels, stats, splits, out)


def build_restcov_corpus(pairs: list[tuple[str, str]], spec: dict, out: Path, key: bytes, *, source_digest: str) -> dict:
    """Spec conformance examples are unlabelled for attack detection."""
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("corpus output directory must be empty")
    dataset_id = "restcov-petstore"
    events, labels, excluded = parse_restcov(pairs, spec, key, source_digest=source_digest)
    stats = {dataset_id: {"url": RESTCOV_URL, "sha256": source_digest,
                          "spec_sha256": hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest(),
                          "source_rows": len(pairs), "retained": len(events), "excluded": excluded,
                          "redistribution": "license_not_confirmed"}}
    return _finish(events, labels, stats, {dataset_id: "unlabelled_spec_conformance"}, out)


def _finish(events: list[dict], labels: list[dict], source_stats: dict, splits: dict, out: Path) -> dict:
    """Validate row accounting and persist only whitelisted normalized events."""
    if len(events) != len(labels) or len({e["event_id"] for e in events}) != len(events):
        raise ValueError("event/label integrity failure")
    if any(e["event_id"] != l["event_id"] for e, l in zip(events, labels)):
        raise ValueError("event/label pairing failure")
    if sum(s["source_rows"] for s in source_stats.values()) != len(events) + sum(
            sum(s["excluded"].values()) for s in source_stats.values()):
        raise ValueError("source row accounting failure")
    event_sources = {e["event_id"]: e["dataset_id"] for e in events}
    audit = {
        "events": len(events), "label_counts": dict(Counter(x["original_label"] for x in labels)),
        "principal_kind": dict(Counter(e["principal_kind"] for e in events)),
        "status_class": dict(Counter(str(e["status"] // 100) + "xx" for e in events)),
        "time_basis": dict(Counter(e["time_basis"] for e in events)),
        "route_mapping_status": dict(Counter(e["route_mapping_status"] for e in events)),
        "per_source": {name: {"events": sum(e["dataset_id"] == name for e in events),
                              "labels": dict(Counter(l["original_label"] for l in labels
                                                     if event_sources[l["event_id"]] == name))}
                       for name in source_stats},
    }
    for name, records in (("events.jsonl", events), ("labels.jsonl", labels)):
        with (out / name).open("w", encoding="utf-8", newline="\n") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    _json(out / "audit.json", audit)
    _json(out / "splits.json", splits)
    _json(out / "manifest.json", {"schema_version": 1, "sources": source_stats,
                                   "original_traffic_persisted": False,
                                   "source_labels_used_as_window_truth": False,
                                   "license": "unconfirmed; do not redistribute source files"})
    with (out / "exclusions.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["dataset_id", "reason", "count"])
        writer.writeheader()
        for name, stat in source_stats.items():
            writer.writerows({"dataset_id": name, "reason": why, "count": count}
                             for why, count in stat["excluded"].items())
    files = sorted(path for path in out.iterdir() if path.is_file())
    (out / "checksums.sha256").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files), encoding="utf-8")
    return {"sources": source_stats, "audit": audit, "splits": splits}
