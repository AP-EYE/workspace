"""Read-BOLA verdict: 정상 / 보류 / BOLA from two accounts' responses and the access policy."""

from __future__ import annotations


def judge_read(record_id: int, owner: dict, other: dict, policy: dict | None) -> tuple[str, str]:
    """Judge only when the requested object and its independent access policy agree."""
    if not policy or policy.get("owner") != "bob":
        return "보류", "객체의 소유·공개·공유 정책이 확인되지 않음"
    owner_body = owner["body"]
    if (owner["status"] != 200 or not isinstance(owner_body, dict)
            or owner_body.get("id") != record_id or owner_body.get("owner") != policy["owner"]):
        return "보류", "소유자 계정의 응답 객체가 요청·정책과 일치하지 않음"
    if other["status"] in {403, 404}:
        return "정상", "소유자는 조회하고 다른 계정의 조회는 차단됨"
    other_body = other["body"]
    if (other["status"] != 200 or not isinstance(other_body, dict)
            or other_body.get("id") != record_id or other_body.get("owner") != policy["owner"]):
        return "보류", "다른 계정의 응답 객체가 요청·정책과 일치하지 않음"
    visibility = policy.get("visibility")
    readers = policy.get("allowed_readers")
    if not isinstance(readers, list) or not all(isinstance(reader, str) for reader in readers):
        return "보류", "허용 계정 정책이 확인되지 않음"
    if visibility == "private" and "alice" not in readers:
        return "BOLA", "비공개 bob 소유 객체를 허용되지 않은 alice도 조회함"
    if visibility == "public" or (visibility == "shared" and "alice" in readers):
        return "정상", "공개·공유 정책에서 alice의 조회를 허용함"
    return "보류", "응답과 공개·공유 정책의 관계를 확인할 수 없음"
