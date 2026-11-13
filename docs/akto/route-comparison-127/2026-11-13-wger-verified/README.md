# 공개 fixture 불일치 — 비교에서 제외

디렉터리 이름의 `verified`는 유효성 확인을 의미하지 않는다. configured GET 3회/대상 GET 6회는 실행됐지만 **공개 대조 W02의 실제 `is_public`이 false**여서 계획한 공개/비공개 비교가 성립하지 않았다. `summary.json`의 `completed: 3`은 결과 파일이 3개 생겼다는 뜻이다. 올바른 공개 정책 검증 3회 또는 다른 앱 탐지 성능으로 세지 않는다.

| 사례 | 실제 소유자/조회자 HTTP 상태 | 실제 공개 여부 | 관측 |
|---|---|---|---|
| W01 비공개 타 계정 | 200 / 404 | false | 비공개 접근 차단 |
| W02 공개 예정 타 계정 | 200 / 404 | **false** | fixture가 의도와 다름; 공개 대조 무효 |
| W03 자기 조회 | 200 / 200 | false | 같은 계정의 자기 조회 |

세 결과 모두 공통 판정은 보류다. 실제 응답에 `/user` 소유자 필드가 없어서이며, 준비 DB에서 소유자를 알고 있다는 이유로 HTTP 근거에 소유자를 만들어 넣지 않았다. Worker 호출은 없다.

고정된 wger 이미지 안의 `wger/manager/models/routine.py::Routine.save`는 `is_public=True`이면서 `is_template=False`인 routine을 저장할 때 `is_public=False`로 바꾼다. 준비 코드가 `is_template`을 설정하지 않은 것이 원인이다. 이 소스와 관측을 근거로 공개 template 조건을 명시하고 실제 응답에서 공개 여부와 타 계정 접근을 대조하는 새 시도를 별도 디렉터리에 남긴다. 기존 [manifest](manifest.json)·[W02 원본](W02.json)·[정리](cleanup.json)는 수정하지 않는다.

수정 후 새 DB에서 공개 상태·200/200 접근까지 검증한 결과는 [wger-public](../2026-11-13-wger-public/README.md)에 따로 보존했다. 이 실패/잘못된 fixture 기록은 대체하거나 삭제하지 않는다.
