"""Offline corpus CLI: python -m ap_eye.research.api_corpus build-fur --out DIR --key-file FILE"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import shutil
import urllib.request
import zipfile
import io
from pathlib import Path

from .pipeline import (SOURCE_HASHES, SOURCE_URLS, ATRDF_SHA256, ATRDF_URL,
                       ATRDF_VAL_SHA256, ATRDF_VAL_URL, RESTCOV_SHA256, RESTCOV_URL,
                       build_fur_corpus, build_atrdf_corpus, build_restcov_corpus)


def local_key(path: Path) -> bytes:
    """Create a local-only key and restrict its ACL; it must never enter the repository."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as output:
            output.write(secrets.token_bytes(32))
        if os.name == "nt":
            user = os.environ.get("USERNAME")
            if not user:
                raise RuntimeError("cannot identify local ACL owner")
            result = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)", "/grant:r", "SYSTEM:(F)"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            if result.returncode:
                path.unlink(missing_ok=True)
                raise RuntimeError("failed to restrict key file ACL")
        else:
            path.chmod(0o600)
    except FileExistsError:
        pass
    if path.is_symlink():
        raise ValueError("key file must not be a symlink")
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("invalid local key length")
    return key


def download_pinned() -> dict[str, bytes]:
    sources = {}
    for name, url in SOURCE_URLS.items():
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AP-EYE-Research"}), timeout=60) as response:
            content = response.read(24_000_001)
        if len(content) > 24_000_000 or hashlib.sha256(content).hexdigest() != SOURCE_HASHES[name]:
            raise ValueError("source size/hash mismatch: " + name)
        sources[name] = content
    return sources


def download_atrdf(*, validation: bool = False) -> list[dict]:
    url = ATRDF_VAL_URL if validation else ATRDF_URL
    expected = ATRDF_VAL_SHA256 if validation else ATRDF_SHA256
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AP-EYE-Research"}), timeout=60) as response:
            archive = response.read(2_000_001)
    except OSError:
        if not validation:
            raise
        # raw.githubusercontent.com has intermittently failed/truncated for this
        # specific validation file during development; fall back to the GitHub
        # Git Data API, pinned to the exact blob SHA of Datasets/dataset_1_val.7z
        # at ATRDF_COMMIT (verified: same blob the commit's tree actually lists).
        # The hash check right below still applies regardless of which path ran.
        blob_url = "https://api.github.com/repos/ArielCyber/Cisco_Ariel_Uni_API_security_challenge/git/blobs/7033e6cac3ec5edcd1f011320ccf082cb8f440b1"
        with urllib.request.urlopen(urllib.request.Request(blob_url, headers={"User-Agent": "AP-EYE-Research"}), timeout=60) as response:
            archive = base64.b64decode(json.load(response)["content"])
    if len(archive) > 2_000_000 or hashlib.sha256(archive).hexdigest() != expected:
        raise ValueError("ATRDF archive size/hash mismatch")
    exe = shutil.which("7z")
    if not exe:
        raise RuntimeError("7z extraction utility required")
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as folder:
        archive_file = Path(folder) / "pinned-source.7z"
        archive_file.write_bytes(archive)
        member = "dataset_1_val.json" if validation else "dataset_1_train.json"
        extracted = subprocess.run([exe, "x", "-so", str(archive_file), member],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    if len(extracted.stdout) > 30_000_000:
        raise ValueError("ATRDF unpacked source exceeds expected size")
    rows = json.loads(extracted.stdout)
    if not isinstance(rows, list):
        raise ValueError("ATRDF JSON must be an array")
    return rows


def download_restcov() -> tuple[list[tuple[str, str]], dict]:
    with urllib.request.urlopen(urllib.request.Request(RESTCOV_URL, headers={"User-Agent": "AP-EYE-Research"}), timeout=90) as response:
        archive = response.read(13_000_001)
    if len(archive) > 13_000_000 or hashlib.sha256(archive).hexdigest() != RESTCOV_SHA256:
        raise ValueError("RESTCov zip size/hash mismatch")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if sum(i.file_size for i in z.infolist()) > 20_000_000 or len(z.infolist()) > 400:
            raise ValueError("RESTCov zip unexpected expansion")
        specs = [i.filename for i in z.infolist() if i.filename.endswith("/examples/petstore/openapi.json")]
        if len(specs) != 1:
            raise ValueError("expected exactly one Petstore Swagger spec")
        prefix = specs[0].rsplit("/openapi.json", 1)[0]
        spec = json.loads(z.read(specs[0]))
        pairs = []
        for number in range(1, 141):
            texts = []
            for side in ("request", "response"):
                name = f"{prefix}/logs/{number}-{side}.txt"
                info = z.getinfo(name)
                if info.file_size > 100_000:
                    texts = []
                    break
                texts.append(z.read(info).decode("utf-8", errors="replace"))
            pairs.append((texts[0], texts[1]) if len(texts) == 2 else (None, None))
    return pairs, spec


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a labelled but non-redistributable research corpus")
    parser.add_argument("command", choices=["build-fur", "build-atrdf", "build-atrdf-val", "build-restcov"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    args = parser.parse_args()
    out, key_path = args.out.resolve(), args.key_file.resolve()
    if out == key_path or out in key_path.parents or key_path in out.parents:
        raise ValueError("key file and corpus output must be separate paths")
    if out.exists() and any(out.iterdir()):
        raise FileExistsError("output directory must be empty")
    if args.command == "build-fur":
        result = build_fur_corpus(download_pinned(), out, local_key(key_path))
    elif args.command == "build-restcov":
        pairs, spec = download_restcov()
        result = build_restcov_corpus(pairs, spec, out, local_key(key_path), source_digest=RESTCOV_SHA256)
    else:
        validation = args.command == "build-atrdf-val"
        result = build_atrdf_corpus(download_atrdf(validation=validation), out, local_key(key_path),
                                    source_digest=ATRDF_VAL_SHA256 if validation else ATRDF_SHA256,
                                    dataset_id="atrdf-1-val" if validation else "atrdf-1-train")
    print(json.dumps({"out": str(out), "sources": {k: {"rows": v["source_rows"], "retained": v["retained"],
                                                          "excluded": v["excluded"], "sha256": v["sha256"]}
                                                for k, v in result["sources"].items()}}, sort_keys=True))


if __name__ == "__main__":
    main()
