"""Verify saved Akto auth-swap alerts against the local test-app identities.

Reads MongoDB and the two test-app containers. No HTTP requests are sent. Raw
tokens, response bodies, and signing material remain in memory; output is an
aggregate without case IDs or secrets. Requires Docker and cryptography.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "dataset/issue289-development-v1"


def command_json(args):
    result = subprocess.run(args, capture_output=True, check=True)
    return json.loads(result.stdout)


def b64url(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def signing_keys(crapi_container, vulnshop_container):
    env = command_json(["docker", "inspect", vulnshop_container])[0]["Config"]["Env"]
    variables = dict(item.split("=", 1) for item in env if "=" in item)
    secret = variables["JWT_SECRET"].encode()
    jwks = command_json(["docker", "exec", crapi_container, "cat", "/app/keys/jwks.json"])
    if len(jwks["keys"]) != 1 or jwks["keys"][0]["alg"] != "RS256":
        raise ValueError("unexpected crAPI public key set")
    jwk = jwks["keys"][0]
    n = int.from_bytes(b64url(jwk["n"]), "big")
    e = int.from_bytes(b64url(jwk["e"]), "big")
    public = rsa.RSAPublicNumbers(e, n).public_key()
    public_fingerprint = hashlib.sha256((jwk["n"] + "." + jwk["e"]).encode()).hexdigest()
    return secret, public, public_fingerprint


def verified_subject(authorization, app, secret, public):
    scheme, token = authorization.split(" ", 1)
    if scheme.lower() != "bearer":
        raise ValueError("unexpected authorization scheme")
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("unexpected JWT structure")
    header, claims = json.loads(b64url(parts[0])), json.loads(b64url(parts[1]))
    signed, signature = (parts[0] + "." + parts[1]).encode(), b64url(parts[2])
    if app == "crapi":
        if header.get("alg") != "RS256":
            raise ValueError("unexpected crAPI signing algorithm")
        public.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
        return claims["sub"]
    if app == "vulnshop":
        if header.get("alg") != "HS256":
            raise ValueError("unexpected VulnShop signing algorithm")
        if not hmac.compare_digest(signature, hmac.digest(secret, signed, "sha256")):
            raise InvalidSignature()
        return claims["userId"]
    raise ValueError("unexpected protected application")


def read_alerts(mongo_container, summary_ids):
    if not summary_ids or any(len(value) != 24 or
                              any(char not in "0123456789abcdef" for char in value)
                              for value in summary_ids):
        raise ValueError("invalid Akto summary ID")
    script = r'''
const database=db.getSiblingDB("1000000"), wanted=new Set(SUMMARIES), output=[];
database.testing_run_result.find({testSubType:"REPLACE_AUTH_TOKEN"},
  {testRunResultSummaryId:1,testResults:1}).forEach(result=>{
  if(!wanted.has(String(result.testRunResultSummaryId)))return;
  for(const test of (result.testResults||[])){
    if(!test.vulnerable || !test.originalMessage || !test.message)continue;
    const source=JSON.parse(test.originalMessage),probe=JSON.parse(test.message);
    const oldHeaders=JSON.parse(source.requestHeaders),
          newHeaders=JSON.parse(probe.request.headers);
    const get=(headers,key)=>Object.keys(headers).find(k=>k.toLowerCase()===key);
    const idKey=get(oldHeaders,"x-ap-eye-case-id"),
          appKey=get(newHeaders,"x-ap-eye-app"),
          oldAuthKey=get(oldHeaders,"authorization"),
          newAuthKey=get(newHeaders,"authorization");
    if(!idKey)continue;
    output.push({id:oldHeaders[idKey],app:newHeaders[appKey],
      oldAuth:oldHeaders[oldAuthKey],newAuth:newHeaders[newAuthKey],
      sourceMethod:source.method,probeMethod:probe.request.method,
      sourceUrl:source.path,probeUrl:probe.request.url,
      sourceStatus:source.statusCode,probeStatus:probe.response.statusCode,
      sourceBody:source.responsePayload,probeBody:probe.response.body});
  }
});
print(JSON.stringify(output));
'''
    return command_json(["docker", "exec", mongo_container, "mongosh", "--quiet", "--eval",
                         "const SUMMARIES=" + json.dumps(summary_ids) + ";" + script])


def jsonl_gz(path):
    import gzip
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def response_owner(app, response):
    if app == "crapi":
        return response.get("email")
    entity = response.get("order") or response.get("user") or {}
    return entity.get("user_id", entity.get("id"))


def classify(rows, inputs, truth, policy, secret, public):
    if len(rows) != 28 or len({row["id"] for row in rows}) != 28:
        raise ValueError("saved alert count or source IDs changed")
    outcomes, by_app, by_api, by_truth = Counter(), Counter(), Counter(), Counter()
    for row in rows:
        case_id, app = row["id"], row["app"]
        case = inputs[case_id]
        label = truth[case_id]["truth_status"]
        if case["app"] != app or case["method"] != "GET":
            raise ValueError("source ID, app or method mismatch")
        if row["sourceMethod"] != case["method"] or row["probeMethod"] != case["method"]:
            raise ValueError("probe method changed")
        source_url, probe_url = urlsplit(row["sourceUrl"]), urlsplit(row["probeUrl"])
        if (source_url.netloc, source_url.path, source_url.query) != (
                probe_url.netloc, probe_url.path, probe_url.query):
            raise ValueError("probe target or query changed")
        if int(row["sourceStatus"]) != 200 or int(row["probeStatus"]) != 200:
            raise ValueError("source or probe did not return HTTP 200")
        if row["newAuth"] == row["oldAuth"]:
            raise ValueError("authorization did not change")
        source, probe = json.loads(row["sourceBody"]), json.loads(row["probeBody"])
        if source != probe:
            raise ValueError("probe did not return the original object")
        owner_only = policy[app]["owners"][case["api_id"]]["owner_only"]
        if owner_only:
            if app not in ("crapi", "vulnshop"):
                raise ValueError("unexpected protected alert endpoint")
            if label not in ("allowed_owner_read", "confirmed_exposure"):
                raise ValueError("unexpected original truth on protected endpoint")
            owner = response_owner(app, probe)
            subject = verified_subject(row["newAuth"], app, secret, public)
            if owner is None or str(owner) == str(subject):
                raise ValueError("probe owner or authenticated subject mismatch")
            outcomes["confirmed_probe_bola"] += 1
            by_app[app] += 1
        else:
            if app != "dvapi" or case["api_id"] != "GET /api/user/{username}" or label not in (
                    "allowed_owner_public_profile", "allowed_cross_user_public_profile"):
                raise ValueError("unexpected public-profile alert")
            outcomes["false_alert_public_profile"] += 1
        by_truth[label] += 1
        by_api[app + " " + case["api_id"]] += 1
    if outcomes != {"confirmed_probe_bola": 21, "false_alert_public_profile": 7}:
        raise ValueError("saved alert classification changed")
    return outcomes, by_app, by_api, by_truth


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--summary", type=Path, default=HERE / "akto-batch-summary.json")
    parser.add_argument("--mongo-container", default="ap-eye-akto-wger-v1785-mongo-1")
    parser.add_argument("--crapi-container", default="crapi-identity")
    parser.add_argument("--vulnshop-container", default="ap-eye-dataset214-vulnshop-1")
    parser.add_argument("--output", type=Path, default=HERE / "artifacts/probe-role-evidence.json")
    args = parser.parse_args()
    summary = json.loads(args.summary.read_bytes())
    actual_manifest = hashlib.sha256((args.dataset / "manifest-v3.json").read_bytes()).hexdigest()
    if summary["dataset_manifest_sha256"] != actual_manifest:
        raise ValueError("dataset manifest does not match saved Akto run")
    summary_ids = [row["baseline_summary_id"] for row in summary["runs"]]
    if len(summary_ids) != 7 or len(set(summary_ids)) != 7:
        raise ValueError("unexpected number of baseline runs")
    inputs = {row["request_id"]: row for row in jsonl_gz(args.dataset / "development-input.jsonl.gz")}
    truth = {row["request_id"]: row for row in jsonl_gz(args.dataset / "development-truth.jsonl.gz")}
    if inputs.keys() != truth.keys():
        raise ValueError("dataset request IDs differ")
    policy = json.loads((args.dataset / "policy-observation-config.json").read_bytes())
    secret, public, public_fingerprint = signing_keys(args.crapi_container, args.vulnshop_container)
    rows = read_alerts(args.mongo_container, summary_ids)
    outcomes, by_app, by_api, by_truth = classify(rows, inputs, truth, policy, secret, public)
    report = {
        "schema": "ap-eye.issue335.probe-role-evidence/1",
        "dataset_manifest_sha256": actual_manifest,
        "scope": "seven saved nonrandom baseline batches; REPLACE_AUTH_TOKEN alerts",
        "alerts_reviewed": len(rows),
        "confirmed_probe_bola": outcomes["confirmed_probe_bola"],
        "false_alert_public_profile": outcomes["false_alert_public_profile"],
        "protected_by_app": dict(by_app),
        "alerts_by_api": dict(by_api),
        "original_request_truth_of_alerts": dict(by_truth),
        "protected_token_signatures_verified": outcomes["confirmed_probe_bola"],
        "protected_subject_differs_from_response_owner": outcomes["confirmed_probe_bola"],
        "same_json_and_http_200": len(rows),
        "same_method_target_query": len(rows),
        "crapi_public_jwk_sha256": public_fingerprint,
        "probe_alert_precision": outcomes["confirmed_probe_bola"] / len(rows),
        "probe_recall": None,
        "original_request_metrics": None,
        "paired_ap_eye_performance": None,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("alerts_reviewed", "confirmed_probe_bola",
          "false_alert_public_profile", "probe_alert_precision")}, sort_keys=True))


if __name__ == "__main__":
    main()
