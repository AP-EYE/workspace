"""Prepare a pinned, data-only model volume. Inference never needs Internet access."""

import argparse
import hashlib
import json
import re
import secrets
import subprocess
import urllib.request
from pathlib import Path

from .lab import Docker


MODEL_LABEL = "ap-eye.scopeweaver-model-sha256"


def model_lock():
    value = json.loads(Path(__file__).with_name("worker.lock.json").read_text(encoding="utf-8"))
    if value["version"] != 1 or value["platform"] != "linux/amd64":
        raise ValueError("Unsupported model lock")
    if not re.fullmatch(r"ghcr.io/ggml-org/llama.cpp@sha256:[a-f0-9]{64}", value["server"]["image"]):
        raise ValueError("Immutable inference image required")
    if not re.fullmatch(r"[a-f0-9]{64}", value["weights"]["sha256"]):
        raise ValueError("Immutable model weights required")
    return value


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download_model(path, pin):
    path = path.resolve()
    if path.exists():
        if path.stat().st_size != pin["bytes"] or digest_file(path) != pin["sha256"]:
            raise ValueError("Existing model does not match the lock; it was not overwritten")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    digest, size = hashlib.sha256(), 0
    with urllib.request.urlopen(pin["url"], timeout=60) as source, partial.open("wb") as out:
        while chunk := source.read(8 * 1024 * 1024):
            size += len(chunk)
            if size > pin["bytes"]:
                raise ValueError("Oversized model download")
            digest.update(chunk)
            out.write(chunk)
    if size != pin["bytes"] or digest.hexdigest() != pin["sha256"]:
        raise ValueError("Model download digest mismatch")
    partial.replace(path)


def prepare(docker, path):
    from .policy import load_lock
    pin = model_lock()
    image = pin["server"]["image"]
    metadata = json.loads(docker.text("image", "inspect", image))[0]
    if image not in metadata.get("RepoDigests", []) or metadata["Architecture"] != "amd64":
        raise ValueError("Pinned inference image is not prepared")
    weights = pin["weights"]
    volume = "ape106-model-" + weights["sha256"][:16]
    existing = docker.run("volume", "inspect", volume, check=False)
    if existing.returncode == 0:
        if json.loads(existing.stdout)[0].get("Labels", {}).get(MODEL_LABEL) != weights["sha256"]:
            raise ValueError("Model cache ownership mismatch")
    else:
        docker.run("volume", "create", "--label", f"{MODEL_LABEL}={weights['sha256']}", volume)
    name = "ape106-model-loader-" + secrets.token_hex(6)
    docker.run("run", "-d", "--pull=never", "--name", name, "--label", f"{MODEL_LABEL}={weights['sha256']}",
               "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", "0:0", "--memory", "128m", "--pids-limit", "32",
               "--mount", f"type=volume,src={volume},dst=/models", load_lock()["images"]["python"],
               "python", "-c", "import time; time.sleep(900)")
    try:
        check = ("import hashlib,pathlib; p=pathlib.Path('/models/model.gguf'); "
                 "print(hashlib.file_digest(p.open('rb'),'sha256').hexdigest() if p.exists() else 'missing')")
        actual = docker.execute(name, check, root=True).stdout.decode().strip()
        if actual == weights["sha256"]:
            return volume
        if actual != "missing":
            raise ValueError("Prepared model volume failed integrity verification")
        download_model(path, weights)
        upload = ("import hashlib,pathlib,sys; p=pathlib.Path('/models/model.partial'); d=hashlib.sha256(); n=0\n"
                  "with p.open('wb') as f:\n"
                  " while b:=sys.stdin.buffer.read(8388608):\n  f.write(b); d.update(b); n+=len(b)\n"
                  f"assert n=={weights['bytes']} and d.hexdigest()=={weights['sha256']!r}\n"
                  "p.chmod(0o444); p.replace('/models/model.gguf'); print('model-volume-verified')")
        command = list(docker.command)
        if command[0] == "wsl.exe":
            command[5] = "600"
        with path.open("rb") as source:
            result = subprocess.run(command + ["exec", "-i", "--user", "0", name, "python", "-c", upload],
                                    stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=610)
        if result.returncode or result.stdout.strip() != b"model-volume-verified":
            raise RuntimeError("Pinned model volume upload failed")
        return volume
    finally:
        docker.run("rm", "-f", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=Path(".runtime/models/qwen3-4b-instruct-2507-q4_k_m.gguf"))
    parser.add_argument("--docker-wsl", action="store_true")
    args = parser.parse_args()
    print(prepare(Docker(args.docker_wsl), args.file), flush=True)


if __name__ == "__main__":
    main()
