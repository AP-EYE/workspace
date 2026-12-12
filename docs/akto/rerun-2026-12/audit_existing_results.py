"""Read selected saved-result artifacts; never invoke the experiments they describe."""
import argparse
import csv
import json
from pathlib import Path
from score import sha256, write_json


def request_ids(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "request_id" and isinstance(child, str):
                yield child
            yield from request_ids(child)
    elif isinstance(value, list):
        for child in value:
            yield from request_ids(child)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--artifacts", required=True, type=Path)
    args = parser.parse_args()
    repo, output = args.repo.resolve(), args.artifacts.resolve()
    with (output / "request-ledger.csv").open(encoding="utf-8", newline="") as stream:
        ids = {row["request_id"] for row in csv.DictReader(stream)}
    records = []
    for path in sorted((repo / "docs/akto").rglob("*.csv")):
        if "result" not in path.name.lower():
            continue
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields, rows = reader.fieldnames or [], list(reader)
        columns = [key for key in fields if key.lower() in {"request_id", "case_id", "id"}]
        seen = {str(row.get(key, "")) for row in rows for key in columns}
        records.append({"path": path.relative_to(repo).as_posix(), "sha256": sha256(path),
                        "rows": len(rows), "id_columns": columns,
                        "matching_development_ids": len(seen & ids)})
    path = repo / "docs/research/2026-12-05-ml-jev-llm-funnel/funnel.llm.partial.jsonl"
    found, count = set(), 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            count += 1
            found.update(request_ids(json.loads(line)))
    records.append({"path": path.relative_to(repo).as_posix(), "sha256": sha256(path),
                    "rows": count, "distinct_request_ids": len(found),
                    "matching_development_ids": len(found & ids)})
    path = repo / "src/ap_eye/analyzers/ml_assets/request_bola_multimodel_v1/metrics.json"
    metrics = json.loads(path.read_text(encoding="utf-8"))
    records.append({"path": path.relative_to(repo).as_posix(), "sha256": sha256(path),
                    "dataset": metrics["dataset"], "api_id": metrics["api_id"],
                    "request_verdicts_present": False, "full_pipeline_result": False,
                    "limitation": "Aggregate stage-1 benchmark for one API; not a complete four-app final-verdict export."})
    write_json(output / "existing-results-audit.json", {
        "repository_commit": args.commit,
        "scope": ["docs/akto/**/*result*.csv",
                  "docs/research/2026-12-05-ml-jev-llm-funnel/funnel.llm.partial.jsonl",
                  "src/ap_eye/analyzers/ml_assets/request_bola_multimodel_v1/metrics.json"],
        "artifacts": records,
        "limitation": "Scoped inventory, not an exhaustive search of private systems. IDs are compared only where present; no direct match does not rule out an external mapping."})
    print(json.dumps({"artifacts": len(records), "direct_id_matches":
                      sum(row.get("matching_development_ids", 0) for row in records)}))


if __name__ == "__main__":
    main()
