"""Run offline contract experiments and write a new, source-pinned result folder."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from ap_eye.evidence import interpret_response, serialize_evidence
from ap_eye.targets import parse_config
from .model import digest, guarded, load_cases, projected, verdict_record

ROOT = Path(__file__).resolve().parents[2]
BASE = "c0b991a3bf2a1f09c16f33349b82a34735ea7911"
DESIGN = "2b1b32f7828ff51f0e216d3f69f695ec5ee5d13f"
PRODUCT_FILES = ("src/ap_eye/evidence.py", "src/ap_eye/targets.py",
                 "src/ap_eye/verdict/read_bola.py", "src/ap_eye/scan.py")


def source_manifest() -> dict:
    sources = {}
    for name in PRODUCT_FILES:
        original = subprocess.check_output(["git", "show", f"{BASE}:{name}"], cwd=ROOT)
        current = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        if current != original.replace(b"\r\n", b"\n"):
            raise RuntimeError("Product source differs from pinned baseline: " + name)
        sources[name] = hashlib.sha256(current).hexdigest()
    return {"product_commit": BASE, "design_commit": DESIGN, "product_sha256_lf": sources,
            "fixture_sha256": hashlib.sha256(Path(__file__).with_name("cases.json").read_bytes()).hexdigest(),
            "prototype_sha256": hashlib.sha256(Path(__file__).with_name("model.py").read_bytes()).hexdigest(),
            "python": sys.version.split()[0]}


def config_dict() -> dict:
    data = json.loads((ROOT / "src/examples/memos-local.json").read_text(encoding="utf-8"))
    data["apis"] = [deepcopy(data["apis"][1])]
    data["apis"][0]["objects"] = [deepcopy(data["apis"][0]["objects"][0])]
    return data


def evidence_collisions() -> list[dict]:
    """Actual product extraction, synthetic inputs; compare discarded facts.

    This probes evidence rows, NOT the complete stored scan. Existing reports
    retain API and supplied access_policy separately. A linked immutable config
    can supply context; it need not be duplicated into every evidence row.
    """
    config = parse_config(config_dict())
    api = config.apis[0]
    account = config.account("bob")

    def publish(raw: dict, *, identity=account, mapping=api) -> dict:
        response = {"account": identity.name, "status": 200, "body": {"data": raw}, "error": None}
        return serialize_evidence(interpret_response(response, mapping, 6),
                                  account=identity, redact=lambda x: x)

    base = {"id": 6, "creatorId": 2, "visibility": "PRIVATE"}
    definitions = [
        ("E01", "공개 범위 값", {**base, "visibility": "PUBLIC"}, base),
        ("E02", "불리언 공개 범위", {**base, "is_public": False}, {**base, "is_public": True}),
        ("E03", "객체별 공유 대상", {**base, "shared_with": [1]}, {**base, "shared_with": [3]}),
        ("E04", "새 소유자 필드의 값", {**base, "authorId": 2}, {**base, "authorId": 7}),
        ("E05", "새 공개 범위 필드의 값", {**base, "access": {"visibility": "PUBLIC"}},
         {**base, "access": {"visibility": "PRIVATE"}}),
    ]
    rows = []
    for case_id, title, left, right in definitions:
        a, b = publish(left), publish(right)
        # Demonstrate that adding the old visibility scalar alone still cannot
        # recover a newly referenced field, object sharing, or a new mapping.
        extended_a = {**a, "visibility": left["visibility"]}
        extended_b = {**b, "visibility": right["visibility"]}
        row = {"id": case_id, "title": title, "inputs_differ": left != right,
               "current_rows_equal": a == b, "row": a,
               "plus_old_visibility_rows_equal": extended_a == extended_b}
        if case_id == "E04":
            changed_api = replace(api, owner_pointer="/authorId")
            row["reextract_with_new_mapping"] = [publish(left, mapping=changed_api)["owner"],
                                                 publish(right, mapping=changed_api)["owner"]]
        rows.append(row)
    changed_account = replace(account, principal="9")
    rows.append({"id": "E06", "title": "동일 별칭의 다른 principal", "inputs_differ": True,
                 "current_rows_equal": publish(base) == publish(base, identity=changed_account),
                 "row": publish(base), "plus_old_visibility_rows_equal": True,
                 "principal_pair": [account.principal, changed_account.principal]})
    return rows


def parser_checks() -> list[dict]:
    variants = []
    response_field = config_dict()
    response_field["apis"][0]["response"]["visibility"] = "/visibility"
    variants.append(("visibility_mapping", response_field))
    exception = config_dict()
    exception["apis"][0]["objects"][0]["policy"]["admin_exception"] = "unknown"
    variants.append(("unknown_exception_metadata", exception))
    version = config_dict()
    version["version"] = 2
    variants.append(("config_v2", version))
    results = []
    for name, data in variants:
        try:
            parse_config(data)
        except ValueError as error:
            results.append({"name": name, "rejected": True, "reason": str(error)})
        else:
            results.append({"name": name, "rejected": False})
    return results


def run() -> dict:
    manifest = source_manifest()
    fixture, cases = load_cases()
    rows = []
    network_attempts = []

    def deny_network(*args, **kwargs):
        network_attempts.append("socket")
        raise AssertionError("This experiment must not open network sockets")

    with patch("socket.socket", side_effect=deny_network):
        for case in cases:
            before = deepcopy(case)
            spec = case["spec"]
            # current_judge_after_projection is an adapter experiment, not the
            # current product accepting proposed config fields (it rejects them).
            old = projected(case, new_denial_rule=False)
            document = projected(case)
            candidate = guarded(case)
            rows.append({"id": spec["id"], "group": spec["group"], "title": spec["title"],
                         "expected": spec["expected"], "expected_action": spec["action"],
                         "current_judge_after_projection": old, "document_projection": document,
                         "guarded_prototype": candidate,
                         "prototype_matches": candidate["verdict"] == spec["expected"]
                             and candidate["action"] == spec["action"],
                         "input_unchanged": case == before})
        collisions = evidence_collisions()
        parser = parser_checks()
        old_case = deepcopy(cases[0])
        new_case = next(c for c in cases if c["spec"]["id"] == "R01")
        old_record = verdict_record(old_case, guarded(old_case))
        snapshot = deepcopy(old_record)
        new_record = verdict_record(new_case, guarded(new_case))
        records = [old_record, new_record]
        history = {"records": records, "old_record_unchanged": old_record == snapshot,
                   "same_evidence": old_record["evidence_digest"] == new_record["evidence_digest"],
                   "different_policy_version": old_record["policy_version"] != new_record["policy_version"],
                   "different_policy_digest": old_record["policy_digest"] != new_record["policy_digest"],
                   "historical_only": old_record["as_of"] == new_record["as_of"]}
    groups = {}
    for group in sorted({row["group"] for row in rows}):
        selected = [row for row in rows if row["group"] == group]
        groups[group] = {"cases": len(selected),
            "document_verdict_matches": sum(row["document_projection"]["verdict"] == row["expected"] for row in selected),
            "document_verdict_and_action_matches": sum(row["document_projection"]["verdict"] == row["expected"] and
                row["document_projection"]["action"] == row["expected_action"] for row in selected),
            "prototype_matches": sum(row["prototype_matches"] for row in selected)}
    return {"manifest": manifest, "created_at": datetime.now(timezone.utc).isoformat(),
            "method": "Synthetic offline contract experiment; no model or live target calls; not an accuracy benchmark",
            "matrix": rows, "groups": groups, "prototype_verdict_counts": dict(Counter(
                row["guarded_prototype"]["verdict"] for row in rows)),
            "evidence_collisions": collisions, "current_parser_checks": parser,
            "in_memory_history_check": history, "network_attempts": network_attempts,
            "success": all(r["prototype_matches"] and r["input_unchanged"] for r in rows)
                and all(r["inputs_differ"] and r["current_rows_equal"] for r in collisions)
                and all(r["rejected"] for r in parser)
                and all(history[key] for key in ("old_record_unchanged", "same_evidence",
                    "different_policy_version", "different_policy_digest", "historical_only"))
                and not network_attempts}


def markdown(result: dict) -> str:
    lines = ["# 정책 계약 반례 실행 결과", "", "합성 계약 시험이다. 제품 기능·탐지율·모델 성능 검증이 아니다.", "",
             "| 사례 | 조건 | 기대 | 문서 해석 | 실험용 검증 추가 | 후속 행동 |",
             "|---|---|---|---|---|---|"]
    for row in result["matrix"]:
        lines.append(f"| {row['id']} | {row['title']} | {row['expected']} | {row['document_projection']['verdict']} | "
                     f"{row['guarded_prototype']['verdict']} | {row['guarded_prototype']['action']} |")
    lines += ["", "`review_policy`: 사람의 정책 확인/범위 수정. `rescan`: 필요한 근거를 추가 확보한 뒤 재평가.",
              "`historical_verdict`: 저장된 근거 수집 시점에 한정한 판정. 현재 상태 보장이 아니다.", "",
              "전체 입력·사유·비교값·소스 해시는 results.json 및 cases.json을 확인한다.", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory; existing paths refused")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists; choose a new directory to preserve previous results")
    result = run()
    args.output.mkdir(parents=True)
    (args.output / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output / "cases.md").write_text(markdown(result), encoding="utf-8")
    print(json.dumps({"success": result["success"], "cases": len(result["matrix"]),
                      "groups": result["groups"], "verdicts": result["prototype_verdict_counts"],
                      "evidence_collisions": len(result["evidence_collisions"]),
                      "network_attempts": result["network_attempts"]}, ensure_ascii=False))
    raise SystemExit(0 if result["success"] else 1)


if __name__ == "__main__":
    main()
