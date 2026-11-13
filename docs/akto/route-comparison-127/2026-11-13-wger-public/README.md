# wger2.5 실제 공개·비공개·자기 조회 계약 점검

소스 `6d306b1c40352c5b35bf20d5e35c204201df5c31`, 캐시된 고정 공식 이미지, 새 tmpfs SQLite DB와 실제 DRF 토큰으로 **3/3회·측정 GET 6회**를 완료했다. 외부 네트워크와 Worker/LLM은 사용하지 않았다. 시작 건강 확인은 측정 GET에서 제외한다.

| 사례 | 실제 소유자 / 독자 HTTP | 실제 공개 여부 | 공통 판정 |
|---|---|---|---|
| W01 비공개·다른 계정 | 200 / 404 | false | 보류 |
| W02 공개 template routine | 200 / 200 | true | 보류 |
| W03 비공개·자기 조회 | 200 / 200 | false | 보류 |

세 사례 모두 실제 응답에 `id`는 있지만 소유자 `/user`가 없다. 기존 v1 매핑은 `response_mapping_failed`이며 소유자 관측을 fixture DB의 지식으로 채우지 않았다. 따라서 요청 허용/차단은 확인했지만 BOLA 판정 계약의 다른 앱 이식은 미완성이다. 다른 앱 탐지율이나 Worker 성능 검증으로 사용하지 않는다.

앞선 [잘못된 공개 fixture 기록](../2026-11-13-wger-verified/README.md)은 보존한다. pinned 모델의 `Routine.save()`는 template이 아닌 routine의 공개 설정을 해제하므로 이번 공개 fixture에는 `is_template=True`를 지정했다. 보류 판정만 비교하지 않고 상태 코드·공개 여부·객체 ID·경로·GET 수·소유자 필드 부재도 검사했다. 옛 W02의 200/404·false 상태는 이 검사를 통과할 수 없다. 앞선 두 준비 실패도 별도 폴더에 남아 있다.

준비 약 31.703초, 정리 전 전체 약 35.765초다. 이 단회 시간은 Memos Worker와 비교하지 않는다. [manifest](manifest.json), [집계](summary.json), W01/W02/W03 JSON, [정리 기록](cleanup.json)을 보존한다. 소유 컨테이너 하나만 제거했고 이 실행 직전의 다른 컨테이너 38개는 끝에도 존재했다.
