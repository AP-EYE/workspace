"""Exploratory input/prompt ablation for #172; synthetic cases, not a benchmark.

The production analyzer is unchanged. All representations retain the same source
facts; ratios and prose are deterministic transformations, not model-generated
explanations. Authored expectations never enter the scored prompt.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from ap_eye.analyzers.contract import validate_input
from ap_eye.analyzers.semif import OPTIONS, OPTION_TEXT, QUESTION, build_row

MODES = ("raw", "ratios", "narrative")
QUESTIONS = {
    "legacy-bola": (QUESTION, OPTION_TEXT),
    "screening": (
        "Does this API traffic need deeper review for unusual activity, possible "
        "authorization abuse, or missing essential evidence?",
        ("The traffic matches usual behavior and any supplied authorization context; no review signal.",
         "Unusual traffic or access inconsistent with supplied authorization context needs deeper review.",
         "Essential evidence is missing; do not treat this as confirmed normal."),
    ),
}


def load_cases(path: Path) -> list[dict]:
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("expected a nonempty list of synthetic cases")
    ids = set()
    for case in cases:
        if not isinstance(case.get("id"), str) or not case["id"] or case["id"] in ids:
            raise ValueError("case IDs must be unique nonempty strings")
        ids.add(case["id"])
        if case.get("expected") not in OPTIONS:
            raise ValueError("expected must be an authored normal/suspect/insufficient target")
        prepare(case)
    return cases


def prepare(case: dict) -> tuple[dict, dict]:
    data = {key: case[key] for key in ("api_id", "features", "baseline_windows", "observed_window")}
    validate_input(data)
    if not data["baseline_windows"]:
        raise ValueError("comparison requires baseline windows")
    if len(set(data["features"])) != len(data["features"]):
        raise ValueError("duplicate features")
    for row in [*data["baseline_windows"], data["observed_window"]]:
        if not all(type(value) in (int, float) and math.isfinite(value) for value in row):
            raise ValueError("features must be finite numbers, not booleans or missing values")
    context = case.get("context", {})
    if not isinstance(context, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                               for k, v in context.items()):
        raise ValueError("context must contain explicit string facts")
    state = build_row(data)["state"]
    state["context"] = dict(context)
    ratios = {}
    for name, observed in state["observed"].items():
        maximum = state["usual"][name]["max"]
        ratio = observed / maximum if maximum else None
        if ratio is not None and not math.isfinite(ratio):
            raise ValueError("ratio overflow")
        ratios[name] = ratio
    return state, ratios


def comparison_row(case: dict, mode: str, question: str) -> dict:
    state, ratios = prepare(case)
    if mode == "ratios":
        state = {**state, "observed_divided_by_historical_max": ratios}
    elif mode == "narrative":
        lines = [f"API: {state['api']}. Historical window count: {state['baseline_windows']}."]
        for name, observed in state["observed"].items():
            usual = state["usual"][name]
            ratio = "undefined because historical maximum is zero" if ratios[name] is None else repr(ratios[name])
            lines.append(f"Feature {name}: observed {observed!r}; historical median {usual['median']!r}; "
                         f"historical maximum {usual['max']!r}; observed divided by historical maximum: {ratio}.")
        lines.append("Supplied context facts: " + json.dumps(state["context"], sort_keys=True, ensure_ascii=False))
        state = "\n".join(lines)
    elif mode != "raw":
        raise ValueError("unknown representation")
    prompt, options = QUESTIONS[question]
    return {"id": f"{case['id']}:{mode}:{question}", "state": state, "question": prompt,
            "options": [{"id": key, "description": text} for key, text in zip(OPTIONS, options)]}


def summarize(records: list[dict]) -> dict:
    groups = {}
    for record in records:
        key = f"{record['mode']}:{record['question']}"
        group = groups.setdefault(key, {"rows": 0, "errors": 0, "authored_target_disagreements": [],
                                        "not_forwarded_despite_review_target": [], "seconds": []})
        group["rows"] += 1
        if record["status"] != "ok":
            group["errors"] += 1
            continue
        if record["decision"] != record["expected"]:
            group["authored_target_disagreements"].append(record["case_id"])
        if record["expected"] != "normal" and not record["forwarded_at_placeholder_threshold"]:
            group["not_forwarded_despite_review_target"].append(record["case_id"])
        group["seconds"].append(record["result"]["total_seconds"])
    return {"scope": "synthetic exploratory ablation, no accuracy or deployment claims",
            "threshold": 0.05, "threshold_status": "unvalidated production placeholder, not tuned here",
            "groups": groups}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="new directory; existing evidence is never overwritten")
    parser.add_argument("--gguf", required=True, type=Path)
    parser.add_argument("--tokenizer", required=True, type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--threads", type=int, default=6)
    args = parser.parse_args()
    cases = load_cases(args.cases)
    rows = [(case, mode, question, comparison_row(case, mode, question))
            for case in cases for mode in MODES for question in QUESTIONS]
    if not args.gguf.is_file() or not args.tokenizer.is_dir():
        raise ValueError("GGUF and tokenizer must already exist locally")
    args.output.mkdir(parents=True, exist_ok=False)
    from semif_phase1 import llamacpp_backend
    source_file = Path(llamacpp_backend.__file__)
    provenance = {"started_at": datetime.now(timezone.utc).isoformat(), "python": platform.python_version(),
                  "platform": platform.platform(), "threads": args.threads,
                  "case_sha256": hashlib.sha256(args.cases.read_bytes()).hexdigest(),
                  "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  "backend_sha256": hashlib.sha256(source_file.read_bytes()).hexdigest(),
                  "backend_revision": subprocess.check_output(
                      ["git", "-C", str(source_file.parent), "rev-parse", "HEAD"], text=True).strip(),
                  "tokenizer_revision_label": args.revision, "rows": len(rows),
                  "tokenizer_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                       for p in sorted(args.tokenizer.iterdir()) if p.is_file()},
                  "network": "local tokenizer and GGUF only; offline environment requested"}
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        os.environ[key] = "1"
    (args.output / "provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    records = []
    model, tokenizer, metadata = llamacpp_backend.load_model(
        str(args.tokenizer.resolve()), args.revision, args.gguf, threads=args.threads, context_tokens=4096)
    try:
        with (args.output / "rows.jsonl").open("w", encoding="utf-8") as prompts, \
                (args.output / "results.jsonl").open("w", encoding="utf-8") as output:
            for case, mode, question, row in rows:
                prompts.write(json.dumps(row, ensure_ascii=False) + "\n")
                prompts.flush()
                record = {"case_id": case["id"], "mode": mode, "question": question,
                          "expected": case["expected"], "status": "error"}
                try:
                    result = llamacpp_backend.score(model, tokenizer, row, metadata, 4096)
                    probabilities = dict(zip(result["option_ids"], result["probabilities"]))
                    if set(probabilities) != set(OPTIONS) or not all(math.isfinite(v) and 0 <= v <= 1
                                                                    for v in probabilities.values()):
                        raise ValueError("invalid option scores")
                    record.update(status="ok", result=result, decision=max(probabilities, key=probabilities.get),
                                  score=1 - probabilities["normal"],
                                  forwarded_at_placeholder_threshold=(1 - probabilities["normal"]) > 0.05)
                except Exception as error:
                    record["error"] = f"{type(error).__name__}: {error}"
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
                output.flush()
                records.append(record)
                print(f"{len(records)}/{len(rows)} {row['id']} {record.get('decision', 'error')}", flush=True)
    finally:
        model.close()
    provenance["finished_at"] = datetime.now(timezone.utc).isoformat()
    (args.output / "provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    (args.output / "summary.json").write_text(json.dumps(summarize(records), indent=2), encoding="utf-8")
    if any(record["status"] != "ok" for record in records):
        raise SystemExit("one or more scoring rows failed; inspect results.jsonl")


if __name__ == "__main__":
    main()
