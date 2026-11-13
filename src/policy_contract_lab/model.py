"""Executable *interpretations* of a document and proposed guards, not product code.

The projection implements #149 section 3's conversion and section 4's changed
denial rule. It cannot stand in for an unimplemented PR. The guarded variant is
a deliberately narrow, offline contract prototype; its metadata is synthetic.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from ap_eye.verdict import judge_read


CONTEXT_KEYS = ("target", "target_revision", "api_id", "view", "object_type", "object_id",
                "principals", "roles", "mapping", "extractor_version")
POLICY_SCOPE_KEYS = {"api_id", "view", "object_type", "object_id"}


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def seal(evidence: dict) -> None:
    evidence["digest"] = digest({k: v for k, v in evidence.items() if k != "digest"})


def merge(base: dict, changes: dict) -> dict:
    result = deepcopy(base)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def load_cases() -> tuple[dict, list[dict]]:
    fixture = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
    base = fixture["defaults"]
    seal(base["evidence"])
    cases = []
    for spec in fixture["cases"]:
        case = merge(base, spec["changes"])
        if spec.get("reseal", True):
            seal(case["evidence"])
        case["spec"] = spec
        cases.append(case)
    return fixture, cases


def hold(reason: str, action: str = "review_policy") -> dict:
    return {"verdict": "보류", "reason": reason, "action": action}


def convert(evidence: dict, policy: dict, *, typed_values: bool) -> dict | None:
    """Only the 4 rule effects in #149; no guess about missing/unknown facts."""
    value = evidence.get("visibility")
    if policy.get("status") != "adopted" or value is None:
        return None
    if not typed_values and not isinstance(value, str):
        return None  # #149 currently says string or null for stored visibility.
    rules = [r for r in policy["rules"]
             if type(r["value"]) is type(value) and r["value"] == value]
    if len(rules) != 1 or rules[0].get("state") != "confirmed":
        return None
    rule = rules[0]
    # These are the original scan's principals, never re-resolved account aliases.
    principals = evidence.get("context", {}).get("principals")
    if not isinstance(principals, dict) or not {"owner", "reader"} <= principals.keys():
        return None
    owner, reader = principals["owner"], principals["reader"]
    effect = rule.get("effect")
    if effect == "owner":
        return {"owner": owner, "visibility": "private", "allowed_readers": [owner]}
    if effect == "anyone":
        return {"owner": owner, "visibility": "public", "allowed_readers": [owner]}
    if effect == "listed":
        return {"owner": owner, "visibility": "shared", "allowed_readers":
                list(dict.fromkeys([owner, *rule.get("readers", [])]))}
    if effect == "signed_in":
        # Current judge_read has no signed_in enum. For this 2-account laboratory
        # only, faithfully represent #149's 'all configured accounts' as shared.
        return {"owner": owner, "visibility": "shared", "allowed_readers": [owner, reader]}
    return None


def call_current(evidence: dict, converted: dict | None) -> tuple[str, str]:
    context = evidence["context"]
    principals = context.get("principals") or {"owner": "unknown-owner", "reader": "unknown-reader"}
    return judge_read(context["object_id"], evidence["owner"], evidence["reader"], converted,
                      owner_account="owner", other_account="reader",
                      owner_principal=principals["owner"], other_principal=principals["reader"])


def projected(case: dict, *, new_denial_rule: bool = True, typed_values: bool = False) -> dict:
    evidence, policy = case["evidence"], case["policy"]
    converted = convert(evidence, policy, typed_values=typed_values)
    verdict, reason = call_current(evidence, converted)
    # Change only an already-valid current 'normal because denied' result.
    # In particular, never turn missing owner evidence into a denial verdict.
    if (new_denial_rule and converted and verdict == "정상"
            and evidence["reader"]["status"] in {403, 404}):
        reader = evidence["context"]["principals"]["reader"]
        if converted["visibility"] == "public" or reader in converted["allowed_readers"]:
            return hold("policy_allows_but_app_denies")
    action = "historical_verdict" if verdict != "보류" else (
        "review_policy" if converted is None else "rescan")
    return {"verdict": verdict, "reason": reason, "action": action}


def guarded(case: dict) -> dict:
    """Conservative first-scope candidate, exercised only by this lab.

    coverage_confirmed/relevance are trusted *test inputs* representing operator
    confirmations, not things this function can infer or prove from source code.
    An unknown exception may be ignored only when explicitly confirmed irrelevant.
    Relevant exceptions with no supported effect are held even when confirmed.
    """
    evidence, policy = case["evidence"], case["policy"]
    if evidence.get("version") != 2:
        return hold("unsupported_evidence_version", "rescan")
    content = {k: v for k, v in evidence.items() if k != "digest"}
    if not evidence.get("digest") or digest(content) != evidence["digest"]:
        return hold("evidence_changed", "rescan")
    if not evidence.get("scan_id") or not evidence.get("observed_at"):
        return hold("missing_execution_provenance", "rescan")
    if evidence.get("authenticated") is not True:
        return hold("login_not_verified", "rescan")
    if evidence.get("visibility") is None:
        return hold("visibility_missing", "rescan")
    if policy.get("status") != "adopted":
        return hold("policy_not_adopted")
    if policy.get("supported") is not True or policy.get("coverage_confirmed") is not True:
        return hold("unsupported_or_incomplete_policy")
    for exception in policy.get("exceptions", []):
        if exception.get("relevant") is not False:
            return hold("relevant_exception_unknown_or_unsupported")
    for key in CONTEXT_KEYS:
        old = evidence.get("context", {}).get(key)
        required = policy.get("context", {}).get(key)
        if old is None or required is None:
            return hold("missing_context:" + key, "rescan")
        if old != required:
            return hold("context_changed:" + key,
                        "review_policy" if key in POLICY_SCOPE_KEYS else "rescan")
    return projected(case, typed_values=True)


def verdict_record(case: dict, result: dict) -> dict:
    """A value record, not a DB implementation. Caller retains previous records."""
    return {"scan_id": case["evidence"]["scan_id"],
            "evidence_digest": case["evidence"]["digest"],
            "policy_id": case["policy"]["policy_id"], "policy_version": case["policy"]["version"],
            "policy_digest": digest(case["policy"]),
            "as_of": case["evidence"]["observed_at"], **deepcopy(result)}
