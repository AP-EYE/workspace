# Akto BOLA 템플릿 — 잡히는 것 vs 코드를 고쳐야 하는 것 (구분)

> **목적 (이슈 #38):** BOLA 템플릿 5종으로 **이미 탐지되는 범위**와, 템플릿으로는 안 되고 **Akto 엔진 코드를 고쳐야 처리되는 범위**를 구분한다.
> 원인분석 상세는 [`skip.md`](skip.md), 템플릿 원본 5종은 [`bola-templates/`](bola-templates/).
> *구체적 개선 **방법**(선정 보강·판정 보강)과 기존 패치 커버 범위는 별도 문서로 분리(설계 재검토 중) — 이 문서는 "어디까지 템플릿으로 되고 어디부터 코드인가"의 **구분과 근거**만 다룬다.*

---

## 1. 한눈 구분표 (실측 66케이스)

wger 2.4 30 + memos 0.9.0 36 = **66케이스** per-case 실측 기준.

| 구분 | 사례 | 요청 수 | 왜 이렇게 되나 | 고쳐야 할 단계 |
| --- | --- | --- | --- | --- |
| **A. 템플릿으로 이미 잡힘** (코드 수정 불필요) | wger 단건조회 BOLA (TP) | **8** | 경로 `{id}`가 private 변수로 인식 → `REPLACE_AUTH_TOKEN` 선정·탐지 성공 | — (그대로 유지) |
| **B. 코드로 고쳐야 — 놓침(FN)** | wger 목록 BOLA 6 + memos 목록 BOLA 8 | **14** | 요청에 식별자(private 변수)가 0 → 선정 필터에서 **실행조차 안 됨(Skip)** | **선정 단계** |
| **C. 코드로 고쳐야 — 오탐(FP)** | wger 자기조회 4 + memos 단건조회 6 | **10** | `REPLACE_AUTH_TOKEN`이 "토큰 교체 후 응답 동일"만 보고 소유권 경계는 안 봄 | **판정 단계** |
| (대상 아님) 정상 조회 | wger 정상 12 · memos 정상 6 + 미검사 16 | 34 | Akto가 올바르게 "정상/미검사"로 둠 | — |
| | **합계** | **66** | | |

**핵심 한 줄:** 템플릿 5종이 실제로 잡는 건 **"경로에 `{id}`가 있는 단건 읽기 BOLA"(A) 하나뿐**이다. 목록형 BOLA(B·놓침)와 정당한 단건조회(C·오탐)는 **템플릿 설계로는 도달 못 하는 영역**이라, Akto 엔진의 **선정(B)·판정(C)** 코드를 고쳐야 한다.

---

## 2. 근거 ① — 템플릿 5종 × 대상 매트릭스 (실측)

| 템플릿 (id) | memos 목록 `/api/memo?` | memos 단건 `/api/memo/{id}` | wger 단건 `/{id}/` | wger 목록 (id 없음) |
| --- | --- | --- | --- | --- |
| ADD_USER_ID | Skip (이름 불일치) | 실행·무탐 | Skip (이름 불일치) | Skip (이름 불일치) |
| FUZZ_USER_ID | Skip (이름 불일치) | Skip (이름 불일치) | Skip (이름 불일치) | Skip (이름 불일치) |
| REPLACE_AUTH_TOKEN | Skip (private 변수 0) | **오탐 6건 (C)** | **탐지 ALERT (A)** | Skip (private 변수 0) |
| PARAMETER_POLLUTION(Custom) | Skip (private 변수 0) | 실행·무탐 | 실행·무탐 | Skip (private 변수 0) |
| OLD_VERSION(Custom) | Skip (버전경로 없음) | Skip (버전경로 없음) | 실행·무탐 (v1 없음) | 실행·무탐 (v1 없음) |

- **A(탐지)** 는 `wger 단건` 열의 `REPLACE_AUTH_TOKEN` 한 칸뿐 — 템플릿으로 잡히는 전부.
- **C(오탐)** 는 `memos 단건` 열의 `REPLACE_AUTH_TOKEN` (6건). wger 단건의 자기조회(4건)도 같은 칸에서 TP와 구분 안 돼 섞여 나옴.
- 나머지 칸은 전부 Skip/무탐 → **목록 열(B)은 5종 모두 Skip** = 진짜 BOLA 놓침.

---

## 3. 근거 ② — 왜 잡히고 / 놓치고 / 오탐하나 (메커니즘)

### A. 잡히는 이유 — wger 단건조회 BOLA (8, TP)
- `REPLACE_AUTH_TOKEN` 선정조건 = `private_variable_context > 0`.
- wger 단건은 경로 `/{id}/`의 `{id}`가 **private 변수로 인식**됨 → 선정 통과 → 잡아둔 요청의 토큰을 공격자 것으로 교체 → 피해자 데이터 200 반환 → **탐지**. ✅
- **→ 식별자가 요청에 드러나는 단건형**은 템플릿이 이미 담당한다.

### B. 놓치는 이유 — 목록형 BOLA (14, FN) → **선정 단계 문제**
- 목록형은 "남의 데이터"가 **응답**엔 섞여 나오지만 **요청**엔 식별자가 없다.
  - memos `?creatorId=` : 소유자 키 이름이 `creatorId`/`visibility` → user-id 정규식에 안 맞음.
  - wger `repetitions-config` : 요청에 식별자 자체가 없음.
- 그래서 5종이 선정에서 전부 탈락: FUZZ(user_id 파라미터 없음) · ADD(memos는 인증 불필요 API로 제외, wger는 id 후보값 없음) · REPLACE/PARAM_POLLUTION(private 변수 0) · OLD_VERSION(버전경로 없음). *(일부 템플릿은 UI상 `authentication check`로도 탈락하나 보조적이며, memos 목록 미탐의 결정적 사유는 **private 변수 0**. 비로그인 때문 스킵은 0건.)*
- **요청만 보는 선정 필터로는 구조적으로 도달 불가.** (상세: `skip.md` §2 원인 ①②③④)

### C. 오탐하는 이유 — 정당한 단건조회 (10, FP) → **판정 단계 문제**
- `REPLACE_AUTH_TOKEN` 판정 = "토큰 교체 후 **응답 유사도 ≥90** → BOLA".
- 정당한 조회(본인 메모 / 로그인 사용자가 볼 수 있는 PROTECTED 메모)는 토큰을 바꿔도 **원래 양쪽 다 볼 수 있는 데이터**라 응답이 그대로 → BOLA로 오해.
- **소유권 경계를 실제로 넘었는지**는 판정이 보지 않는다. (상세: `skip.md` §1)

---

## 4. 설명 — 템플릿 담당 vs 코드 담당 정리

| | 담당 | 범위 | 상태 |
| --- | --- | --- | --- |
| **템플릿으로 됨** | 템플릿 5종 | 요청에 식별자가 드러나는 **단건 읽기 BOLA** (A) | ✅ 이미 탐지 — 유지 |
| **코드로 고쳐야** | 엔진 **선정** | 식별자가 요청에 안 드러나는 **목록형**을 못 고르는 문제 (B) | → [`improvement.md`](improvement.md) §1 |
| **코드로 고쳐야** | 엔진 **판정** | "응답 동일 = 침해"로 단정해 **정당 조회를 오탐**하는 문제 (C) | → [`improvement.md`](improvement.md) §2 |

- 이 문서는 **구분**까지다. B·C를 실제로 어떻게 고치는지(선정 보강 / 판정 보강)는 [`improvement.md`](improvement.md)에서 다룬다(초안). YAML만으로 되는지는 [`test-templates/`](test-templates/)에서 실험으로 검증 중.
- 기존 `url-private-context-candidate.patch`가 B·C 중 어디까지 커버하는지는 `patch-coverage.md`(예정)로 기록한다.

---

## 참고

- **원인분석 상세:** [`skip.md`](skip.md) — Skip/오탐을 원인별(①~④)로 분해
- **템플릿 원본 5종:** [`bola-templates/`](bola-templates/)
- **실측 데이터:** `../baseline/runs/20261020-wger24-har/results-json/` (wger 30), `../baseline/runs/20261021-memos090-har/results-json/` (memos 36)
