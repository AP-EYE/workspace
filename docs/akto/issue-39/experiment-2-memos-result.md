# 실험 2 결과 — memos 목록 BOLA, YAML 템플릿으로 해결 실패

> **한 줄:** memos 목록형 BOLA는 **YAML 템플릿 선에서 탐지 실패**. 시도 3종(게이트 제거·게이트+auth 제거·FUZZ 이름 하드코딩)이 **전부 SKIPPED_EXEC**. 근본 원인은 memos가 **`creatorId` 쿼리 변조형 + 공개읽기 + 쿠키세션**이라, 기존 템플릿의 "토큰 스왑"·"sample_data 기반 fuzz" 메커니즘과 **틀 자체가 안 맞음**. (단, **값까지 하드코딩한 wordList 변종은 아직 미검증** — §5)

---

## 1. 원래 Akto 스캔 결과 (baseline, memos 0.9.0 36건)

| 구분 | 수 |
| --- | --- |
| TP / FP / FN / TN / NA | **0 / 6 / 8 / 6 / 16** |
| 재현율 (TP / BOLA 8) | **0%** (0/8) |
| 정밀도 (TP / 경고 6) | **0%** (0/6) |

- **목록조회 BOLA 8건** (`/api/memo?creatorId=...` 류, 남의 메모 유출) → **전부 놓침(FN)** ← 이번에 잡아보려 한 것
- **단건 자기/정당조회 6건** (본인·공개 메모 조회, 정상) → **오탐(FP)** (REPLACE가 단건을 BOLA로 오판)
- 즉 memos는 목록 BOLA를 **하나도 못 잡고**, 정상 단건에 **오탐만 6건**.

## 2. 뭐가 문제였나 — 목록 BOLA를 "검사조차 안 함"

- 취약점: memos 목록 엔드포인트가 **`creatorId` 쿼리파라미터로 남의 메모를 반환**(visibility=PRIVATE 포함). 쿼리값만 바꾸면 다른 사용자 데이터 접근.
- Akto는 목록 BOLA 8건을 **판정 전에 전부 Skip**(미검사). 취약/안전을 틀리게 판단한 게 아니라 **애초에 검사 대상에서 제외**.
- **wger와 근본적으로 다른 점:**

  | | wger 목록 BOLA | memos 목록 BOLA |
  |---|---|---|
  | 공격 성격 | **객체 접근형** (토큰만 있으면 남의 config) | **쿼리 변조형** (`creatorId` 값 변경) |
  | 인증 | Token 헤더 (Akto가 스왑 가능으로 인식) | **쿠키 세션 + 공개읽기**(비로그인 200) |
  | 맞는 템플릿 | REPLACE_AUTH_TOKEN(토큰스왑) → 게이트만 열면 됨 | 토큰스왑 안 맞음. FUZZ(파라미터 변조)가 맞으나 걔도 Skip |

- → wger는 "선정 게이트 한 줄"이 유일한 벽이라 YAML로 풀렸지만(실험 1), **memos는 벽이 메커니즘 자체**라 게이트만 열어선 안 됨.

## 3. 어떻게든 YAML로 잡아보려 한 시도 (3종) — 전부 Skip

| 시도 | 바꾼 부분 | Akto skip 사유 (UI 실측) | 해석 |
|---|---|---|---|
| **① 게이트 제거** (`NO_PRIVATE_GATE`) | REPLACE에서 `private_variable_context` 제거 (auth true) | `failed authentication check` | memos를 "인증 안 걸린 엔드포인트"로 봄(공개읽기) → auth 체크서 탈락 |
| **② 게이트+auth 제거** (`2B_NO_GATE_NO_AUTH`) | 위 + `authenticated: false` | `No valid auth headers` | `replace_auth_header`는 **바꿀 auth 헤더가 있어야** 함 — memos 쿠키를 스왑 대상으로 인식 못 함 |
| **③ FUZZ + creatorId 하드코딩** (`3_FUZZ_CREATORID_HARDCODE`) | FUZZ_USER_ID 이름 정규식에 `creatorId/ownerId` 추가 + auth false | `SKIPPED_EXEC` (주입 실패) | 이름은 매칭돼도 **주입값이 `source: sample_data`** — 단건 HAR엔 뽑을 id 코퍼스가 없어 fuzz 불가 |

(근거: `test-templates/results/exp2-3-memos-all-skipped/` 18케이스 스냅샷 — 케이스당 8개 템플릿 **전부 SKIPPED_EXEC**.)

## 4. 왜 안 됐나 (근본 원인 2가지)

1. **REPLACE 계열 = "auth 토큰 바꿔치기" 공격.** 바꿀 유효 토큰이 전제. memos는 ① 공개읽기(비로그인 200)라 Akto가 "인증 엔드포인트"로 안 보고, ② 쿠키세션이라 "스왑할 auth 헤더 없음". → **공격 자체가 성립 안 함** (auth 설정을 뭘로 하든).
2. **FUZZ 계열 = sample_data 코퍼스에서 id를 뽑아 주입.** per-case HAR = 요청 1건 = `creatorId` 값 1개 → 주입할 "남의 id 풀"이 없음 → **실행 Skip**.

→ 두 메커니즘 다 memos의 "공개읽기 + 쿼리변조" 성격과 안 맞음.

## 5. 그래서 YAML 진짜 불가능인가? (정직한 평가)

**아직 "불가능"이라 단정 못 함 — 안 해본 변종이 1개 있다.**

- 시도 ③의 실제 한계는 "이름만 하드코딩, **주입값은 `source: sample_data`**"였던 것. **wordList를 sample_data가 아니라 값 자체를 하드코딩**(예: `creatorId`에 피해자 id `["2","3"]`를 직접 주입)하면, "주입할 id 없음" Skip은 넘길 가능성이 있다. 판정은 FUZZ 로직 그대로 — `percentage_match: lt 10`(creatorId 바꿨더니 응답이 남의 메모로 바뀜 = 유출).
- **하지만 이건 근본 해결이 아니라 땜질:**
  - 피해자 id·파라미터 이름을 **미리 안다는 전제** → 다른 앱이 `ownerId`·`tenant` 등 다른 이름/값 쓰면 또 Skip (whack-a-mole).
  - memos가 **공개읽기**라, auth 없이 `creatorId=피해자`로 요청했을 때 비공개 메모가 실제로 새는지(판정이 정탐/오탐을 제대로 가르는지) **추가 검증 필요**.
- **일반적·실전형 탐지는 사실상 YAML 불가**로 본다. 근본적으로 필요한 건 "**파라미터 이름을 몰라도 소유 식별자를 자동 발견 + 요청자와 소유권을 신원별로 비교**"인데, 이건 Akto YAML 선정/판정 연산자 범위를 벗어남(엔진 수정 또는 외부 검증 영역 — 근거: [`../issue-38/improvement.md`](../issue-38/improvement.md)).

→ **정리:** "값 하드코딩 wordList" 변종 하나만 **미검증**으로 남았고, 그마저도 **억지로 되면 되는 수준(땜질)**이지 일반 해법은 아니다. 돌려서 닫고 싶으면 그 템플릿을 만들어 memos 파이프라인에 1회 실행하면 결론 확정 가능. (아직 안 함)

## 5-1. Akto 소스 검증 (2026-10-23) — "예상"에서 "확정"으로

> `akto-api-security/akto` 소스를 직접 확인(테스트 엔진·연산자·변수해석). 추측이 아니라 코드 기준.

**YAML이 가진 것 (확인됨):**
- `type: multiple`(다단계) 지원 (`TestConfig.java`).
- 판정 연산자 전부: `eq·neq·gt/gte·lt/lte·contains_all/either·regex·datatype·magic_validate(=percentage_match)·conform_schema` (`filter/data_operands_impl/` 전수). → **집합 차집합·조인·subset 연산 없음.**
- `eq/neq`는 응답값을 `${var}`와 비교 가능 (querySet 변수해석, `VariableResolver`).
- `roles_access_context` = "이 API를 이 role이 접근 가능?"를 **URL 단위 access-matrix**로 판정(불리언, `FilterAction.evaluateRolesAccessContext`).
- JWT는 **공격 변조**만(`none_algo_token`·`modify_jwt`…, `VariableResolver.getModifiedJWTValue`). **클레임(sub) 읽기 없음.**

**YAML에 없는 것 = memos가 막히는 지점:**
1. **요청자 본인 id를 꺼낼 수단이 없음** — JWT `sub` 읽기 ✗ / roles는 접근가능 불리언만 줄 뿐 id 값 ✗ / memos 트래픽에 `/me` 엔드포인트 ✗.
2. `roles_access_context`는 **URL 단위**라 같은 `/api/memo`의 `creatorId=1 vs 2`를 **구분 못 함**(쿼리파라미터 소유권엔 무력).

**논리적 귀결 (airtight):**
- YAML의 유일한 판정은 `percentage_match`("id 바꿨더니 응답 바뀜 = BOLA").
- memos는 `creatorId`만 바꾸면 **항상 응답이 바뀌고**(남의 메모) **공개읽기라 200** → **자기조회(정상)에 victim id를 꽂아도 똑같이 플래그 = 오탐.**
- "허가된 접근이냐"를 가르려면 **요청자 id vs creatorId 비교**가 필수인데, **요청자 id를 YAML이 못 구함** → **TP/FP 분리 불가.**

→ **확정: memos 목록 BOLA의 소유권 판정은 순수 Akto YAML로 불가.** "바뀌었나"까진 되지만 "허가됐나"는 엔진(객체 소유권 인식)·외부검증 영역. (§5의 "값 하드코딩 변종"도 이 때문에 **오탐을 못 피함** — 되더라도 땜질 아닌 게 아니라 아예 정탐/오탐 분리가 안 됨.)

## 6. 결론

- memos 목록 BOLA는 **기존 YAML 템플릿 틀(토큰스왑·sample_data fuzz)로는 탐지 실패** — 시도 3종 전부 Skip.
- wger 목록처럼 "선정 게이트 한 줄"로 풀리는 문제가 **아니다**. 공개읽기 + 쿼리변조라 **메커니즘 자체가 불일치**.
- YAML로 억지로(값 하드코딩) 되는지는 **1개 변종 미검증** — 되더라도 땜질(비일반화).
- **근본 해결은 엔진/외부 영역** (이름 무관 소유 식별자 자동발견 + 소유권 비교). → `../issue-38/improvement.md`의 ②외부검증/③엔진 트랙.

---
*근거: baseline `../baseline/runs/20261021-memos090-har/results.csv` (memos 36). 실험 실측 `test-templates/README.md`·`test-templates/results/exp2-3-memos-all-skipped/`. 템플릿 `test-templates/LIST_BOLA_PROBE_*.yaml`. 원인분석 `../issue-38/`.*
