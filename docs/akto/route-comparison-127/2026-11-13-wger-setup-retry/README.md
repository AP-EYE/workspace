# wger 준비 오류 진단 기록

첫 실패 이후 새 일회용 DB에서 준비를 다시 시도했다. `django.db.utils.IntegrityError: FOREIGN KEY constraint failed`로 실패했으며 검사 사례 GET은 시작하지 않았다. 계정 생성 signal에 필요한 참조 Language/License가 없는 원인을 확인해 소스 `ce0b8a5`에서 준비 단계를 보완했다. [실패](failure.json)와 [정리](cleanup.json)를 성공 기록과 별도로 보존한다.

측정 manifest 작성 전의 준비 실패다. 전체 준비 시간·금전 비용은 수집하지 않았으며 0으로 간주하지 않는다.

후속 [3개 요청 실측](../2026-11-13-wger-verified/README.md)도 공개 fixture가 의도와 달라 전체 공개 대조 성공으로 인정하지 않았다.
