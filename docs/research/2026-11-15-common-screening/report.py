"""Render saved comparison counts and latency; no model calls."""
import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads((args.run / "comparison.json").read_text(encoding="utf-8"))
    methods = list(cases[0]["comparison"])
    lines = ["# Saved common-frame comparison", "", "Authored synthetic expectations only. Not an accuracy benchmark.", "",
             "| Case | Authored expectation | " + " | ".join(methods) + " |",
             "|---|---|" + "---|" * len(methods)]
    for case in cases:
        lines.append(f"| {case['case_id']} | {case['authored_expectation']} | " + " | ".join(
            f"{case['comparison'][method]['decision']} ({case['comparison'][method]['status']})" for method in methods) + " |")
    stats = {}
    for method in methods:
        rows = [case["comparison"][method] for case in cases]
        stats[method] = {"statuses": dict(Counter(row["status"] for row in rows)),
                         "median_success_seconds": median(row["elapsed_seconds"] for row in rows if row["status"] == "ok"),
                         "review_targets_not_forwarded": [case["case_id"] for case in cases
                             if case["authored_expectation"] == "suspect" and case["comparison"][method]["decision"] == "normal"]}
    lines += ["", "| Method | Status counts | Median successful row seconds | Authored review targets not forwarded |",
              "|---|---|---:|---|"]
    for method, value in stats.items():
        lines.append(f"| {method} | {value['statuses']} | {value['median_success_seconds']:.6f} | "
                     f"{', '.join(value['review_targets_not_forwarded']) or 'none'} |")
    lines += ["", "![Same-input exploratory counts and latency](comparison.png)", ""]
    (args.run / "observations.md").write_text("\n".join(lines), encoding="utf-8")
    (args.run / "summary.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), layout="constrained")
    colors = ["#64748b", "#1d4ed8", "#94a3b8", "#475569"]
    axes[0].bar(methods, [len(stats[m]["review_targets_not_forwarded"]) for m in methods], color=colors)
    axes[0].set_title("Authored review targets not forwarded")
    axes[0].set_ylabel("Count among 4 synthetic review targets")
    axes[0].set_yticks(range(5))
    axes[0].set_ylim(0, 4.5)
    axes[1].bar(methods, [stats[m]["median_success_seconds"] for m in methods], color=colors)
    axes[1].set_title("Median successful first-stage row time")
    axes[1].set_ylabel("Seconds; model load excluded")
    for axis in axes:
        axis.spines[["top", "right"]].set_visible(False)
        axis.tick_params(axis="x", labelsize=9)
    fig.suptitle("7 synthetic windows; training 16 / calibration 8; not deployment performance")
    fig.savefig(args.run / "comparison.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
