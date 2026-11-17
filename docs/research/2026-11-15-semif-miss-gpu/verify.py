"""Validate saved evidence relationships without model calls or a GPU requirement."""
import hashlib
import json
from pathlib import Path


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def main():
    root = Path(__file__).resolve().parent
    repo = root.parents[2]
    source = root / "evidence/cpu-probes/results.jsonl"
    originals = {r["case_id"]: r for r in read(source) if r["variant"] == "original"}
    assert len(read(source)) == 22
    assert originals["large-response"]["review_at_005"] is False
    manifests = {}
    for device in ("cpu", "cuda"):
        folder = root / f"evidence/{device}-benchmark"
        manifest = json.loads((folder / "manifest.json").read_text())
        manifests[device] = manifest
        assert manifest["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        assert manifest["model"]["n_gpu_layers_requested"] == (-1 if device == "cuda" else 0)
        assert manifest["model"]["gguf"] == manifests["cpu"]["model"]["gguf"]
        assert manifest["scorer_sha256"] == hashlib.sha256((repo / "src/ap_eye/screening/gguf_scorer.py").read_bytes()).hexdigest()
        rows = read(folder / "results.jsonl")
        assert len(rows) == 6
        assert {(r["case_id"], r["repeat"]) for r in rows} == {(name, i) for name in originals for i in range(3)}
        for row in rows:
            assert row["result"]["prompt_sha256"] == originals[row["case_id"]]["result"]["prompt_sha256"]
            assert row["decision"] == "normal"  # Argmax option, separate from the review gate.
            expected_review = device == "cuda" or row["case_id"] == "usual"
            assert row["review_at_005"] == expected_review
            assert row["result"]["total_seconds"] > 0
    assert "offloaded 37/37 layers to GPU" in (root / "evidence/cuda-benchmark.log").read_text()
    cuda = manifests["cuda"]
    used = lambda key: int(cuda[key]["gpu"].split(",")[-2])
    assert used("after_load") > used("before_load") + 2000
    assert used("after_close") < used("after_load") - 2000
    guards = {r["case_id"]: r for r in read(root / "evidence/cuda-guard/results.jsonl")}
    for case in guards.values():
        assert case["frame"]["feature_version"] == "screening-features/1"
        assert case["handoff_without_backend"]["judgment"]["verdict"] == "보류"
    assert len(guards["missing-response"]["actual_scorings"]) == 0
    assert guards["missing-response"]["first_stage"]["status"] == "unavailable"
    assert guards["usual"]["first_stage"]["decision"] == "normal"
    peak = guards["single-peak-300s"]
    assert len(peak["actual_scorings"]) == 1
    assert peak["frame"]["window_seconds"] == 300
    assert peak["first_stage"]["detail"]["model_result"]["decision"] == "normal"
    assert peak["first_stage"]["detail"]["numeric_guard_triggered"] is True
    assert peak["first_stage"]["decision"] == "suspect"
    sources = [repo / "src/ap_eye/screening" / name for name in ("analyzers.py", "features.py", "gguf_scorer.py")]
    result = {"status": "passed", "prompt_probe_rows": 22, "device_measured_rows": 12,
              "fresh_guard_actual_calls": sum(len(r["actual_scorings"]) for r in guards.values()),
              "post_run_source_sha256": {str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
              "scope": "saved evidence consistency, no inference or independent attack labels"}
    (root / "verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
