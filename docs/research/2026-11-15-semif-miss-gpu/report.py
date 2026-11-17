"""Summarize recorded diagnostics and optional same-adapter device timings."""
import json
from pathlib import Path
from statistics import median


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def main():
    root = Path(__file__).resolve().parent
    probes = read(root / "evidence/cpu-probes/results.jsonl")
    lines = ["# Saved prompt sensitivity results", "", "Synthetic diagnostic controls only. No precision/recall claim.", "",
             "| Case | Variant | P(normal) | Review at score > 0.05 |", "|---|---|---:|---|"]
    for item in probes:
        p = dict(zip(item["result"]["option_ids"], item["result"]["probabilities"]))["normal"]
        lines.append(f"| {item['case_id']} | {item['variant']} | {p:.8f} | {item['review_at_005']} |")
    stats = {case: {"rows": len(selected := [r for r in probes if r["case_id"] == case]),
                    "review_count": sum(r["review_at_005"] for r in selected)} for case in ("usual", "large-response")}
    timings = {}
    for device in ("cpu", "cuda"):
        path = root / f"evidence/{device}-benchmark/results.jsonl"
        if path.exists():
            rows = read(path)
            timings[device] = {case: median(r["result"]["total_seconds"] for r in rows if r["case_id"] == case)
                               for case in ("usual", "large-response")}
    if len(timings) == 2:
        lines += ["", "Same GPU-capable environment, same adapter and prompt hashes, 3 repeats, 1 unmeasured warm-up.", "",
                  "| Case | CPU median seconds | CUDA median seconds | Ratio CPU/CUDA |", "|---|---:|---:|---:|"]
        for case in timings["cpu"]:
            cpu, cuda = timings["cpu"][case], timings["cuda"][case]
            lines.append(f"| {case} | {cpu:.4f} | {cuda:.4f} | {cpu / cuda:.2f} |")
        lines += ["", "Argmax option and the review gate are different outputs.", "",
                  "| Device | Case | P(normal), first repeat | Review at >0.05 |", "|---|---|---:|---|"]
        for device in ("cpu", "cuda"):
            for row in read(root / f"evidence/{device}-benchmark/results.jsonl"):
                if row["repeat"] == 0:
                    p = dict(zip(row["result"]["option_ids"], row["result"]["probabilities"]))["normal"]
                    lines.append(f"| {device} | {row['case_id']} | {p:.8f} | {row['review_at_005']} |")
    (root / "observations.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "summary.json").write_text(json.dumps({"prompt_diagnostics": stats, "device_medians_seconds": timings}, indent=2), encoding="utf-8")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = ["original", "response-only", "response-first", "response-name", "computed-comparison", "explicit-criterion"]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4), layout="constrained")
    for ax, case in zip(axes, ("usual", "large-response")):
        selected = {r["variant"]: r for r in probes if r["case_id"] == case}
        values = [1 - dict(zip(selected[name]["result"]["option_ids"], selected[name]["result"]["probabilities"]))["normal"] for name in names]
        ax.barh(names[::-1], values[::-1], color="#28638c")
        ax.axvline(.05, color="#a34230", linestyle="--", label="unvalidated review threshold")
        ax.set(xlim=(0, 1.02), xlabel="1 - conditional P(normal), not attack probability", title=case)
        ax.legend(fontsize=7, loc="lower right")
    fig.savefig(root / "prompt-sensitivity.png", dpi=160)
    plt.close(fig)
    if len(timings) == 2:
        fig, ax = plt.subplots(figsize=(6.5, 4), layout="constrained")
        cases = list(timings["cpu"])
        for offset, device, color in ((-.18, "cpu", "#708090"), (.18, "cuda", "#28638c")):
            ax.bar([i + offset for i in range(2)], [timings[device][case] for case in cases], .36, label=device, color=color)
        ax.set(xticks=[0, 1], xticklabels=cases, ylabel="Median seconds per option scoring", title="Same-adapter local scoring (3 repeats)")
        ax.legend()
        fig.savefig(root / "device-timing.png", dpi=160)
        plt.close(fig)


if __name__ == "__main__":
    main()
