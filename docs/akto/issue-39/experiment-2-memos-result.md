# 실험 2 결과 — memos 목록 BOLA, YAML 템플릿으로 해결 실패

> **한 줄:** memos 목록형 BOLA는 **YAML 템플릿 선에서 탐지 실패**. baseline 5종 + 프로브 3종 = **8종 전부 Skip이고, 전부 "선정(selection) 단계"에서 탈락**(Akto UI Error message: `api_selection_filters` 또는 `authentication check`). 즉 **실행·판정 단계까지 못 감.** 핵심 원인은 **`creatorId`가 private 변수로 인식 안 됨(선정 탈락)**. 소스 분석상 **설령 선정을 통과시켜도 판정(소유권 비교)이 YAML로 불가**(§5-1). → 엔진/외부 필요. (단, 값 하드코딩 변종은 미검증 — §5)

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
- **실측 스킵 사유:** `creatorId`가 **private 변수로 인식 안 됨** → 선정 조건 불충족 → 미검사(FN). (answer-key `private_variable_context`, 5종 전부)
- **wger와 비교:** wger 목록도 baseline에선 같은 선정 벽(`private_variable_context`)으로 미탐이었다. wger는 **게이트 한 줄 제거로 선정 통과 → 탐지**(실험 1)됐지만, **memos는 게이트를 제거해도 선정에서 계속 탈락**한다(아래 §3 실측).
- 두 앱의 구조 차이(wger=Token 헤더 / memos=쿠키 세션·`creatorId` 쿼리)는 맥락이지만, **이번에 관찰된 스킵은 전부 "선정 단계"**이며 실행 단계(토큰 교체 등)까지 간 사례는 없다.

## 3. 프로브 3종 추가해 8종으로 돌려도 전부 Skip — 실제 Error message (UI 실측)

`GET /api/memo` 목록 케이스의 Akto Skipped 탭 Error message **원문**(스크린샷: [`test-templates/results/exp2-3-memos-all-skipped/memos-skip-reasons-ui.png`](test-templates/results/exp2-3-memos-all-skipped/memos-skip-reasons-ui.png)). **딱 2종류뿐이다:**

| 템플릿 | 실제 Error message (UI 원문) | 단계 |
|---|---|---|
| `LIST_BOLA_PROBE_NO_PRIVATE_GATE` (게이트 제거, auth true) | `Request API failed **authentication check**, skipping execution` | 선정 |
| `IDOR by adding user id...` (ADD_USER_ID) | `failed **authentication check**` | 선정 |
| `LIST_BOLA_PROBE_2B_NO_GATE_NO_AUTH` (게이트+auth 제거) | `failed to satisfy **api_selection_filters** block` | 선정 |
| `LIST_BOLA_PROBE_3_FUZZ_CREATORID_HARDCODE` (FUZZ+creatorId) | `failed to satisfy **api_selection_filters** block` | 선정 |
| `BOLA by changing auth token` (REPLACE) | `failed to satisfy **api_selection_filters** block` | 선정 |
| `BOLA by Accessing Existing User Data` (FUZZ_USER_ID) / PARAM_POLLUTION / OLD_VERSION | `failed to satisfy **api_selection_filters** block` | 선정 |

→ **8종 전부 "선정(selection) 단계"에서 탈락** — `api_selection_filters`(6) 또는 `authentication check`(2). **어떤 프로브도 실행(공격·판정) 단계에 도달하지 못했다.**

(근거: `test-templates/results/exp2-3-memos-all-skipped/` 18케이스 스냅샷 — 케이스당 8종 전부 `SKIPPED_EXEC`. + 위 UI 스크린샷.)

## 4. 관찰된 것 / 관찰 안 된 것 (정직하게)

- **관찰됨(실측):** 8종 전부 **선정 단계**(`api_selection_filters`/`authentication check`)에서 탈락. `creatorId`가 private 변수로 인식 안 되고, 게이트·auth·이름을 손봐도 선정 조건을 통과하지 못함.
- **관찰 안 됨:** "쿠키라 토큰 교체 불가", "sample_data 풀이 없어 주입 불가" 같은 **실행(공격) 단계의 한계는 이 실험에서 확인되지 않았다** — **선정에서 막혀 실행까지 가지 못했기 때문.** (이전 판본에서 이 실행-단계 사유들을 단정했던 것은 **UI 원문과 다른 오기였고 바로잡음.**)

→ 즉 실측으로 말할 수 있는 건 **"memos 목록은 선정 단계를 못 넘는다"**까지다. 그 너머(실행·판정)의 한계는 아래 **소스 분석(§5-1)**으로 따진다.

## 5. 그래서 YAML 진짜 불가능인가? (정직한 평가)

**아직 "완전 불가능"이라 단정은 못 함 — 안 해본 변종이 남아있다.**

- **선정부터 못 넘는다는 게 실측 결론**이다(§3·§4). 프로브 3종은 게이트·auth·이름을 손봐도 전부 **선정 단계에서 탈락**했다. *(이전 판본은 ③이 "주입 단계에서 sample_data 때문에 실패"라고 적었으나, UI 원문은 `api_selection_filters` 실패 — 즉 선정 실패다. 정정함.)*
- 선정을 억지로 통과시키는 변종(예: `creatorId`를 명시 매칭 + 값 하드코딩)은 **아직 안 만들어 봤다.** 넘겨도 판정에서 또 막힐 것으로 본다(아래).
- **설령 선정을 통과해도 땜질이다:**
  - 피해자 id·파라미터 이름을 **미리 안다는 전제** → 다른 앱이 `ownerId`·`tenant` 등 다른 이름/값 쓰면 또 탈락(whack-a-mole).
  - 판정이 "요청자가 그 `creatorId`의 주인이냐"를 못 가려(§5-1) **자기조회까지 플래그 = 오탐**이 된다.
- **일반·실전형 탐지는 사실상 YAML 불가**로 본다. 근본적으로 "**이름 몰라도 소유 식별자 자동 발견 + 요청자와 소유권을 신원별로 비교**"가 필요한데, Akto YAML 선정/판정 연산자 범위를 벗어난다(엔진/외부 — [`../issue-38/improvement.md`](../issue-38/improvement.md)).

→ **정리:** 실측상 **선정 단계부터 막힌다.** "선정 통과시키는 하드코딩 변종"은 미검증으로 남았고, 통과해도 판정에서 오탐이라 **일반 해법 아님(땜질).**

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

- memos 목록 BOLA는 YAML로 **탐지 실패**. baseline 5종 + 프로브 3종 = **8종 전부 Skip이고, 전부 "선정 단계"에서 탈락**(UI 실측: `api_selection_filters`/`authentication check`). 핵심은 **`creatorId`가 private 변수로 인식 안 됨.**
- wger 목록은 같은 선정 벽을 "게이트 한 줄 제거"로 넘겨 탐지됐지만(실험 1), **memos는 게이트를 제거해도 선정에서 계속 탈락**한다.
- "선정 통과시키는 값-하드코딩 변종"은 **미검증** — 통과해도 판정(소유권)에서 오탐이라 땜질.
- **근본 해결은 엔진/외부 영역** (이름 무관 소유 식별자 자동발견 + 소유권 비교). → `../issue-38/improvement.md`의 ②외부검증/③엔진 트랙.

---
*근거: baseline `../baseline/runs/20261021-memos090-har/results.csv` (memos 36). 실험 실측 `test-templates/README.md`·`test-templates/results/exp2-3-memos-all-skipped/`. 템플릿 `test-templates/LIST_BOLA_PROBE_*.yaml`. 원인분석 `../issue-38/`.*
