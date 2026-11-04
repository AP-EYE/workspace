"""Read-BOLA verdict: 정상 / 보류 / BOLA from two accounts' responses and the access policy."""

from __future__ import annotations

from ..targets import identifier


def judge_read(record_id: str | int, owner: dict, other: dict, policy: dict | None, *,
               owner_account: str = "bob", other_account: str = "alice",
               owner_principal: str | None = None, other_principal: str | None = None) -> tuple[str, str]:
    """Judge only when the requested object and its independent access policy agree."""
    owner_principal = owner_account if owner_principal is None else owner_principal
    other_principal = other_account if other_principal is None else other_principal
    if not policy or policy.get("owner") != owner_principal:
        return "보류", "객체의 소유·공개·공유 정책이 확인되지 않음"
    visibility = policy.get("visibility")
    readers = policy.get("allowed_readers")
    if (visibility not in {"private", "public", "shared"} or not isinstance(readers, list)
            or not all(isinstance(reader, str) for reader in readers) or owner_principal not in readers):
        return "보류", "허용 계정 정책이 확인되지 않음"
    if owner.get("error") or other.get("error"):
        return "보류", "요청 또는 응답 해석 실패로 접근 근거가 충분하지 않음"

    def matches(body: object) -> bool:
        if not isinstance(body, dict):
            return False
        try:
            return (identifier(body.get("id")) == identifier(record_id)
                    and identifier(body.get("owner")) == owner_principal)
        except ValueError:
            return False

    owner_body = owner["body"]
    if owner["status"] != 200 or not matches(owner_body):
        return "보류", "소유자 계정의 응답 객체가 요청·정책과 일치하지 않음"
    if other["status"] in {403, 404}:
        return "정상", "소유자는 조회하고 다른 계정의 조회는 차단됨"
    other_body = other["body"]
    if other["status"] != 200 or not matches(other_body):
        return "보류", "다른 계정의 응답 객체가 요청·정책과 일치하지 않음"
    if visibility in {"private", "shared"} and other_principal not in readers:
        if visibility == "private":
            return "BOLA", f"비공개 {owner_account} 소유 객체를 허용되지 않은 {other_account}도 조회함"
        # 공유 객체는 비공개가 아니다. 공유 범위 밖 접근이라고 적어야 원인(공유 범위 설정)을 오해하지 않는다.
        return "BOLA", f"{owner_account} 소유 공유 객체를 공유 대상이 아닌 {other_account}도 조회함"
    if visibility == "public" or other_principal in readers:
        return "정상", f"공개·공유 정책에서 {other_account}의 조회를 허용함"
    return "보류", "응답과 공개·공유 정책의 관계를 확인할 수 없음"
