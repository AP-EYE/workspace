"""Same-prompt CPU/CUDA score comparison; explicit offload, no generated answer text."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from ap_eye.screening.gguf_scorer import GGUFScorer


def gpu_state():
    result = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,utilization.gpu",
                             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
    return {"returncode": result.returncode, "gpu": result.stdout.strip()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="saved miss-probe results.jsonl")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gguf", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--vendor-src", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 10:
        parser.error("repeats must be 1..10")
    sys.path.insert(0, str(args.vendor_src.resolve()))
    os.environ["HF_HUB_OFFLINE"] = "1"
    originals = [json.loads(line) for line in args.input.read_text().splitlines()]
    originals = [row for row in originals if row["variant"] == "original"]
    if len(originals) != 2:
        raise ValueError("expected original normal and response-size prompts")
    args.output.mkdir(parents=True, exist_ok=False)
    metadata = {"device": args.device, "python": platform.python_version(), "before_load": gpu_state(),
                "input_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
                "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "scorer_sha256": hashlib.sha256(Path(sys.modules[GGUFScorer.__module__].__file__).read_bytes()).hexdigest(),
                "repeats": args.repeats, "warmup_rows": 1, "results": "local uncalibrated option scores"}
    with GGUFScorer(args.gguf, args.tokenizer, args.revision, device=args.device, context_tokens=2048) as scorer:
        metadata["after_load"] = gpu_state()
        scorer(originals[0]["row"])  # Same unmeasured warm-up before both devices.
        metadata["after_warmup"] = gpu_state()
        metadata["model"] = scorer.metadata
        with (args.output / "results.jsonl").open("w", encoding="utf-8") as output:
            for repeat in range(args.repeats):
                for source in originals:
                    result = scorer(source["row"])
                    if result["prompt_sha256"] != source["result"]["prompt_sha256"]:
                        raise ValueError("prompt hash changed across backends")
                    probabilities = dict(zip(result["option_ids"], result["probabilities"]))
                    record = {"case_id": source["case_id"], "repeat": repeat, "result": result,
                              "decision": max(probabilities, key=probabilities.get),
                              "review_at_005": 1 - probabilities["normal"] > .05}
                    output.write(json.dumps(record) + "\n")
                    output.flush()
                    print(args.device, repeat, source["case_id"], record["decision"], result["total_seconds"], flush=True)
        metadata["after_inference"] = gpu_state()
    metadata["after_close"] = gpu_state()
    (args.output / "manifest.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
