"""Render the saved exploratory results without invoking a model.

Usage: python report.py --run evidence/run-01
Requires matplotlib for the standalone PNG. Table expectations are authored
synthetic targets, not independent labels or measured deployment accuracy.
"""
import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    records = [json.loads(line) for line in (args.run / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    summary = json.loads((args.run / "summary.json").read_text(encoding="utf-8"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    groups = list(summary["groups"].items())
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5), layout="constrained")
    labels = [name.replace(":", "\n") for name, _ in groups]
    for axis, field, title in zip(axes,
            ("authored_target_disagreements", "not_forwarded_despite_review_target"),
            ("Top choice differs from authored target", "Review target not forwarded at score > 0.05")):
        values = [len(group[field]) for _, group in groups]
        bars = axis.bar(range(len(groups)), values, color=["#64748b", "#1d4ed8"] * 3)
        axis.set_xticks(range(len(groups)), labels, fontsize=8)
        axis.set_ylim(0, max(group["rows"] for _, group in groups) + 0.6)
        axis.set_yticks(range(max(group["rows"] for _, group in groups) + 1))
        axis.set_title(title, fontsize=11)
        axis.set_ylabel("Synthetic cases (not an error-rate estimate)")
        axis.bar_label(bars, padding=3)
        axis.spines[["top", "right"]].set_visible(False)
    case_count = len({record["case_id"] for record in records})
    fig.suptitle(f"SemIf input/prompt exploration: {case_count} authored cases, one pass per variant", fontsize=12)
    fig.savefig(args.run / "comparison.png", dpi=180)
    plt.close(fig)

    lines = ["# Saved result observations", "", "Synthetic exploration only. No benchmark or calibrated confidence claims.", "",
             "| Representation / question | Rows | Errors | Top-choice disagreements | Review targets not forwarded | Median row seconds |",
             "|---|---:|---:|---:|---:|---:|"]
    for name, group in groups:
        seconds = statistics.median(group["seconds"]) if group["seconds"] else None
        seconds_text = f"{seconds:.3f}" if seconds is not None else "N/A"
        lines.append(f"| {name} | {group['rows']} | {group['errors']} | "
                     f"{len(group['authored_target_disagreements'])} | "
                     f"{len(group['not_forwarded_despite_review_target'])} | {seconds_text} |")
    by_case = defaultdict(dict)
    for record in records:
        by_case[record["case_id"]][f"{record['mode']}:{record['question']}"] = record
    keys = [key for key, _ in groups]
    lines.extend(["", "Each cell: top choice / whether forwarded using the existing unvalidated 0.05 threshold.", "",
                  "| Case | Authored target | " + " | ".join(keys) + " |",
                  "|---|---|" + "---|" * len(keys)])
    for case_id, results in by_case.items():
        cells = []
        for key in keys:
            result = results[key]
            if result["status"] == "ok":
                forwarded = "forward" if result["forwarded_at_placeholder_threshold"] else "hold-back"
                cells.append(f"{result['decision']} / {forwarded}")
            else:
                cells.append("execution error")
        lines.append(f"| {case_id} | {next(iter(results.values()))['expected']} | " + " | ".join(cells) + " |")
    lines.extend(["", "Row time includes tokenization and inference; model load is excluded. Fixed order, no repetitions.",
                  "", "![Exploratory counts](comparison.png)", ""])
    (args.run / "observations.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
