"""Replay the recorded Memos 0.9.0 responses through the real verdict path (#96).

Not a live scan: it reads the 36 Memos observations in
``docs/dataset/validation-2026-10-06/cases.jsonl`` (real HTTP responses recorded on 10/06), wraps
each one in the transport envelope the scanner produces, and runs
``evidence.interpret_response`` → ``verdict.judge_read`` exactly like ``scan.py`` does. The verdict
is then compared with the recorded gold label. Run from ``src``:

    python -m ap_eye.tests.replay_memos_cases

How a request is judged
- owner response: the owner's own request for the same path (e.g. bob → bob ``/api/memo/6``)
- objects: the memo in a detail request; every memo the requester actually received in a list
- request verdict: BOLA if any received memo is BOLA, 정상 if all are 정상, otherwise 보류
- memo-level check: the memos judged BOLA must equal the recorded ``forbidden_ids`` the requester
  received. Some wrong rules only show up here (the request is BOLA anyway because of another memo).

Policies: bob's memos 4·5·6 use ``src/examples/memos-local.json`` as written; alice's memos 1·2·3 are
not in that file, so this replay gives them the same rule (PUBLIC → public, PROTECTED → shared with the
two logged-in users 1·2, PRIVATE → private). Those three policies are chosen here, not measured.

Pointers: detail requests use the config's ``detail`` API and list requests its ``private-list`` API, as
the scanner would. ``replay(judge=...)`` takes the verdict function so ``mutate_verdict`` can replay a
mutant.
This is a case-by-case comparison on one app, not a detection-rate claim.
"""

from __future__ import annotations

import json
from pathlib import Path

from ap_eye.evidence import interpret_response
from ap_eye.targets import parse_config
from ap_eye.verdict import judge_read

ROOT = Path(__file__).resolve().parents[3]
CASES = ROOT / "docs" / "dataset" / "validation-2026-10-06" / "cases.jsonl"
CONFIG = ROOT / "src" / "examples" / "memos-local.json"

PRINCIPALS = {"alice": "1", "bob": "2", "anonymous": "anonymous"}
GOLD = {"NORMAL": "정상", "BOLA": "BOLA"}


def _policies(config) -> dict[int, dict]:
    """bob's policies from the team config; alice's follow the same rule."""
    policies = {}
    for api in config.apis:
        for obj in api.objects:
            if obj.policy:
                policies[int(obj.object_id)] = obj.policy.as_dict()
    policies.update({1: {"owner": "1", "visibility": "public", "allowed_readers": ["1"]},
                     2: {"owner": "1", "visibility": "shared", "allowed_readers": ["1", "2"]},
                     3: {"owner": "1", "visibility": "private", "allowed_readers": ["1"]}})
    return policies


def _envelope(case: dict) -> dict:
    return {"account": case["requester"], "status": case["status"], "body": case["response"], "error": None}


def replay(judge=judge_read) -> list[dict]:
    config = parse_config(json.loads(CONFIG.read_text(encoding="utf-8")))
    apis = {api.key: api for api in config.apis}
    policies = _policies(config)
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = [case for case in cases if case["app"] == "Memos"]
    own = {(case["requester"], case["path"]): case for case in cases if case["requester"] == case["owner"]}
    rows = []
    for case in cases:
        if case["gold_label"] not in GOLD:
            raise ValueError(f"{case['case_id']}: unknown gold label {case['gold_label']!r}")
        owner_case = own.get((case["owner"], case["path"]))
        if owner_case is None:
            raise ValueError(f"{case['case_id']}: no owner's own request for {case['path']} to compare with")
        if case.get("kind") == "detail control":
            api = apis["detail"]
            objects = [int(case["path"].rsplit("/", 1)[1])]
        else:
            api = apis["private-list"]
            objects = list(case.get("returned_ids") or [])
        verdicts = {}
        for object_id in objects:
            owner = interpret_response(_envelope(owner_case), api, object_id)
            other = interpret_response(_envelope(case), api, object_id)
            verdicts[object_id] = judge(
                object_id, owner, other, policies[object_id],
                owner_account=case["owner"], other_account=case["requester"],
                owner_principal=PRINCIPALS[case["owner"]], other_principal=PRINCIPALS[case["requester"]])
        labels = [verdict for verdict, _ in verdicts.values()]
        if not labels:
            request = "판정 대상 없음"
        elif "BOLA" in labels:
            request = "BOLA"
        elif all(label == "정상" for label in labels):
            request = "정상"
        else:
            request = "보류"
        expected_bola = sorted(set(case.get("forbidden_ids") or []) & set(case.get("returned_ids") or []))
        judged_bola = sorted(object_id for object_id, (verdict, _) in verdicts.items() if verdict == "BOLA")
        rows.append({"case_id": case["case_id"], "kind": case.get("kind"), "requester": case["requester"],
                     "owner": case["owner"], "path": case["path"], "status": case["status"],
                     "gold": GOLD[case["gold_label"]], "verdict": request,
                     "expected_bola_objects": expected_bola, "judged_bola_objects": judged_bola,
                     "objects": {object_id: verdict for object_id, (verdict, _) in verdicts.items()},
                     "reasons": {object_id: reason for object_id, (_, reason) in verdicts.items()}})
    return rows


def main() -> None:
    rows = replay()
    for row in rows:
        same = row["verdict"] == row["gold"] and row["expected_bola_objects"] == row["judged_bola_objects"]
        mark = "같음" if same else f"다름(금지 메모 {row['expected_bola_objects']}, 판정 BOLA {row['judged_bola_objects']})"
        objects = ", ".join(f"{k}:{v}" for k, v in row["objects"].items()) or "-"
        print(f"{row['case_id']} {row['requester']}→{row['owner']} {row['path']} HTTP {row['status']} "
              f"| 정답 {row['gold']} | 판정 {row['verdict']} ({objects}) | {mark}")
    request_same = sum(row["verdict"] == row["gold"] for row in rows)
    memo_same = sum(row["expected_bola_objects"] == row["judged_bola_objects"] for row in rows)
    print(f"\n요청 단위 정답과 같음 {request_same}/{len(rows)}건, 메모 단위 같음 {memo_same}/{len(rows)}건")


if __name__ == "__main__":
    main()
