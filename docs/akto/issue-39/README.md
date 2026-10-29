# 이슈 #39 — Akto 개선 전후 평가 설계

우리 HAR per-case 실측 **정답 66건**(wger 2.4 30 + Memos 0.9.0 36)으로 **개선 전후의 검사 범위·놓침·오탐을 비교**하는 평가를 설계하고, 개선안(이슈 #38)을 적용하면 "개선 후" 수치를 같은 표에 채운다.

> **범위 주의:** 이슈 #39 본문은 팀 baseline 범위인 **96건**(wger 2.4+2.5 60 + Memos 36)으로 적혀 있으나, 우리가 실제로 돌린 HAR per-case 런은 **wger 2.4(30) + Memos(36) = 66건**이다. 이 문서는 **66 실측** 기준으로 채운다. (96로 맞출지는 팀과 조율)
> 개선안의 **무엇을 적용하는가**는 [`../issue-38/improvement.md`](../issue-38/improvement.md). 그게 실제로 되는지(YAML로 탐지 가능한지)는 아래 **test-templates/** 로 실험한다.

## 요약 및 결론

**한 일:** wger 2.4(30) + memos 0.9.0(36) = **66건**을 HAR per-case로 Akto에 돌려 **개선 전후를 실측 비교**하고, 개선안(YAML 템플릿 수정)이 실제로 통하는지 검증했다.

**핵심 수치 (합친 66):**

| 지표 | 개선 전 | 개선 후 (①YAML 실측) |
| --- | --- | --- |
| 재현율 | 36.4% (8/22) | **63.6%** (14/22) |
| 정밀도 | 44.4% (8/18) | **58.3%** (14/24) |
| 놓침 FN | 14 | **8** |
| 오탐 FP | 10 | 10 (변화없음) |

**✅ YAML로 해결됨**
- **wger 목록형 BOLA 미탐 6건 → 정탐.** 선정 게이트 한 줄(`private_variable_context: gt 0`)만 제거하니 선정 통과 → 탐지. **판정 수정 불필요.** (상세 [`experiment-1-wger-result.md`](experiment-1-wger-result.md) · 근거 [`result-summary/`](result-summary/))

**❌ YAML 템플릿으로는 무리 — "판정(소유권)"의 한계**
- **wger 단건 자기조회 오탐 4건(FP):** "요청자 == 소유자"를 가려야 하는데, 요청자 신원 id를 YAML이 토큰에서 못 꺼내고 응답에 소유자 정보도 없음 → 비교 불가.
- **memos 목록형 미탐 8건(FN):** 선정이 **이름 불일치 + 식별자 없음 + 공개읽기 인증 미인식**으로 여러 겹 막히고, 통과시켜도 `creatorId` 소유자와 요청자를 대조할 수단이 없음.
- **memos 단건 오탐 6건(FP):** wger 단건과 동일한 판정 한계.
- → 요청자 신원을 얻어 객체 소유자와 대조하는 일이 **Akto YAML 연산자에 없어, 엔진 수정 또는 외부 검증이 필요.** (소스 확인: [`experiment-2-memos-result.md`](experiment-2-memos-result.md) §5-1)

**한 줄:** **"선정(게이트)" 문제는 YAML로 풀리지만, "판정(소유권 비교)" 문제는 YAML 범위 밖(엔진/외부)이다.**

> **BOLA를 제대로 잡으려면 뭐가 필요한가**는 상위 종합 문서로 정리: [`../bola-detection-considerations.md`](../bola-detection-considerations.md)

## 1. 지표 정의

- **검사 / 미검사**: 템플릿이 실행됐나(검사) vs 선정에서 제외됐나(미검사·Skip).
- **놓침(FN)**: 정답 BOLA인데 탐지 못 함(정상/미검사).
- **오탐(FP)**: 정답 정상인데 경고.
- **재현율** = TP / (정답 BOLA), **정밀도** = TP / (경고 총수).

## 2. 개선 전 — baseline 수치 (우리 실측 66)

| 항목 | 값 |
| --- | --- |
| 정답 BOLA 22 — 탐지(TP) / 놓침(FN) | **8 / 14** |
| 정답 정상 44 — 오탐(FP) / 무오탐(정상·미검사) | **10 / 34** |
| 검사 / 미검사 | **36 / 30** |
| 재현율 (TP / BOLA 22) | **36.4%** (8/22) |
| 정밀도 (TP / 경고 18) | **44.4%** (8/18) |

내역: wger 2.4(30) TP8·FP4·FN6·TN12 / Memos(36) TP0·FP6·FN8·TN6·NA16.
놓침 14 = 목록형 BOLA 전부(wger 6 + memos 8). 오탐 10 = 단건 자기조회/정당조회(wger 4 + memos 6).
*근거: [`../baseline/runs/20261020-wger24-har/results.csv`](../baseline/runs/20261020-wger24-har/results.csv), [`../baseline/runs/20261021-memos090-har/results.csv`](../baseline/runs/20261021-memos090-har/results.csv).*
*(검사/미검사는 wger·memos 러너의 TN/NA 분류 차이로 ±있음 — 목록 정상 케이스를 wger는 TN, memos는 NA로 집계. 재현율·놓침·오탐은 영향 없음.)*

## 3. 개선 후 — 수치 (실험 후 기입)

| 지표 | 개선 전 | 개선 후 (①YAML, 실측) | 개선 후 (②외부검증, 미실험) |
| --- | --- | --- | --- |
| 놓침 FN | 14 | **8** | (예상) 8↓ |
| 오탐 FP | 10 | **10** (변화없음) | (예상) 10↓ |
| 재현율 | 36.4% (8/22) | **63.6%** (14/22) | — |
| 정밀도 | 44.4% (8/18) | **58.3%** (14/24) | — |

- **①YAML 실측 내역:** wger 목록 FN 6건 → 0 (해결), memos 목록 FN 8건 → 8 (YAML로 미해결). 오탐 FP 10(wger 4 + memos 6)은 YAML 수정 범위 밖이라 그대로.
- **②외부검증/엔진**은 FP(소유권 판정)·memos까지 손대는 트랙이나 **아직 실험 안 함(예상)**.

>   **wger 실측 확정 (전체 30건, 2026-10-23):** REPLACE_AUTH_TOKEN에서 `private_variable_context` 게이트 한 줄 제거 = 프로브. 개선 전(기존 5종) 8/4/6/12(57.1%/66.7%) → 개선 후(5종+프로브 6종) **14/4/0/12 (100%/77.8%)**. 두 런 모두 **동일 환경·전체 30건 실측**(더 이상 추정 아님). 목록 BOLA 6건 전부 FN→TP, FP 4는 그대로. (상세: [`experiment-1-wger-result.md`](experiment-1-wger-result.md))
>
> **memos 실측 (YAML 해결 실패):** memos 목록 BOLA 8건은 프로브 3종 모두 Skip — 공개읽기+쿼리변조라 토큰스왑/코퍼스fuzz 틀이 안 맞음. YAML로는 못 풀고 엔진/외부 필요. (상세: [`experiment-2-memos-result.md`](experiment-2-memos-result.md))

> **수치는 두 앱(wger·Memos)과 해당 실행 조건에서만 주장한다.**

## 4. 테스트 환경

- [`test-templates/`](test-templates/) — "YAML로 목록 BOLA가 되나" 실험용 템플릿 + 결과 기록. (issue-38에서 가져옴)
| [`experiment-1-wger-result.md`](experiment-1-wger-result.md) | **실험 1 결과** — wger 목록 BOLA 선정게이트 제거로 해결 (원래→문제→고친부분→해결) | #2 |
| [`experiment-2-memos-result.md`](experiment-2-memos-result.md) | **실험 2 결과** — memos 목록 BOLA, YAML 템플릿으로 해결 실패 (원인→시도3종→정직한 YAML 가능성 평가) | #2 |
- **실험 1** = `LIST_BOLA_PROBE_no_private_gate.yaml` (REPLACE_AUTH_TOKEN에서 선정게이트만 제거) → 선정만 통과시키면 잡히나 vs 공개목록 오탐나나.
- 실행은 Akto + HAR 파이프라인(`CCIT/wger-akto (har)/`)에서. 결과가 나오면 §3 표를 채운다.

## 상태

- ✅ 평가 설계·지표·baseline(§1~2, 66 실측)
- ✅ 실험 1 (wger 목록) — **전체 30건 실측**: 개선 전 5종 → 개선 후 6종, FN 6→0, 재현율 57.1%→100% / 정밀도 66.7%→77.8%
- ✅ 실험 2 (memos 목록) — **YAML 해결 실패 실측**: 프로브 3종 전부 Skip (공개읽기+쿼리변조 틀 불일치)
- ⬜ 오탐(FP)·memos 해결 — ②외부검증/③엔진 트랙 (미실험)
