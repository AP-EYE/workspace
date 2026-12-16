"""Replay shipped AP-EYE request-ML components on #289 development input.

No application, Akto, model server, or network calls. Input features are scored
before truth is read. This is an optional single-API screening signal, not the
active first-stage route or AP-EYE's final BOLA judgment.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
from importlib import metadata
import json
from pathlib import Path
import sys
import warnings

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATA = ROOT / "docs/dataset/issue289-development-v1"
ASSETS = ROOT / "src/ap_eye/analyzers/ml_assets/request_bola_multimodel_v1"
APP, API = "vulnshop", "GET /api/users/{id}"
POSITIVE = "confirmed_exposure"
NEGATIVE = {"allowed_owner_read", "allowed_public_read", "allowed_owner_public_profile",
            "allowed_cross_user_public_profile", "blocked"}


def read_jsonl(path):
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def predict(input_rows, assets):
    sys.path.insert(0, str(ROOT / "src"))
    from ap_eye.analyzers.ml_bundle import load_bundle
    from ap_eye.analyzers.ml_request_scoring import score_requests

    predictions, provenance = {}, {}
    for name in ("cblof", "ocsvm"):
        path = assets / "model" / f"{name}.skops"
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            bundle = load_bundle(path, detector_name=name)
        if (bundle.api_id != API or bundle.unit != "request" or
                bundle.feature_schema != "ap-eye.ml-request-features/2" or
                bundle.threshold_validated is not False):
            raise ValueError("bundle is not the shipped unvalidated single-API request model")
        provenance[name] = {
            "bundle_sha256": sha(path), "detector_name": name,
            "model_training_sklearn_version": bundle.sklearn_version,
            "runtime_sklearn_version": metadata.version("scikit-learn"),
            "threshold": float(bundle.threshold), "threshold_validated": bundle.threshold_validated,
            "load_warnings": dict(Counter(type(item.message).__name__ for item in caught)),
        }
        results = {}
        for row in input_rows:
            rid = row["request_id"]
            key = hashlib.sha256(("rid:" + rid).encode()).hexdigest()
            result = score_requests(bundle, [{"request_key": key, "api_id": API,
                                              "features": row["features"]}])
            if result["request_count"] != 1 or len(result["requests"]) != 1:
                raise ValueError("one-row serving result changed")
            outcome = result["requests"][0]
            if outcome["request_key"] != key:
                raise ValueError("request-level prediction was misattributed")
            if outcome["status"] == "ok":
                if outcome["anomalous"] is not (outcome["score"] > outcome["threshold"]):
                    raise ValueError("model flag disagrees with threshold")
                results[rid] = {"status": "ok", "anomalous": outcome["anomalous"],
                                "score": outcome["score"]}
            else:
                results[rid] = {"status": outcome["status"], "reason": outcome.get("reason")}
        predictions[name] = results
    return predictions, provenance


def score(predictions, truth, published, archive_scope):
    report = {}
    for name, model in predictions.items():
        confusion, context, reasons, original_published = Counter(), Counter(), Counter(), Counter()
        by_scope = defaultdict(Counter)
        for rid, outcome in model.items():
            label = truth[rid]
            status = label["truth_status"]
            scope = archive_scope.get(rid)
            if (status == POSITIVE or status in NEGATIVE) and scope is None:
                raise ValueError("scored request missing from the archived scope ledger")
            if outcome["status"] != "ok":
                reasons[(status, outcome["status"], outcome.get("reason"))] += 1
                if scope:
                    by_scope[scope]["unavailable"] += 1
                continue
            alert = outcome["anomalous"]
            if status == POSITIVE:
                kind = "tp" if alert else "fn"
                confusion[kind] += 1
                by_scope[scope][kind] += 1
            elif status in NEGATIVE:
                kind = "fp" if alert else "tn"
                confusion[kind] += 1
                by_scope[scope][kind] += 1
            else:
                context["alert" if alert else "clear"] += 1
            if status == POSITIVE and label.get("attack_intent") is True:
                original_published["tp" if alert else "fn"] += 1
            elif status in ("allowed_owner_read", "normal_setup_or_support") and label.get(
                    "attack_intent") is False:
                original_published["fp" if alert else "tn"] += 1
        expected = published["detectors"][name]
        for key in ("tp", "fp", "tn", "fn"):
            if original_published[key] != expected["serve_" + key]:
                raise ValueError("published serving benchmark did not reproduce: " + name + "/" + key)
        decided = sum(confusion.values())
        positive = confusion["tp"] + confusion["fn"]
        negative = confusion["tn"] + confusion["fp"]
        report[name] = {
            "applicable_scored_get": decided + sum(n for (status, _, _), n in reasons.items()
                                                if status == POSITIVE or status in NEGATIVE),
            "decided_scored_get": decided,
            "positive": positive, "negative": negative,
            "tp": confusion["tp"], "fp": confusion["fp"],
            "tn": confusion["tn"], "fn": confusion["fn"],
            "precision_decided": confusion["tp"] / (confusion["tp"] + confusion["fp"])
                                 if confusion["tp"] + confusion["fp"] else None,
            "recall_decided": confusion["tp"] / positive if positive else None,
            "context": dict(context),
            "by_archived_akto_scope": {scope: {key: counts[key] for key in
                ("tp", "fp", "tn", "fn", "unavailable")}
                for scope, counts in sorted(by_scope.items())},
            "unavailable_by_truth_status": {
                " | ".join(str(part) for part in key): value for key, value in reasons.items()},
            "published_attack_intent_subset_reproduced": dict(original_published),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--assets", type=Path, default=ASSETS)
    parser.add_argument("--output", type=Path,
                        default=HERE / "artifacts/offline-request-ml.json")
    parser.add_argument("--private-ledger", type=Path,
                        help="optional request-ID predictions outside version control")
    args = parser.parse_args()
    if args.private_ledger and (args.private_ledger.resolve().is_relative_to(ROOT.resolve()) or
                                args.private_ledger.resolve().is_relative_to(args.dataset.resolve())):
        raise ValueError("keep request-ID ledger outside the checkout and dataset")
    manifest = sha(args.dataset / "manifest-v3.json")
    inputs = list(read_jsonl(args.dataset / "development-input.jsonl.gz"))
    if len(inputs) != 11461 or len({row["request_id"] for row in inputs}) != len(inputs):
        raise ValueError("development input changed")
    target = [row for row in inputs if row["app"] == APP and row["api_id"] == API]
    if len(target) != 1792:
        raise ValueError("single-API cohort changed")
    # All model calls finish before this ground-truth file is opened.
    predictions, provenance = predict(target, args.assets)
    truth = {row["request_id"]: row for row in read_jsonl(
        args.dataset / "development-truth.jsonl.gz")}
    if truth.keys() != {row["request_id"] for row in inputs}:
        raise ValueError("input and truth request IDs differ")
    from akto_archive import LEDGER, audit as audit_archive
    archive_ledger = audit_archive(args.dataset)[3]
    rid_pos, scope_pos = LEDGER.index("request_id"), LEDGER.index("scope")
    archive_scope = {row[rid_pos]: row[scope_pos] for row in archive_ledger}
    if (len(archive_scope) != 7929 or
            Counter(archive_scope.values()) !=
            {"setup": 10, "pilot": 70, "outside_batches": 7849}):
        raise ValueError("archived Akto scope changed")
    published = json.loads((args.assets / "metrics.json").read_bytes())
    metrics = score(predictions, truth, published, archive_scope)
    if any(result["applicable_scored_get"] != 1758 or
           result["decided_scored_get"] != 1758 for result in metrics.values()):
        raise ValueError("model API scored-GET scope changed")
    report = {
        "schema": "ap-eye.issue335.offline-request-ml/1",
        "dataset_manifest_sha256": manifest,
        "scope": "shipped optional request ML components, one VulnShop API; not an active first-stage or final BOLA verdict",
        "input_truth_separation": "predict on development-input before opening development-truth",
        "execution_unit": "one request per score_requests call",
        "scored_get_total": 7929,
        "model_api": {"app": APP, "api_id": API},
        "input_requests_on_model_api": len(target),
        "context_requests_on_model_api": len(target) - metrics["cblof"]["applicable_scored_get"],
        "scored_get_outside_model_api": 7929 - metrics["cblof"]["applicable_scored_get"],
        "archived_akto_scope": dict(Counter(archive_scope.values())),
        "models": {name: {**provenance[name], **metrics[name]} for name in provenance},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.private_ledger:
        args.private_ledger.parent.mkdir(parents=True, exist_ok=True)
        with args.private_ledger.open("w", encoding="utf-8", newline="\n") as stream:
            for row in target:
                rid = row["request_id"]
                stream.write(json.dumps({"request_id": rid, "truth_status": truth[rid]["truth_status"],
                    "archived_akto_scope": archive_scope.get(rid),
                    **{name: predictions[name][rid] for name in predictions}}, sort_keys=True) + "\n")
    print(json.dumps({name: {key: metrics[name][key] for key in
                      ("decided_scored_get", "tp", "fp", "tn", "fn")}
                      for name in metrics}, sort_keys=True))


if __name__ == "__main__":
    main()
