# Akto BOLA 탐지 한계 분석 — memos · wger (Skip/오탐 원인별 분류)

> 범용 스캐너(Akto)가 **왜 오탐(FP)을 내고, 왜 진짜 취약점을 Skip(놓침)하는지**를
> memos(0.9.0)와 wger(2.4) 두 대상에서 원인별로 정리.
> 모든 조건·줄번호는 **우리가 Akto에 import한 템플릿 YAML(최신본)** 원문으로 확인함.

---

## 0. 한눈에 보는 결과

| 대상 | 템플릿 | 결과 | 핵심 |
| --- | --- | --- | --- |
| **memos 0.9.0** | BOLA 5종 | 진짜 취약점(`GET /api/memo?creatorId=&visibility=PRIVATE`) **전부 Skip**, `POST /api/memo`에서 **오탐 1건** | 쿼리 안 먹는 POST에 오탐, 쿼리 먹는 GET은 놓침 |
| **wger 2.4** | BOLA 5종 | 단건조회 BOLA **8건 탐지(TP)**, 자기조회 **4건 오탐(FP)**, 목록조회 BOLA **6건 놓침(FN)** | 경로에 id 있는 단건만 잡고, id 없는 목록형 BOLA는 놓침 |

---

## 1. 오탐(FP) — 원인별

오탐은 memos와 wger가 **성격이 완전히 다름.**

### 1-A. memos — ParameterPollution 오탐 (가짜 취약점)

- **공격**: `POST /api/memo?visibility=PUBLIC` (생성 요청에 쿼리 주입)
- **생성(POST) 핸들러에는 URL 쿼리를 읽는 코드가 아예 없음** → 주입값 **무시** → 정상 생성 후 **200 OK**
- 그런데 ParameterPollution 판정조건 3개를 다 충족:
  1. 응답 2xx
  2. 응답 본문 비어있지 않음
  3. **응답이 원본과 20% 넘게 다름** (`percentage_match: lt 80`)
- **오탐이 나는 메커니즘**: 생성 요청이라 **호출마다 새 메모(새 `id`·시각)를 반환** → 응답이 원본과 달라짐 → 조건 3 충족 → Akto가 "다른 객체 접근 = BOLA"로 오해
- 실제론 본인이 메모 하나 더 만든 것뿐(`creatorId`=본인) → **권한 침해 없음 = 가짜 오탐**

### 1-B. wger — REPLACE_AUTH_TOKEN 오탐 (자기조회)

- **대상**: `GET /api/v2/{nutritionplan|meal}/{id}/nutritional_values/` — 본인이 **자기 데이터** 조회 (예: alice→alice, gold=NORMAL)
- 이 엔드포인트 **자체가 실제로 취약**(단건 BOLA). Akto는 **잡아둔 요청의 auth 토큰을 공격자(role) 것으로 교체**해 재요청 → 공격자도 피해자 데이터를 **200으로 받음** → 취약 판정
- 그런데 **자기조회 케이스**(본인이 본인 것 조회, gold=NORMAL)를 검사할 때도 Akto는 똑같이 토큰을 교체함 → 공격자가 성공 → **알림**
- 즉 **요청 자체는 정상**인데 **엔드포인트가 취약해서** 플래그가 뜸. 벤치마크는 "이 요청이 공격이냐"를 **요청 단위로 채점**하므로, gold=정상인데 Akto=BOLA → **오탐(FP)으로 집계**됨
- **memos 오탐과의 차이**: memos는 취약점이 **아예 없는데** 잡은 "가짜 신호", wger는 **취약점은 진짜지만 그 케이스 요청이 공격이 아니라서** 오탐
- 해당 케이스: wger-001, 002, 012, 013 (4건)

---

## 2. Skip / 놓침 — 원인별 분류

Akto는 템플릿마다 **`api_selection_filters`(선정 필터)** 를 먼저 보고, 조건 불충족 시 **실행 자체를 안 함(Skip)**.
화면 메시지: `failed to satisfy api_selection_filters block`. (취약/안전 판정이 아니라 "내 대상 아님"으로 거른 것)

### 원인 ① 파라미터 **이름**이 user-id 패턴에 안 맞음 → `ADD_USER_ID`, `FUZZ_USER_ID`

| 템플릿 | 선정 조건 (import본 줄) | 왜 탈락 |
| --- | --- | --- |
| ADD_USER_ID | `param_context: param: user\|customer` (86–87행) | 파라미터 이름에 `user`/`customer` 글자 없음 |
| FUZZ_USER_ID | `or:` 블록 — req/query 파라미터 **이름**이 user-id 정규식(`UserId\|user_id\|username\|account_id\|customer_id`…) 매칭 (77–87행) | 이름이 목록에 없음 |

- **memos**: 소유자 키가 `creatorId`, 권한 키가 `visibility` → 둘 다 패턴 밖 → **Skip**
- **wger**: 식별자가 **경로**(`/{id}/`)에 있고 user/customer류 **파라미터 이름이 없음** → 단건·목록 **모두 Skip**

### 원인 ② 요청에 **private 변수(식별자)가 0개** → `REPLACE_AUTH_TOKEN`, `PARAMETER_POLLUTION`  ★목록형 BOLA 놓침의 핵심

| 템플릿 | 선정 조건 (import본 줄) |
| --- | --- |
| REPLACE_AUTH_TOKEN | `private_variable_context: gt 0` (81–82행) |
| PARAMETER_POLLUTION(Custom) | `private_variable_context: gt 0` (72–73행) |

Akto가 "private 변수"로 인식해야 선정됨(민감 식별자가 요청에 있어야 함).

- **memos `GET /api/memo`**: 요청에 private 변수 0개 → **Skip** (→ 진짜 취약점 놓침)
- **wger 단건 `/{id}/`**: 경로의 **`{id}`가 private 변수로 인식됨** → 선정 통과 → **REPLACE_AUTH_TOKEN이 실제로 탐지(TP)** ✅
- **wger 목록 `/repetitions-config/`, `/max-repetitions-config/`**: 경로·요청에 식별자 없음 → private 변수 0개 → **Skip** (→ 목록 BOLA 6건 놓침(FN))

> **이게 단건은 잡고 목록은 놓치는 결정적 이유.** 목록형 BOLA는 "남의 데이터"가 **응답**엔 섞여 나오지만 **요청**엔 식별자가 없어, 요청만 보는 선정 필터를 통과하지 못함.

### 원인 ③ URL에 **버전 경로**가 없음 → `OLD_VERSION`

| 템플릿 | 선정 조건 (import본 줄) |
| --- | --- |
| BOLA in old api versions(Custom) | `url: regex "v([2-9]\d*\|\d{2,})/"` (71–72행) |

- **memos `/api/memo`**: 버전 경로 없음 → **Skip**
- **wger `/api/v2/...`**: **`/v2/`가 있어 선정은 통과 → 실행됨.** 단, v2→v1 다운그레이드 시 wger엔 v1이 없어 실패 → **무탐(SECURED, 알림 없음)**

### 원인 ④ (memos 전용) auth check 실패

- `GET /api/memo`는 **비로그인에도 200**(공개 메모)을 줘서 Akto가 "인증 안 걸린 엔드포인트"로 보고 Skip
- 역설적으로 그 **비로그인 200 자체가 취약 신호**인데, 룰은 대상에서 제외

---

## 3. 템플릿 × 대상 매트릭스 (실측)

| 템플릿 (id) | memos `GET /api/memo` | wger 단건 `/{id}/` | wger 목록 (id 없음) |
| --- | --- | --- | --- |
| ADD_USER_ID | Skip (이름 불일치) | Skip (이름 불일치) | Skip (이름 불일치) |
| FUZZ_USER_ID | Skip (이름 불일치) | Skip (이름 불일치) | Skip (이름 불일치) |
| REPLACE_AUTH_TOKEN | Skip (private 변수 0) | **탐지 (ALERT)** | Skip (private 변수 0) |
| PARAMETER_POLLUTION(Custom) | Skip (GET), 단 `POST`에서 **오탐** | 실행·무탐 | Skip (private 변수 0) |
| OLD_VERSION(Custom) | Skip (버전경로 없음) | 실행·무탐 (v1 없음) | 실행·무탐 (v1 없음) |

*wger 단건 결과는 실제 공격 케이스(TP)와 자기조회 케이스(FP)가 **같은 엔드포인트라 동일**하게 나옴 → 그래서 자기조회가 오탐으로 집계.*

---

## 4. 핵심 결론

- 범용 BOLA 룰은 **요청에 "식별자(private 변수)"나 "user-id류 파라미터 이름"이 있어야** 선정됨.
- 그래서 **단건조회(경로에 `{id}`)** 는 잡지만, **목록조회형 BOLA**(요청엔 식별자 없이 응답에 남의 데이터가 섞여 나오는 유형)는 **선정 단계에서 걸러져 검사조차 못 함**.
- memos의 `creatorId`·`visibility` 설계, wger의 목록 엔드포인트가 모두 이 사각지대에 해당 → **일반 스캐너가 구조적으로 못 잡는 BOLA**가 존재함을 실증.

---

## 출처

**템플릿 (우리가 Akto에 import한 YAML 최신본 — `CCIT/memos-akto/docs/akto-bola-templates/`)**

| 파일 | id |
| --- | --- |
| `IDOR by adding user id in query params.yaml` | `ADD_USER_ID` |
| `BOLA by Accessing Existing User Data Through User ID Fuzzing.yaml` | `FUZZ_USER_ID` |
| `BOLA by changing auth token.yaml` | `REPLACE_AUTH_TOKEN` |
| `BOLA by HTTP Parameter Pollution(Custom).yaml` | `PARAMETER_POLLUTION_CUSTOM_*` |
| `BOLA in old api versions(Custom).yaml` | `REPLACE_AUTH_TOKEN_OLD_VERSION_CUSTOM_*` |

*커스텀 2종의 id 뒤 숫자(import 타임스탬프)는 인스턴스마다 다름 — 내 Akto: `…_1792114462`, `…_1792114320`. 조건·줄번호는 위 YAML 원문 기준.*

**Akto 공식 문서**
- Skipped test cases — 메시지 의미(`api_selection_filters` 실패 / `authentication check` 실패)
- Contexts — `param`은 파라미터 **이름(key)** 매칭(값 아님)

**실측 데이터**
- memos: Skipped 스크린샷(06) + 공격/원본 응답 evidence
- wger 2.4: 30케이스 per-case Akto 결과(`private/<case>/completed.json`의 템플릿별 VULNERABLE/SECURED/SKIPPED)
