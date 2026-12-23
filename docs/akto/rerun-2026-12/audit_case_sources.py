"""Count literal #289 ID overlaps in fixed, tracked archives. Do not infer verdicts."""
import argparse
import gzip
import hashlib
import json
import re
import subprocess
from pathlib import Path

from case_alignment import MANIFEST, development, require

BASE = "3a0f1c4c7dc65ada22fee9711139d392d90e9431"
ARTEX = "381ea95b9d108d74dbba8ca60d9dce449bbc9641"
SCOPES = ("docs/akto", "docs/research", "docs/results", "docs/dataset")
SUFFIXES = (".csv", ".json", ".jsonl", ".ndjson", ".gz")
EXCLUSIONS = ("issue289-development-v1/", "candidate", "raw/", "secret",
              "credential", "token", "har/", "private/")
ID = re.compile(rb"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])")


def archive(repo, cases, input_ids):
    def git(*args, data=None):
        return subprocess.run(["git", "-C", str(repo), *args], input=data,
                              stdout=subprocess.PIPE, check=True).stdout

    tree = git("ls-tree", "-r", "-z", BASE, "--", *SCOPES).decode().split("\0")
    files = {}
    for item in tree:
        if not item:
            continue
        meta, path = item.split("\t", 1)
        if path.endswith(SUFFIXES) and not any(x in path.lower() for x in EXCLUSIONS):
            files[path] = meta.split()[2]
    batch = "".join(oid + "\n" for oid in files.values()).encode()
    data = git("cat-file", "--batch", data=batch)
    offset = 0
    matches = []
    for path, oid in files.items():
        end = data.index(b"\n", offset)
        actual, kind, size = data[offset:end].decode().split()
        require(actual == oid and kind == "blob", "wrong archive object")
        raw = data[end + 1:end + 1 + int(size)]
        offset = end + 2 + int(size)
        if path.endswith(".gz"):
            raw = gzip.decompress(raw)
        hits = {i.decode().lower() for i in ID.findall(raw)} & input_ids
        if hits:
            matches.append({"path": path, "development": len(hits),
                            "scorable": len(hits & cases.keys())})

    reference = "docs/research/2026-12-04-artex-ground-truth/ground-truth-656.jsonl"
    truth = {json.loads(line)["request_id"] for line in git("show", BASE + ":" + reference).splitlines()}
    artex = {"truth_file": reference, "distinct_ids": len(truth),
             "development": len(truth & input_ids), "scorable": len(truth & cases.keys())}
    # The baseline checkout can exist without the separate #338 branch.
    found = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet",
                            ARTEX + "^{commit}"], stdout=subprocess.DEVNULL)
    if found.returncode == 0:
        filename = "docs/research/2026-12-13-artex-ml-features/scores.jsonl"
        rows = git("show", ARTEX + ":" + filename).splitlines()
        require({json.loads(line)["request_id"] for line in rows} == truth, "ARTEX ID set changed")
        artex.update(scores_commit=ARTEX, scores_file=filename, scores_rows=len(rows))
    return {"dataset_manifest_sha256": MANIFEST, "snapshot": BASE, "directories": SCOPES,
            "suffixes": SUFFIXES, "excluded_path_substrings": EXCLUSIONS,
            "inventory_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
            "files_checked": len(files), "literal_id_matches": matches, "artex": artex,
            "scope": "Literal 32-hex source IDs in selected files only; no implicit mapping or verdict."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases, ids = development(args.repo / "docs/dataset/issue289-development-v1")
    result = archive(args.repo, cases, ids)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(result, indent=2, sort_keys=True) + "\n").encode())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
