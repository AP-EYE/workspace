# 기존 패치 커버 범위 — `url-private-context-candidate.patch`

> **이슈 #38 완료조건 #3.** 이미 있는 후보 패치가 우리 Skip/오탐(A/B/C) 중 **어디까지 이미 해결하는지**를 기록해, 개선안(`improvement.md`)이 그걸 중복하지 않고 그 위에 쌓이도록 경계를 긋는다.

## 1. 이 패치가 무엇인가

- **파일:** [`../reproduction/url-private-context-candidate.patch`](../reproduction/url-private-context-candidate.patch)
- **출처:** 심재훈, **연구용 후보 패치**. 2026-10-04 조사 → **10-05 실제 DAO·MongoDB로 검증** ([`../2026-10-05-candidate-validation.md`](../2026-10-05-candidate-validation.md)).
- **건드리는 곳:** Akto `FilterAction.java`의 **URL 경로 변수 private 카운팅**(`getPrivateResourceCount`의 privateCount = 선정 필터 `private_variable_context`를 채우는 코드).

## 2. 무엇을 고치나 (3가지)

원래 코드엔 조회한 타입정보(STI)를 `new SingleTypeInfo()`로 덮어써서 **공개 값까지 private로 과다 카운트**하는 버그가 있었다. 패치는:

1. 조회 결과를 **새 객체로 덮어쓰지 않음** (버그 제거)
2. Akto가 **공개(PUBLIC)로 분류한 STI는 URL private 후보에서 제외**
3. 이미 센 비공개값을 fallback에서 **중복 카운트하지 않음**

→ 한마디로 **"공개 리소스를 private로 잘못 세던 걸 바로잡는 선정 단계 정확도 패치"**.

**검증 수치** (getPrivateResourceCount의 privateCount, 10-05 실측):

| DB 관측·입력 | 원본 | 덮어쓰기만 제거 | **후보 패치** |
| --- | ---: | ---: | ---: |
| 공개 관측 10/10, 저장된 값 있음 | 2 | 1 | **0** |
| 비공개 관측 10/0, 저장된 값 있음 | 2 | 1 | **1** |
| URL 변수 2개: 공개 1 + 비공개 1 | 4 | 2 | **1** |
| 변수 없는 고정 URL | 0 | 0 | **0** |

→ **공개값은 0으로 제외**(원본은 2로 과다), **비공개값은 1로 유지**. 의도대로 동작.

## 3. 우리 A/B/C 대비 커버 범위 (핵심)

| 우리 분류 (`template.md`) | 이 패치가 커버? | 이유 |
| --- | --- | --- |
| **A. 단건 탐지** (8, TP) | 무관 — 유지 | 단건 경로 id는 비공개라 계속 카운트됨 |
| **B. 목록 놓침** (14, FN) | ❌ **안 됨** | 패치는 **URL 경로 토큰**만 손봄. 목록의 **쿼리 `creatorId`**는 범위 밖 → 여전히 선정 Skip |
| **C. 단건 오탐** (10, FP) | ❌ **안 됨** | 우리 FP는 PROTECTED/PRIVATE 조회라 "공개 제외" 로직과 무관하고, 애초에 **판정 단계** 문제라 선정 패치로는 못 잡음 |

- 패치 효과가 닿는 케이스(= 공개로 분류되는 단건)는 **우리 66케이스에선 이미 Skip(미검사)** 이라, **이 패치를 적용해도 A/B/C 수치는 바뀌지 않는다.**
- 패치 자신도 "**연구용 후보**, 업스트림 제출 전 본문·query·역할 컨텍스트 + 회귀테스트 추가 확인 필요"라고 명시(검증 범위의 한계).

## 4. 결론

- 이 패치는 **선정 단계의 "공개/비공개 정확도 버그"를 바로잡는 토대**다.
- 우리 핵심 두 구멍은 **그대로 남는다:** **B(목록 선정 — 쿼리/응답 기반 소유 식별자)**, **C(권한 판정 — returned ⊄ allowed 집합 비교)**.
- 따라서 `improvement.md`의 **선정 자동발견(§1-B 상당)·판정 set-diff(§2)** 는 이 패치와 **겹치지 않고 그 위에 쌓인다.** 패치는 "선정 입력(private 변수)을 더 정확하게", 우리 개선안은 "애초에 못 보던 쿼리/응답 소유권을 보게" — 층이 다르다.

---
*근거: 패치 원문 + [`../2026-10-05-candidate-validation.md`](../2026-10-05-candidate-validation.md). 엔진 위치 `FilterAction.java` (private 변수 카운팅). A/B/C 정의는 [`template.md`](template.md).*
