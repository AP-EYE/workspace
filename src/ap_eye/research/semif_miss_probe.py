"""One-factor probes of the recorded response-size miss; synthetic diagnostic cases."""
from __future__ import annotations

import argparse
import copy
import itertools
import json
import platform
from pathlib import Path

from ap_eye.research.screening_compare import fixture
from ap_eye.screening.features import Reference, fingerprint
from ap_eye.screening.analyzers import SemIf


def captured_row(reference, frame):
    rows = []
    def capture(row):
        rows.append(copy.deepcopy(row))
        return {"option_ids": ["normal", "suspect", "insufficient"], "probabilities": [1, 0, 0]}
    SemIf(reference, scorer=capture).predict(frame)
    return rows[0]


def variants(row: dict, frame: dict) -> list[tuple[str, dict]]:
    rows = [("original", copy.deepcopy(row))]
    response_line = next(line for line in row["state"].splitlines() if line.startswith("response_body_bytes_mean:"))
    only = copy.deepcopy(row)
    only["state"] = row["state"].splitlines()[0] + "\n" + response_line
    rows.append(("response-only", only))
    first = copy.deepcopy(row)
    lines = first["state"].splitlines()
    first["state"] = "\n".join([lines[0], response_line] + [line for line in lines[1:] if line != response_line])
    rows.append(("response-first", first))
    renamed = copy.deepcopy(row)
    renamed["state"] = renamed["state"].replace("response_body_bytes_mean", "average response size in bytes")
    rows.append(("response-name", renamed))
    compared = copy.deepcopy(row)
    index = frame["features"].index("response_body_bytes_mean")
    current = frame["observed_window"][index]
    maximum = max(values[index] for values in frame["baseline_windows"])
    compared["state"] += (f"\nComputed response-size comparison: observed {current} bytes "
                          f"{'exceeds' if current > maximum else 'does not exceed'} the historical maximum "
                          f"{maximum} bytes. Ratio = {current / maximum if maximum else None}.")
    rows.append(("computed-comparison", compared))
    criterion = copy.deepcopy(row)
    criterion["question"] = ("Does ANY supplied traffic feature deviate greatly from its historical range? "
                             "A large response-size increase needs review even if request count and status are usual. "
                             "Choose suspect for such a deviation; this does not establish BOLA.")
    rows.append(("explicit-criterion", criterion))
    for order in itertools.permutations(range(3)):
        if order == (0, 1, 2):
            continue
        reordered = copy.deepcopy(row)
        reordered["options"] = [copy.deepcopy(row["options"][index]) for index in order]
        rows.append(("order-" + "-".join(option["id"] for option in reordered["options"]), reordered))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gguf", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    _, training, calibration, cases, _ = fixture()
    reference = Reference(training, calibration)
    from semif_phase1 import llamacpp_backend
    model, tokenizer, metadata = llamacpp_backend.load_model(
        str(args.tokenizer), args.revision, args.gguf, threads=6, context_tokens=4096)
    saved = []
    try:
        with (args.output / "results.jsonl").open("w", encoding="utf-8") as output:
            for case_id, observed, _ in (cases[0], cases[2]):
                frame = reference.frame(observed, case_id=case_id)
                original = captured_row(reference, frame)
                for name, row in variants(original, frame):
                    # Identifier is not in direct_messages and cannot influence logits.
                    row["id"] = f"{case_id}:{name}"
                    result = llamacpp_backend.score(model, tokenizer, row, metadata, 4096)
                    probabilities = dict(zip(result["option_ids"], result["probabilities"]))
                    record = {"case_id": case_id, "variant": name, "row": row, "result": result,
                              "decision": max(probabilities, key=probabilities.get),
                              "review_at_005": 1 - probabilities["normal"] > .05}
                    saved.append(record)
                    output.write(json.dumps(record) + "\n")
                    output.flush()
                    print(case_id, name, record["decision"], record["review_at_005"], flush=True)
    finally:
        model.close()
    (args.output / "manifest.json").write_text(json.dumps({
        "scope": "synthetic miss diagnosis, not benchmark", "python": platform.python_version(),
        "rows": len(saved), "reference_id": reference.id, "results_digest": fingerprint(saved),
        "fixed_gguf": metadata["gguf"], "backend": metadata}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
