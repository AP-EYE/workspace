# 최신 #155 v3 소비자 호환 확인

제품 `0f4b73c80e65b2d9bc43d88b27bbb20a43e014ba`와 소비자 `6d306b1c40352c5b35bf20d5e35c204201df5c31`의 **자동 병합 트리**를 별도 디렉터리에 만들어 검사했다. 양쪽 브랜치·작업 폴더를 병합하거나 미병합 제품 코드를 #138에 복사하지 않았다.

- Python **170개 통과**, Node 실행 출처·제품 쿼리 표시 검사 **2개 통과**.
- v2, 초기 v3, review-final 및 최신 merge-audit fixture의 기대 결과 확인. 검증되지 않은 신원과 현재 상태 재사용 요구는 보류 유지.
- 선택한 Memos 실행 **258개**, v1 근거 **522행**의 오프라인 재생에서 판정 불일치 **0**. 옛 v1에 없던 visibility·관측 시각은 `legacy_uncollected`/미확인으로 유지.
- 258개는 과거 선택 132 + smoke 6 + Memos24 24 + 주 비교 90 + R2S 6이다. 원래 중단 Worker 3개와 누락 9개는 여전히 별도 기록이며 비교에 다시 편입하지 않았다.
- 실제 로컬 HTTP producer 테스트에서 v3 공개 쿼리와 소유자 관측을 확인했다. 쿼리가 바뀐 요청 및 비공개 값이 있는 문맥은 정확한 요청 대조로 인정하지 않는다.
- 실제 runtime archive에 `query_evidence.py`가 포함되고 boundary/Worker 진입점이 독립 import된다. 정답·일정은 Worker에서 제외된다.

[사전 검사 실패](../2026-11-13-compat155-v3-precheck/README.md)를 지우지 않았다. 수정은 합성 Memos의 알려진 공개 필터를 명시하고, v3의 queryless finding 경로를 공개 context 쿼리와 결합해 대조하는 것이다. 임의 쿼리를 공개로 바꾸거나 HMAC-only 값을 추정하지 않는다. 앞으로 만드는 manifest의 configured 근거 버전과 쿼리 의존 파일 해시도 실제 제품에 맞춘다. 이미 수집한 v1 manifest는 변경하지 않았다.

[테스트](tests.txt), [재생](replay.json), [트리·소스 해시](compatibility.json)를 보존한다. 단위 검사 일부는 loopback HTTP를 사용하고 재생은 네트워크를 차단한다. 실제 v3 Worker/모델/Akto 재실행, 검증된 신원, 새 정책 판정 채택, 현재 대상 상태 확인을 입증하는 결과는 아니다. 이전 [v2 확인](../2026-11-13-compat155-confirm/README.md)은 별도 역사 기록이다.

검사 후 #155가 develop `9bff65e`에 병합된 것을 확인하고 #138 작업 브랜치에 정식 반영했다. 통합 커밋 `fbd5245`의 **전체 `src/` Git 트리**는 위 170개 테스트·Node 검사를 통과한 결합 트리와 차이가 0개다. [통합 대조 기록](develop-integration.json)을 남겼으며 소스가 같아 같은 검사를 반복 실행한 것으로 세지 않는다. 실제 Memos/wger 실측은 이 통합 전의 v1 기록이다.
