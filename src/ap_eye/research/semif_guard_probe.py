"""Actual local scoring plus a separately visible numerical guard, synthetic only."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ap_eye.research.screening_compare import fixture
from ap_eye.screening.features import Reference, window
from ap_eye.screening.analyzers import GuardedSemIf
from ap_eye.screening.gguf_scorer import GGUFScorer
from ap_eye.screening.handoff import handoff


def peak_fixture():
    """100 responses per five-minute window; one large response only at evaluation."""
    begin = datetime(2026, 11, 14, tzinfo=timezone.utc)
    coverage = {"coverage_start": begin.isoformat(), "coverage_end": (begin + timedelta(seconds=7500)).isoformat()}
    windows = []
    for n in range(25):
        rows = [{"timestamp": (begin + timedelta(seconds=n * 300 + i * 2)).isoformat(),
                 "api_id": "GET /records/{id}", "actor": "synthetic-actor", "record_id": "synthetic-record",
                 "status": 200, "response_body_bytes": 60000 if n == 24 and i == 99 else 600,
                 "request_body_bytes": 0, "duration_ms": 10} for i in range(100)]
        windows.append(window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"],
                              start=(begin + timedelta(seconds=n * 300)).isoformat(), seconds=300, **coverage))
    return Reference(windows[:16], windows[16:24]), windows[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gguf", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--vendor-src", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.vendor_src.resolve()))
    args.output.mkdir(parents=True, exist_ok=False)
    _, training, calibration, cases, _ = fixture()
    reference = Reference(training, calibration)
    peak_reference, peak = peak_fixture()
    pending = [(reference, cases[0][1], "usual"), (reference, cases[2][1], "large-response"),
               (peak_reference, peak, "single-peak-300s"), (reference, cases[5][1], "missing-response")]
    with GGUFScorer(args.gguf, args.tokenizer, args.revision, device=args.device) as scorer:
        with (args.output / "results.jsonl").open("w", encoding="utf-8") as output:
            for ref, observed, name in pending:
                frame = ref.frame(observed, case_id=name)
                calls = []
                def score(row):
                    result = scorer(row)
                    calls.append({"row": row, "result": result})
                    return result
                result = GuardedSemIf(ref, scorer=score).predict(frame)
                record = {"case_id": name, "frame": frame, "first_stage": result,
                          "actual_scorings": calls, "handoff_without_backend": handoff(result, analysis_id=name),
                          "scope": "authored synthetic regression; not reviewed attack labels"}
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
                output.flush()
                print(name, result["status"], result["decision"], "actual_calls", len(calls), flush=True)
        (args.output / "manifest.json").write_text(json.dumps(scorer.metadata, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
