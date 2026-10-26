# 실험 1 결과 — wger 목록 BOLA, 선정 게이트 제거로 "놓침" 해결

> **한 줄:** Akto 기본 템플릿 `REPLACE_AUTH_TOKEN`의 **선정 조건 한 줄(`private_variable_context: gt 0`)만 제거**(순수 YAML 수정)하니, 그동안 **검사조차 안 하고 놓치던 wger 목록형 BOLA 6건이 전부 탐지**됐고 정상은 오탐 0. (단, **단건 자기조회 오탐은 이번에 실험하지 않았다 — 예상만, §5**)

---

## 1. 원래 Akto 스캔 결과 (baseline, wger 2.4 30건)

| 구분 | 수 |
| --- | --- |
| TP (탐지) / FP (오탐) / FN (놓침) / TN (정상) | **8 / 4 / 6 / 12** |
| 재현율 (TP / BOLA 14) | **57.1%** (8/14) |
| 정밀도 (TP / 경고 12) | **66.7%** (8/12) |

- **단건조회 BOLA 8건** (`/api/v2/{nutritionplan\|meal}/{id}/nutritional_values/`) → **8/8 탐지(TP)** ✅
- **단건 자기조회 4건** (본인이 자기 plan/meal 조회, 정상) → **오탐(FP)** ⚠️
- **목록조회 BOLA 6건** (`/api/v2/repetitions-config/`, `/max-repetitions-config/`) → **전부 놓침(FN)** ❌ ← 이번에 해결한 것

## 2. 뭐가 문제였나 — 목록 BOLA를 "검사조차 안 함"

- 취약점: 목록 엔드포인트가 **남의 config까지 응답에 섞어서 반환**(정책 `own configs only` 위반, CVE-2026-27835/27839). 예) alice 요청인데 `returned_ids=[1,2]` — config 2는 남의 것.
- 그런데 Akto는 이 6건을 **판정 전에 Skip**했다. 취약/안전을 "틀리게 판단"한 게 아니라 **애초에 검사 대상에서 제외**.
- **원인 (선정 단계):** `REPLACE_AUTH_TOKEN`의 선정 조건 `private_variable_context: gt 0` — "요청에 **private 변수(식별자)가 1개 이상** 있어야 선정". 단건은 경로에 `{id}`가 있어 통과하지만, **목록 요청엔 식별자가 없어 0 → Skip**. (근거: `../issue-38/skip.md` §2 원인 ②)

## 3. 어떤 템플릿의 어떤 부분을 고쳤나

- **템플릿:** `REPLACE_AUTH_TOKEN` (BOLA by changing auth token) — Akto 기본 내장
- **고친 부분:** `api_selection_filters`에서 **선정 게이트 한 줄만 제거** (공격·판정·나머지 전부 원본 동일)

```diff
 api_selection_filters:
   response_code: { gte: 200, lt: 300 }
   method: { neq: OPTIONS }
   response_payload:
     length: { gt: 0 }
     not_contains: [ Error, Unauthorized, ... ]
-  private_variable_context:          # ← 이 선정 게이트가
-    gt: 0                            #    목록을 걸러내던 유일한 벽
 execute:
   type: single
   requests:
     - req:
         - replace_auth_header: true   # 공격: 토큰 교체 (원본 그대로)
 validate:
   response_payload:
     percentage_match: { gte: 90 }     # 판정: 토큰 교체 후 응답 90%↑ 동일 (원본 그대로)
```

- 실험 템플릿 id: `LIST_BOLA_PROBE_NO_PRIVATE_GATE` ([`test-templates/`](test-templates/))
- 핵심: **판정 로직은 하나도 안 건드렸다.** 선정 게이트만 열어줬을 뿐.

## 4. 이렇게 해결됐다 (실측 — 전체 30건, 개선 전 5종 → 개선 후 6종)

| 타겟 | 결과 |
| --- | --- |
| 유출 6건 (wger-007·008·015·016·023·024) | **전부 VULNERABLE → TP 6/6** ✅ |
| 정상 4건 (wger-031·032·039·040) | **전부 SECURED → 오탐 0 (TN 4/4)** ✅ |

**왜 정탐인가:** alice 요청 응답이 [1,2]인데 **토큰을 공격자 걸로 바꿔도 [1,2]가 똑같이 나옴** = "이 목록은 누가 물어도 같은 전체를 준다 = 유저별로 안 막힘" → `own configs only` 위반을 정확히 포착. 정상(anonymous) 케이스는 토큰 바꾸면 응답이 달라져 **무경고**.

**전체 wger 2.4(30) 실측 — 동일 환경 전체 30건 재스캔 (2026-10-23):**

- **개선 전 = 기존 5종** (`ADD_USER_ID, FUZZ_USER_ID, REPLACE_AUTH_TOKEN, PARAMETER_POLLUTION_CUSTOM, OLD_VERSION_CUSTOM`)
- **개선 후 = 위 5종 + 프로브 1개 = 6종** (프로브 = REPLACE에서 게이트 한 줄 뺀 것)
- 두 런 모두 **같은 세션·토큰·환경에서 30건 전부** 실행 (케이스당 템플릿수 5 / 6 확인).

| 지표 | 개선 전 (5종) | 개선 후 (6종) |
| --- | --- | --- |
| TP / FP / FN / TN | 8 / 4 / 6 / 12 | **14 / 4 / 0 / 12** |
| 놓침 FN | 6 | **0** |
| 재현율 | 57.1% (8/14) | **100%** (14/14) |
| 정밀도 | 66.7% (8/12) | **77.8%** (14/18) |

- 목록 BOLA 6건(007·008·015·016·023·024) **전부 FN→TP**.
- **오탐 FP 4(단건 자기조회 001·002·012·013)는 그대로** — 이 수정 범위 밖(아직 미실험, §5).
- 근거 스냅샷: `CCIT/wger-akto (har)/results-baseline-full30-*`(개선 전), `results-after6-full30-*`(개선 후).

> **참고:** "프로브 추가(6종)"든 "REPLACE를 게이트제거판으로 교체(3종)"든 **수치 동일**(14/4/0/12) — 프로브가 REPLACE의 상위집합이라 케이스별 판정이 같다. 여기선 baseline 환경을 그대로 두고 프로브만 더한 **5종→6종** 실측을 싣는다.

## 5. 해결한 것 vs 아직 실험 안 한 것

| | 상태 | 비고 |
| --- | --- | --- |
| **놓침(미탐) — 목록 BOLA 6건** | ✅ **해결 (실측)** | 선정 게이트 제거(YAML 1줄). 판정 보강 불필요 |
| **오탐(FP) — 단건 자기조회 4건** | 🔬 **아직 실험 안 함 — 예상만** | 이번 실험은 **선정(놓침)만** 다뤘고 오탐은 손 안 댔다. |

**오탐에 대한 예상 (실험 전 추정):**
- 오탐은 `REPLACE_AUTH_TOKEN` 판정이 **"토큰 교체 후 응답 동일"만 보고 "본인이 자기 것 조회한 건지"를 모르기** 때문에 난다.
- 선정 게이트처럼 **YAML 한 줄로는 해결 안 될 확률이 높다**고 본다 — "요청자 == 소유자면 정상"을 판단하려면 **소유권을 신원별로 비교**해야 하는데, 앞서 Akto 소스에서 확인했듯 **YAML 판정 연산자엔 집합연산(차집합 등)이 없어서** 엔진 수정이나 외부 검증이 필요할 것으로 **예상**된다.
- → 이건 **추정일 뿐, 별도 실험으로 검증해야** 확정된다. (아직 안 함)

→ **이 실험이 실측으로 보인 것:** wger 목록 BOLA의 놓침은 **선정 게이트 하나가 유일한 벽**이었고 **엔진 코드 없이 YAML만으로** 풀린다. **오탐(판정)은 아직 실험 전이며, 예상상 YAML만으론 어려울 것으로 본다.**

*(memos 목록은 벽이 2개 — 선정 게이트 + auth check — 라 게이트만 빼선 안 됨. 별도 실험 2b에서 검증 중.)*

---
*근거: baseline `../baseline/runs/20261020-wger24-har/results.csv`. 실험 실측 `test-templates/README.md`. 원인분석 `../issue-38/skip.md`·`../issue-38/template.md`.*
