"""Reproducible same-frame rules/ML/SemIf comparison on declared synthetic traffic.

CLI creates new evidence only. Raw collector fields are projected before storage.
No supervised accuracy metrics: expectations below are authored, not reviewed labels.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ap_eye.collector.gateway import to_event
from ap_eye.screening.features import Reference, collector_events, window, fingerprint
from ap_eye.screening.analyzers import Rules, IsolationForest, StandardizedDistance, SemIf, GuardedSemIf, run


def fixture() -> tuple[list[dict], list[dict], list[dict], list[tuple[str, dict, str]], dict]:
    """Exercise actual collector conversion with generated, explicitly artificial logs."""
    base = datetime(2026, 11, 14, tzinfo=timezone.utc)
    logs = []
    case_specs = [("usual", 10, 550, 2, 0, False, "normal"),
                  ("burst", 100, 550, 2, 0, False, "suspect"),
                  ("large-response", 10, 60000, 2, 0, False, "suspect"),
                  ("many-objects", 12, 550, 12, 0, False, "suspect"),
                  ("denials", 10, 550, 2, 10, False, "suspect"),
                  ("missing-response", 10, 550, 2, 0, True, "insufficient"),
                  ("empty-window", 0, 550, 2, 0, False, "insufficient")]
    specs = [("reference", 8 + i % 5, 480 + (i % 7) * 20, 2 + i % 2,
              int(i % 4 == 0), False, "normal") for i in range(24)] + case_specs
    for index, (_, count, size, objects, denials, missing, _) in enumerate(specs):
        start = base + timedelta(minutes=index)
        for number in range(count):
            logs.append({"time": (start + timedelta(seconds=number * 59 / max(count, 1))).isoformat(),
                         "method": "GET", "path": f"/api/records/{number % objects}",
                         "status": 403 if number < denials else 200,
                         "duration_ms": 8 + number % 5,
                         "request": {"headers": {"authorization": "synthetic-actor-fingerprint"},
                                     "body": {"bytes": 0}},
                         "response": {"body": {"bytes": None if missing else size}}})
    collected = [to_event(record) for record in logs]
    events = collector_events(collected, pseudonym_key=b"synthetic-fixture-key-not-for-production")
    api_id, actor = events[0]["api_id"], events[0]["actor"]
    coverage = {"coverage_start": base.isoformat(),
                "coverage_end": (base + timedelta(minutes=len(specs))).isoformat()}
    windows = [window(events, api_id=api_id, actor=actor, start=(base + timedelta(minutes=i)).isoformat(),
                      seconds=60, **coverage) for i in range(len(specs))]
    cases = [(spec[0], windows[24 + i], spec[-1]) for i, spec in enumerate(case_specs)]
    provenance = {"source_kind": "synthetic_gateway_fixture", "events": len(events),
                  "generator": "ap_eye.research.screening_compare.fixture", "coverage": coverage,
                  "training_windows": 16, "calibration_windows": 8, "evaluation_windows": len(cases),
                  "split_purpose": "future windows for an already observed API/actor, not unseen-user evaluation",
                  "label_status": "authored expectations; excluded from precision/recall metrics",
                  "pseudonym_key": "public synthetic key only; use a private per-installation key for real inputs"}
    return events, windows[:16], windows[16:24], cases, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--selected", choices=("rules", "ml", "semif", "semif-guarded"), default="semif-guarded")
    parser.add_argument("--semif", action="store_true", help="run actual local SemIf using existing environment variables")
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda", help="SemIf device; CUDA by default, no silent CPU fallback")
    parser.add_argument("--explain", action="store_true", help="run one local GGUF second-stage explanation")
    parser.add_argument("--gguf", type=Path)
    args = parser.parse_args()
    if args.explain and (args.gguf is None or not args.gguf.is_file()):
        parser.error("--explain requires an existing --gguf file")
    args.output.mkdir(parents=True, exist_ok=False)
    events, training, calibration, cases, provenance = fixture()
    reference = Reference(training, calibration)
    stages = {"rules": Rules(reference), "ml": StandardizedDistance(reference),
              "iforest-control": IsolationForest(reference)}
    backend_model = None
    if args.semif:
        # Explicit loading makes resource ownership/close visible and keeps 2nd
        # stage generation from retaining two copies of the GGUF simultaneously.
        import os
        from ap_eye.screening.gguf_scorer import GGUFScorer
        backend_model = GGUFScorer(
            os.environ["AP_EYE_SEMIF_GGUF"], os.environ["AP_EYE_SEMIF_TOKENIZER"],
            os.environ["AP_EYE_SEMIF_REVISION"], device=args.device, threads=6, context_tokens=2048)
        scorer = backend_model
    else:
        def scorer(_row):
            from ap_eye.analyzers.contract import AnalyzerUnavailable
            raise AnalyzerUnavailable("SemIf explicitly disabled for this comparison")
    # Raw and guarded SemIf consume the exact same row. Share its real result
    # rather than evaluating the same expensive model prompt twice.
    scored_rows = {}
    def cached_scorer(row):
        key = fingerprint(row)
        if key not in scored_rows:
            scored_rows[key] = scorer(row)
        return scored_rows[key]
    stages["semif"] = SemIf(reference, scorer=cached_scorer)
    stages["semif-guarded"] = GuardedSemIf(reference, scorer=cached_scorer)
    comparisons, frames = [], []
    started = time.perf_counter()
    try:
        for case_id, observed, expected in cases:
            frame = reference.frame(observed, case_id=case_id)
            frames.append(frame)
            result = run(frame, stages, selected=args.selected)
            result["authored_expectation"] = expected
            comparisons.append(result)
            print(case_id, {key: value["decision"] for key, value in result["comparison"].items()}, flush=True)
    finally:
        if backend_model is not None:
            backend_model.close()
    # Persist first-pass results before starting any optional slow explanation.
    (args.output / "comparison.json").write_text(json.dumps(comparisons, indent=2), encoding="utf-8")
    (args.output / "frames.json").write_text(json.dumps(frames, indent=2), encoding="utf-8")
    (args.output / "reference.json").write_text(json.dumps({"training": training, "calibration": calibration,
        "features": reference.features, "excluded": reference.excluded, "id": reference.id}, indent=2), encoding="utf-8")
    provenance.update(python=platform.python_version(), platform=platform.platform(),
                      first_pass_seconds=time.perf_counter() - started, selected=args.selected,
                      actual_semif=args.semif,
                      requested_device=args.device if args.semif else None,
                      model_metadata=backend_model.metadata if backend_model is not None else None,
                      code_sha256={str(p.relative_to(Path(__file__).parents[2])): hashlib.sha256(p.read_bytes()).hexdigest()
                                   for p in [Path(__file__), *Path(__file__).parents[1].joinpath("screening").glob("*.py")]})
    (args.output / "provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    from ap_eye.screening.handoff import handoff
    from ap_eye.model.backends.local_gguf import LocalGGUFBackend
    # One concrete 2nd-stage execution proves the path; other selected candidates
    # remain explicitly pending rather than inventing explanations.
    selected_candidate = next((item for item in comparisons if item["first_stage"]["status"] == "ok"
                               and item["first_stage"]["decision"] != "normal"), None)
    details = []
    for item in comparisons:
        first = item["first_stage"]
        if first["decision"] == "normal" or first["status"] != "ok":
            details.append({"case_id": item["case_id"], **handoff(first, analysis_id=item["case_id"])})
        elif args.explain and item is selected_candidate:
            with LocalGGUFBackend(args.gguf, max_tokens=256, n_threads=6) as backend:
                details.append({"case_id": item["case_id"], **handoff(first, analysis_id=item["case_id"], backend=backend)})
        else:
            details.append({"case_id": item["case_id"], "status": "pending",
                            "reason": "one-explanation demonstration budget" if args.explain else "explanation not requested",
                            "judgment": {"verdict": "보류", "confidence": None}})
    (args.output / "handoff.json").write_text(json.dumps(details, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
