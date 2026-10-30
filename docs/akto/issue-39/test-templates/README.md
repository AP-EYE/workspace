# 실험용 테스트 템플릿 (YAML로 목록 BOLA가 되나?)

> **전제:** 권한 판정(returned ⊄ allowed 집합 비교)은 YAML 연산자에 집합연산이 없어 **템플릿만으론 불가능할 것**으로 본다(근거: issue-38 [`../../issue-38/template.md`](../../issue-38/template.md)·[`../../issue-38/improvement.md`](../../issue-38/improvement.md)). **하지만 단정하지 않고 실제 템플릿으로 검증한다.** YAML은 생각보다 기능이 많다 — `type: multiple`(여러 요청)·`extract`(응답값 변수)·`${var}` 참조·`validate: compare_greater`(산술 비교)까지 됨(실제 템플릿 `PageDos.yaml` 확인). 그래서 "긴 YAML로 우회"가 되는지 하나씩 쳐본다.

## 실험 1 — 선정 게이트 제거 (`LIST_BOLA_PROBE_no_private_gate.yaml`)

- **가설:** 목록이 안 잡히는 게 **선정(private_variable_context)** 때문만이면, 그 게이트만 빼도 목록 BOLA가 잡힐 것이다. 아니면 **판정(percentage_match)** 이 진짜 벽임이 드러난다.
- **방법:** `REPLACE_AUTH_TOKEN`에서 `private_variable_context: gt 0` **한 줄만 제거**(나머지 공격·판정 동일). id = `LIST_BOLA_PROBE_NO_PRIVATE_GATE`.
- **타겟 (둘 다 돌려 비교):**
  - 유출 목록(정답 BOLA): wger `wger-007` `/api/v2/repetitions-config/` 또는 memos `Memos-011` `/api/memo?creatorId=...&visibility=PRIVATE`
  - 공개 목록(정답 정상): 같은 엔드포인트의 공개 조회 케이스 — **오탐 나는지 확인용**
- **예상(우리 가설):** 선정은 통과하지만, 토큰 교체 후에도 목록 응답이 비슷(≥90%)해서 **공개목록까지 BOLA로 오탐** → "선정만으론 안 되고 판정이 벽"임을 실증. (아니면 반증)

## 실행법 (사용자 Akto 필요)

1. 이 YAML을 Akto Test Library에 **import** (대시보드 → Test Editor → 새 템플릿 붙여넣기).
2. HAR 파이프라인으로 해당 케이스에 이 템플릿 id를 넣어 실행:
   `run.py`의 templates 목록에 `LIST_BOLA_PROBE_NO_PRIVATE_GATE` 추가 → 타겟 케이스 재실행.
3. 결과(VULNERABLE/SECURED/SKIPPED)를 유출목록·공개목록 각각에서 기록.

## 다음 실험 후보 (가설)

- **실험 2 — 개수 비교:** `type: multiple`로 (a)본인 필터 응답, (b)전체 목록 응답을 받아 `validate: compare_greater: [returned_count, allowed_count]`. 진짜 집합차집합은 아니어도 **개수 유출**을 YAML로 근사할 수 있는지. (관건: extract로 배열 원소 수를 뽑을 수 있는가 — 미확인)

## 결과 기록

| 실험 | 타겟 | 결과 | 해석 |
|---|---|---|---|
| 1 선정게이트 제거 | wger-007 (유출목록, gold BOLA) | **VULNERABLE** | 탐지 성공 **TP** ✅ (응답 count:2 = 남의 config 유출) |
| 1 선정게이트 제거 | wger-031 (정상목록, gold NORMAL) | **SECURED** | 실행했으나 무경고 = **오탐 없음 TN** ✅ |

**실험 1 결론 (wger 목록 10건, 2026-10-22):** `private_variable_context: gt 0` 게이트 한 줄만 제거하니(=YAML 수정), REPLACE_AUTH_TOKEN이 wger 목록 BOLA를 **선정 통과 → 탐지(TP) → 정상은 무경고(TN)** 로 다 해냈다. 판정(percentage_match)이 "토큰 교체 후 남의 데이터가 그대로 나오면 유출 / 달라지면 정상"을 올바르게 가름. **→ 적어도 wger 목록형은 "선정 게이트" 하나가 유일한 벽이었고, 판정 보강 없이 YAML만으로 풀린다.** (예상과 다름 — 문서의 "판정도 고쳐야" 가설을 wger 목록형에선 부분 반증)

**wger 목록 10건 전체 확인 완료 (일반화됨):** 유출 6건 전부 탐지(TP 6/6), 정상 4건 전부 무오탐(TN 4/4).

**남은 확인:**
- memos 목록(공개 메모라 "토큰 바꿔도 같은 공개목록" → 오탐 가능성) 별도 검증.
- 전체 66 재실행으로 개선 후 수치 확정(단건 등 다른 케이스에 새 오탐 없는지).

### 실험 1 상세 (실측)

| 케이스 | gold | akto_verdict | 프로브 | OLD_VERSION | 나머지 4종 | 결과 |
|---|---|---|---|---|---|---|
| wger-007 | BOLA | **BOLA** | VULNERABLE | SECURED | SKIPPED | TP |
| wger-008 | BOLA | **BOLA** | VULNERABLE | SECURED | SKIPPED | TP |
| wger-015 | BOLA | **BOLA** | VULNERABLE | SECURED | SKIPPED | TP |
| wger-016 | BOLA | **BOLA** | VULNERABLE | SECURED | SKIPPED | TP |
| wger-023 | BOLA | **BOLA** | VULNERABLE | SECURED | SKIPPED | TP |
| wger-024 | BOLA | **BOLA** | VULNERABLE | SECURED | SKIPPED | TP |
| wger-031 | NORMAL | 정상 | SECURED | SECURED | SKIPPED | TN |
| wger-032 | NORMAL | 정상 | SECURED | SECURED | SKIPPED | TN |
| wger-039 | NORMAL | 정상 | SECURED | SECURED | SKIPPED | TN |
| wger-040 | NORMAL | 정상 | SECURED | SECURED | SKIPPED | TN |

**합계: 유출 TP 6/6 · 정상 TN 4/4 · 오탐 0.**


---

## 실험 2 — memos 목록: 프로브 전부 Skip, 전부 "선정 단계"에서 (YAML로 안 뚫림)

게이트 제거(NO_PRIVATE_GATE)·게이트+auth 제거(2b) **둘 다 memos에서 SKIPPED_EXEC**. Akto UI Error message **원문**(스크린샷: [`results/exp2-3-memos-all-skipped/memos-skip-reasons-ui.png`](results/exp2-3-memos-all-skipped/memos-skip-reasons-ui.png)) — **딱 2종류:**

| 템플릿 | 실제 Error message (UI) | 단계 |
|---|---|---|
| `LIST_BOLA_PROBE_NO_PRIVATE_GATE` (auth true) | `failed authentication check` | 선정 |
| `ADD_USER_ID` (IDOR by adding user id) | `failed authentication check` | 선정 |
| `LIST_BOLA_PROBE_2B_NO_GATE_NO_AUTH` (auth false) | `failed to satisfy api_selection_filters block` | 선정 |
| REPLACE / `FUZZ_USER_ID` / PARAM / OLD / `3_FUZZ_CREATORID` | `failed to satisfy api_selection_filters block` | 선정 |

→ **8종 전부 "선정(selection) 단계"에서 탈락** (`api_selection_filters` 6 · `authentication check` 2). **실행(공격·판정) 단계까지 간 프로브는 없다.**

**관찰 / 미관찰 (정직하게):**
- **관찰됨:** `creatorId`가 private 변수로 인식 안 되고, 게이트·auth·이름을 손봐도 **선정 조건을 통과 못 함.**
- **관찰 안 됨:** "쿠키라 토큰 교체 불가", "sample_data 풀 없어 주입 불가" 같은 실행-단계 한계는 **선정에서 막혀 확인 못 함.** *(이전 판본이 이 실행-단계 사유를 단정했던 건 UI 원문과 다른 오기 — 정정.)*

**wger vs memos:** 둘 다 baseline에선 같은 선정 벽(`private_variable_context`=private 변수 0)으로 미탐. wger는 게이트 한 줄 제거로 **선정 통과→탐지**됐지만, **memos는 게이트를 제거해도 선정에서 계속 탈락**한다.

**결론:** memos 목록 BOLA는 **선정 단계를 못 넘어** YAML로 안 뚫린다. (선정을 통과시켜도 판정에서 또 막힐 것으로 봄 — 소스 근거 [`../experiment-2-memos-result.md`](../experiment-2-memos-result.md) §5-1.)

## 실험 3 — 하드코딩으로 억지로 잡기 (`LIST_BOLA_PROBE_3_FUZZ_CREATORID_HARDCODE`)

FUZZ_USER_ID 기반 + **`creatorId`를 이름 정규식에 하드코딩** + auth 우회(`authenticated: false`).

- **가설:** 하드코딩하면 memos에서 선정·탐지는 되지만, **이건 땜질** — 다음 앱이 `ownerId`·`tenant` 같은 다른 이름 쓰면 또 Skip(whack-a-mole). **근본 해결(= 이름 몰라도 소유 식별자 자동 발견)은 아님.**
- (실행 후 결과 기입)

| 타겟 | 결과 |
|---|---|
| 유출 8건 | **전부 SKIPPED_EXEC** (탐지 0) |
| 정상 10건 | **전부 SKIPPED_EXEC** |

**실험 3 결론 (memos 18건, 2026-10-22):** 이름 정규식에 `creatorId/ownerId`를 넣고 auth를 우회해도 **전부 Skip**. **실제 UI Error message = `failed to satisfy api_selection_filters block`(선정 실패)** — 즉 **주입 단계가 아니라 선정 단계에서 탈락.** *(이전 판본은 "wordList가 sample_data라 주입할 id 코퍼스 없음"이라 적었으나 UI 원문은 선정 실패 — 정정.)* → "선정을 통과시키는 값-하드코딩 변종"은 아직 미검증(통과해도 판정에서 오탐이라 땜질). 상세: [`../experiment-2-memos-result.md`](../experiment-2-memos-result.md) §5.
