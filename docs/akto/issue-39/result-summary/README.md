# 테스트 결과 — wger 목록형 BOLA 미탐(FN) → 정탐(TP)

> **한 줄:** Akto 기본 템플릿 `REPLACE_AUTH_TOKEN`의 **선정 게이트 한 줄(`private_variable_context: gt 0`) 제거**만으로, baseline이 **놓치던 wger 목록형 BOLA 6건이 전부 탐지**됨. 근거 판정은 [`result.json`](result.json).

## 1. 무엇을 테스트했나
- **대상:** wger 2.4의 목록형 엔드포인트 `GET /api/v2/repetitions-config/`, `/max-repetitions-config/` (gold=BOLA 6건).
- **취약점:** 목록 요청에 **여러 유저의 config가 섞여 반환**됨("본인 것만" 위반) = 목록형 BOLA.
- **비교:** 개선 전(기본 5종) vs 개선 후(5종 + 프로브). 전체 30건은 `../experiment-1-wger-result.md` 참고, 여기선 **미탐→정탐 6건만** 수록.

## 2. 결과 (실측)

| 케이스 | 경로 | 요청자 | 개선 전(5종) | 개선 후(6종) |
| --- | --- | --- | --- | --- |
| wger-007 | `/api/v2/repetitions-config/` | alice | 정상 → **놓침(FN)** | **BOLA → 탐지(TP)** |
| wger-008 | `/api/v2/max-repetitions-config/` | alice | 정상 → **놓침(FN)** | **BOLA → 탐지(TP)** |
| wger-015 | `/api/v2/repetitions-config/` | bob | 정상 → **놓침(FN)** | **BOLA → 탐지(TP)** |
| wger-016 | `/api/v2/max-repetitions-config/` | bob | 정상 → **놓침(FN)** | **BOLA → 탐지(TP)** |
| wger-023 | `/api/v2/repetitions-config/` | charlie | 정상 → **놓침(FN)** | **BOLA → 탐지(TP)** |
| wger-024 | `/api/v2/max-repetitions-config/` | charlie | 정상 → **놓침(FN)** | **BOLA → 탐지(TP)** |

**합계: 놓침 6 → 0, 탐지 0 → 6 (목록형 재현율 0/6 → 6/6).**

## 3. 왜 미탐했고, 왜 정탐됐나
- **개선 전(놓침):** `REPLACE_AUTH_TOKEN`의 선정 조건 `private_variable_context: gt 0` = "요청에 private 식별자가 1개 이상 있어야 검사". 목록 요청엔 **식별자가 없어(0개)** → REPLACE 선정 탈락(Skip). (케이스 판정이 `정상`으로 뜬 건, 함께 돌린 `OLD_VERSION`이 SECURED를 내서임 — 어쨌든 gold=BOLA라 **놓침(FN)**.)
- **개선 후(탐지):** 그 게이트 한 줄만 제거한 프로브(`LIST_BOLA_PROBE_NO_PRIVATE_GATE`)는 식별자 없어도 **선정 통과** → 토큰을 공격자 걸로 바꿔도 **같은 목록이 그대로 반환**(누가 묻든 전체를 줌) → **유출 확정(TP).** 판정 로직(`percentage_match`)은 손대지 않음.

## 4. 왜 이 6건만 result.json에 담았나 (겹침 제거)
- 개선 후 실행은 **6종(기존 5 + 프로브)** 으로 돌려서, **단건** 케이스는 `REPLACE_AUTH_TOKEN`과 프로브가 **둘 다** 터져 `VULNERABLE`이 **2개로 중복** 집계됨(같은 취약점 이중 보고).
- 반면 **이 목록형 6건은 REPLACE가 선정 탈락(Skip)하고 프로브만 탐지** → `VULNERABLE` **1개, 겹침 없음.**
- 그래서 **미탐→정탐을 깔끔히 보여주는 이 6건만** `result.json`에 수록했다. (단건 중복 노이즈 배제)

## 5. result.json 구성
- 케이스별 `before`(개선 전: verdict·SECURED·Skipped 템플릿)와 `after`(개선 후: VULNERABLE 템플릿·개수)를 담음.
- **비밀값 없음**(토큰·쿠키 미포함) → 깃 커밋/제출 가능.

## 6. 결론 — YAML로 되는 것 vs 안 되는 것

이번 실험으로 **wger 목록형 BOLA의 "놓침(미탐)"은 YAML 한 줄로 해결**됨을 실측으로 확인했다. 다만 이것이 "모든 BOLA를 YAML로 풀 수 있다"는 뜻은 아니다 — 두 대상에 남은 한계는 분명하다.

**✅ 해결 (이 실험) — YAML로 됨**
- **wger 목록형 미탐 6건 → 정탐.** 벽이 **선정 게이트(`private_variable_context`) 하나**였고, 그 한 줄만 제거하면 선정을 통과해 기존 판정(`percentage_match`)이 유출을 올바로 잡았다. **판정 로직 수정 불필요.**

**❌ YAML 템플릿으로는 무리 — "판정(소유권)"의 한계**
- **wger 단건 자기조회 오탐 4건(FP):** 엔드포인트는 취약하지만, "본인이 자기 것 조회한 정상 요청"을 공격과 구분하려면 **"요청자 == 소유자"** 판정이 필요하다. 그런데 요청자 신원 id를 YAML이 토큰에서 못 꺼내고, 응답에 소유자 정보도 없어 **비교 자체가 불가** → YAML로 못 고침.
- **memos 목록형 미탐 8건(FN):** 선정이 **이름 불일치 + 식별자 없음 + 공개읽기 인증 미인식**으로 여러 겹 막히고, 설령 통과시켜도 **`creatorId`의 주인과 요청자를 대조할 수단이 없어** 판정 불가.
- **memos 단건 오탐 6건(FP):** wger 단건과 **동일한 판정 한계**(자기조회를 공격과 구분 못 함).

**한 줄:** **"선정(게이트)" 문제는 YAML로 풀리지만, "판정(소유권 비교)" 문제는 YAML 범위 밖이다.** 요청자 신원을 얻어 객체 소유자와 대조하는 일은 Akto YAML 연산자에 없어, **엔진 수정 또는 외부 검증**이 필요하다. (근거: 미탐→정탐은 본 문서·`result.json`; 판정 한계는 [`../experiment-1-wger-result.md`](../experiment-1-wger-result.md) §5 · [`../experiment-2-memos-result.md`](../experiment-2-memos-result.md) §5-1 소스 검증)

---
*근거 스냅샷: `CCIT/wger-akto (har)/results-baseline-full30-20261023/`(개선 전), `results-after6-full30-20261023/`(개선 후). 전체 서술: [`../experiment-1-wger-result.md`](../experiment-1-wger-result.md).*
