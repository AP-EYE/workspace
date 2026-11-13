"""Run pinned #138 consumer tests with this checkout's product code in an isolated copy.

No worktree, index, branch, live Worker or original measurement is modified.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REF = "899d35b16052d9e644c79f084caf22680eeffe62"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default=DEFAULT_REF)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output directory")
    ref = subprocess.check_output(["git", "rev-parse", "--verify", args.ref + "^{commit}"], cwd=ROOT, text=True).strip()
    files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", ref, "src/scopeweaver_lab"], cwd=ROOT, text=True).splitlines()
    files = [p for p in files if p.endswith((".py", ".lock.json"))]
    tests = ["src/ap_eye/tests/test_route_comparison.py", "src/ap_eye/tests/test_route_schedule.py"]
    files += ["src/route_comparison.py", *tests]
    hashes = {"consumer": {}, "product": {}}
    with tempfile.TemporaryDirectory(prefix="apeye154-consumer-") as directory:
        overlay = Path(directory)
        for name in files:
            data = subprocess.check_output(["git", "show", f"{ref}:{name}"], cwd=ROOT)
            target = overlay / (Path(name).name if name in tests else name.removeprefix("src/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            hashes["consumer"][name] = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
        for source in (ROOT / "src/ap_eye").rglob("*.py"):
            # Copy product modules, not this branch's tests or any local credentials/state.
            if "tests" in source.relative_to(ROOT / "src/ap_eye").parts:
                continue
            target = overlay / source.relative_to(ROOT / "src")
            target.parent.mkdir(parents=True, exist_ok=True)
            data = source.read_bytes()
            target.write_bytes(data)
            hashes["product"][source.relative_to(ROOT).as_posix()] = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "unittest", "test_route_comparison", "test_route_schedule", "-v"],
                                cwd=overlay, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    args.output.mkdir(parents=True)
    (args.output / "tests.txt").write_bytes(result.stdout.replace(b"\r\n", b"\n"))
    summary = {"consumer_ref": ref, "product_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
               "source_sha256_lf": hashes, "exit_code": result.returncode,
               "scope": "pinned route transport and schedule unit tests with current product; synthetic loopback target, no Docker/LLM/Worker execution"}
    (args.output / "compatibility.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(result.stdout.decode("utf-8"))
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
