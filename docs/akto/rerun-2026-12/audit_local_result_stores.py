"""Count #289 evidence in the current local Akto and AP-EYE stores.

Read-only. Raw Mongo samples and PostgreSQL payloads are kept in memory. The
written report contains aggregate counts and no request IDs or credentials.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "dataset/issue289-development-v1"
SCORED = {"confirmed_exposure", "allowed_owner_read", "allowed_public_read",
          "allowed_owner_public_profile", "allowed_cross_user_public_profile", "blocked"}


def run(args):
    return subprocess.run(args, check=True, capture_output=True, encoding="utf-8").stdout


def records(path):
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def source_ids(dataset):
    inputs = list(records(dataset / "development-input.jsonl.gz"))
    truth = {row["request_id"]: row["truth_status"]
             for row in records(dataset / "development-truth.jsonl.gz")}
    if {row["request_id"] for row in inputs} != truth.keys():
        raise ValueError("development input and truth do not align")
    lanes = defaultdict(list)
    scored = set()
    for row in inputs:
        rid = row["request_id"]
        if row["method"] == "GET" and truth[rid] in SCORED:
            scored.add(rid)
            lanes[row["app"], row["api_id"]].append(rid)
    if len(scored) != 7929 or len(lanes) != 10 or any(len(lane) < 8 for lane in lanes.values()):
        raise ValueError("unexpected #289 scored GET dataset")
    batches = {rid for lane in lanes.values() for rid in lane[:8]}
    return {row["request_id"] for row in inputs}, scored, batches


def mongo_evidence(container):
    script = r'''
const database=db.getSiblingDB("1000000"),results=[],samples=[];
const resultDocs=database.testing_run_result.countDocuments({}),
      summaries=database.testing_run_result_summaries.countDocuments({}),
      sampleDocs=database.sample_data.countDocuments({});
let sampleCount=0;
const idFromHeaders=raw=>{
  const headers=JSON.parse(raw),key=Object.keys(headers).find(k=>k.toLowerCase()==="x-ap-eye-case-id");
  return key?headers[key]:null;
};
database.testing_run_result.find({},{testResults:1,testRunResultSummaryId:1}).forEach(result=>{
  for(const test of (result.testResults||[])){
    if(!test.message || !test.originalMessage)continue;
    try{
      const message=JSON.parse(test.originalMessage),id=idFromHeaders(message.requestHeaders);
      if(id)results.push([id,String(result.testRunResultSummaryId)]);
    }catch(error){}
  }
});
database.sample_data.find({},{_id:1,samples:1}).forEach(row=>{
  for(const raw of (row.samples||[])){
    sampleCount++;
    try{
      const message=JSON.parse(raw),id=idFromHeaders(message.requestHeaders);
      if(id)samples.push([id,row._id.apiCollectionId]);
    }catch(error){}
  }
});
print(JSON.stringify({resultDocs,summaries,sampleDocs,sampleCount,results,samples}));
'''
    return json.loads(run(["docker", "exec", container, "mongosh", "--quiet", "--eval", script]))


def postgres_evidence(container, dataset_ids):
    details = json.loads(run(["docker", "inspect", container]))[0]
    environment = dict(item.split("=", 1) for item in details["Config"]["Env"] if "=" in item)
    sql = "select kind||E'\\t'||payload::text from ops_records order by kind"
    output = run(["docker", "exec", container, "psql", "-U", environment["POSTGRES_USER"],
                  "-d", environment["POSTGRES_DB"], "-Atqc", sql])
    rows = [line.split("\t", 1) for line in output.splitlines()]
    if any(len(row) != 2 for row in rows):
        raise ValueError("unexpected ops_records output")
    return {"records": len(rows), "by_kind": dict(Counter(row[0] for row in rows)),
            "development_id_overlap_by_kind": {
                kind: sum(rid in payload for rid in dataset_ids) for kind, payload in rows}}


def attack_generation_evidence(output_root, dataset_ids, scored):
    paths = [path for folder in output_root.glob("issue289*")
             for path in folder.rglob("model-decisions.jsonl")]
    referenced = set()
    programs, assessments = Counter(), Counter()
    decision_rows = 0
    for path in paths:
        with path.open(encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                row = json.loads(line)
                decision_rows += 1
                programs[row.get("program")] += 1
                assessments[row.get("assessment")] += 1
                referenced.update(row.get("based_on_request_ids") or [])
    return {"files": len(paths), "decision_rows": decision_rows,
            "programs": dict(programs), "assessments": dict(assessments),
            "unique_referenced_ids": len(referenced),
            "development_reference_ids": len(referenced & dataset_ids),
            "scored_get_reference_ids": len(referenced & scored),
            "result_type": "attack-generation model decisions; not AP-EYE stage 1 or final verdicts"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--mongo-container", default="ap-eye-akto-wger-v1785-mongo-1")
    parser.add_argument("--postgres-container", default="ap-eye-service-postgres-1")
    parser.add_argument("--local-output-root", type=Path,
                        help="optional local outputs directory for #289 attack-generation runs")
    parser.add_argument("--output", type=Path,
                        default=HERE / "artifacts/local-result-store-audit.json")
    args = parser.parse_args()
    dataset_ids, scored, batch = source_ids(args.dataset)
    mongo = mongo_evidence(args.mongo_container)
    emitted = mongo["results"]
    samples = mongo["samples"]
    result_ids = {row[0] for row in emitted}
    sample_ids = {row[0] for row in samples}
    result_scored = result_ids & scored
    sample_scored = sample_ids & scored
    if (result_scored | sample_scored) - batch:
        raise ValueError("new scored IDs exist outside the archived eight batches")
    report = {
        "schema": "ap-eye.issue335.local-result-store-audit/1",
        "dataset_manifest_sha256": hashlib.sha256(
            (args.dataset / "manifest-v3.json").read_bytes()).hexdigest(),
        "scored_get_requests": len(scored),
        "archived_batch_unique_requests": len(batch),
        "scored_outside_archived_batches": len(scored - batch),
        "akto": {
            "testing_result_documents_all_projects": mongo["resultDocs"],
            "testing_result_summaries_all_projects": mongo["summaries"],
            "sample_documents_all_projects": mongo["sampleDocs"],
            "samples_all_projects": mongo["sampleCount"],
            "emitted_tests_with_case_id_all_projects": len(emitted),
            "unique_case_ids_all_projects": len(result_ids),
            "emitted_tests_on_scored_development": sum(row[0] in scored for row in emitted),
            "unique_scored_development_ids_with_emitted_test": len(result_scored),
            "summaries_with_scored_development_test": len({row[1] for row in emitted
                                                             if row[0] in scored}),
            "sample_records_with_case_id_all_projects": len(samples),
            "unique_sample_case_ids_all_projects": len(sample_ids),
            "sample_records_on_scored_development": sum(row[0] in scored for row in samples),
            "unique_scored_development_ids_in_samples": len(sample_scored),
            "collections_with_scored_development_samples": len({row[1] for row in samples
                                                                  if row[0] in scored}),
            "scored_development_ids_outside_archived_batches": len((result_scored | sample_scored) - batch),
            "batch_ids_without_sample": len(batch - sample_scored),
        },
        "ap_eye_postgres": postgres_evidence(args.postgres_container, dataset_ids),
    }
    if args.local_output_root:
        report["attack_generation"] = attack_generation_evidence(
            args.local_output_root, dataset_ids, scored)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"akto_scored_unique_emitted": len(result_scored),
                      "akto_scored_unique_samples": len(sample_scored),
                      "akto_scored_outside_archived_batches": report["akto"]["scored_development_ids_outside_archived_batches"],
                      "ap_eye_development_overlap": sum(report["ap_eye_postgres"]["development_id_overlap_by_kind"].values())},
                     sort_keys=True))


if __name__ == "__main__":
    main()
