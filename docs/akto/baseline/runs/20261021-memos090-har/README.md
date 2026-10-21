# memos 0.9.0 케이스별 HAR 재현 (2026-10-21)

memos 0.9.0 **36케이스**(18 단건 + 18 목록, gold BOLA 8건=전부 목록형)를, 사례별 **HAR을 Akto에 직접 업로드**하는 방식으로 Akto 1.85.6에서 돌린다.

기존 memos 5템플릿 실험은 **Burp 뭉치기**였는데, wger에서 **수집 방식이 결과를 바꾼 것**(Burp 0건 vs HAR 8건 탐지)을 확인했기에 memos도 **같은 HAR 케이스별**로 다시 검증하려는 run이다.

- **핵심 질문**: 목록형 BOLA(`GET /api/memo?creatorId=&visibility=`) 8건을, HAR 케이스별 + 5템플릿으로 돌리면 Akto가 잡나? (팀 3템플릿·Burp에선 전부 Skip이었음)

## 결과 (실행 완료)

| TP | FP | FN | TN | NA | 정밀도 | 재현율 |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 6 | 8 | 6 | 16 | 0.000 (0/6) | 0.000 (0/8) |

- **목록형 BOLA 8건 = 전부 Skip → 놓침(FN).** 5종 모두 선정조차 안 됨(요청에 private 변수 0) → **HAR 케이스별로 바꿔도 목록형은 여전히 못 잡음.** per-case 격리로도 `creatorId`는 private 변수로 인식되지 않음.
- **오탐(FP) 6건 = 단건조회**(`GET /api/memo/{id}`)의 정당한 조회에 `REPLACE_AUTH_TOKEN`이 플래그 (Memos-002·003·008·014·020·021). wger 자기조회 FP와 **동일 메커니즘**.
- **Burp(뭉치기) 대비 변화**: 오탐이 `POST /api/memo` ParameterPollution **1건** → 단건조회 `REPLACE_AUTH_TOKEN` **6건**으로 바뀜. 수집 방식이 **오탐의 종류·개수**를 바꾸지만, 진짜 취약점(목록형)의 **놓침은 두 방식 모두 동일**.
- 정답 케이스는 전부 GET(단건 18 + 목록 18).

→ 결론: **목록형 읽기 BOLA는 수집 방식과 무관하게 템플릿 5종으로 탐지 불가.** 코드 보강(선정: 소유 식별자 자동 발견 / 판정: 응답 행 단위 소유권)이 필요함은 wger와 동일. (상세: [`../../../issue-38/template.md`](../../../issue-38/template.md))

## 실행

코드와 실행법은 [`provenance/README.md`](provenance/README.md) 참고. 순서: `prepare.py` → `run.py` → `score.py`.
결과물: `results.csv` · `results.md` · `results-json/`(케이스별 판정 사본, 비밀값 없음).
