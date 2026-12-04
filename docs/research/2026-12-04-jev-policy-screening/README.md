# ARTEX 자료로 본 Jev 1차 선별: 정답표 채점, 규칙 필터, 정책 제공 재실행

**규칙 필터 → ID 불일치는 바로 2차 LLM → 나머지에 정책을 넣은 Jev 순서로 하면 656건 중 63~64건만 2차 LLM으로 가고 BOLA 33건은 모두 남는다.** 정책 없이 Jev만 쓰면 624건이 남는다.

- 원본 실행(Jev 1.14.0·SemIf 656건): [../2026-12-04-jev-artex/](../2026-12-04-jev-artex/README.md) (#293)
- 정답표(정상 584·보류 39·BOLA 33): [../2026-12-04-artex-ground-truth/](../2026-12-04-artex-ground-truth/README.md) (#302)
- 아래 채점은 모두 보류 39건을 뺐다. 정답표의 정책 구분(공개·본인 범위·소유자 전용)은 사람이 정한 것이고 검수 전이다.
- 재현에는 비공개 원문이 필요하다(`ISSUE214_PRIVATE_RAW`). `jev_policy_run.py prepare`는 가명 salt를 새로 뽑으므로 다시 돌리면 `jev-policy/requests.jsonl`이 바뀐다. 커밋된 결과는 그 파일 기준이다.

## 기존 Jev·SemIf 결과 채점 (보류 39건 제외, 617건)


기존 실행 결과만 사용했다. 모델 추가 호출 0회. 코드: [score_models.py](score_models.py), 결과: [model-scores.json](model-scores.json).

| 기준 | Jev 1.14.0 | SemIf + Qwen3-4B |
|---|---:|---:|
| suspect만 탐지로 볼 때 재현율 | 5/33 (15.2%) | 33/33 (100%) |
| 같은 기준 정밀도 | 5/42 (11.9%) | 33/617 (5.3%) |
| 같은 기준 정상 오탐률 | 37/584 (6.3%) | 584/584 (100%) |
| suspect+insufficient를 검토 대상으로 볼 때 재현율 | 33/33 (100%) | 33/33 (100%) |
| 같은 기준 검토 대상 수 | 585/617 | 617/617 |
| BOLA를 normal로 놓친 수 | 0 | 0 |

해석: Jev는 BOLA를 normal로 놓친 적이 없지만 BOLA 33건 중 28건을 insufficient로 답했다. normal로 걸러낸 32건은 모두 실제 정상이다. 즉 Jev가 줄여주는 검토량은 617건 중 32건(5.2%)이다. SemIf 설정은 전부 suspect라 거르는 효과가 없다.

## 2차 LLM 전 규칙 필터 (모델 호출 0회)

정답 라벨을 쓰지 않고 상태 코드·경로·응답 데이터 유무만으로 거른 뒤, 남은 요청을 정답표와 대조했다. 코드: [prefilter.py](prefilter.py), 결과: [prefilter-result.json](prefilter-result.json).

| 단계 | 제외 | 그중 BOLA |
|---|---:|---:|
| 1. 2xx가 아닌 응답 | 350 | 0 |
| 2. 공개·본인 범위 엔드포인트 | 167 | 0 |
| 3. 객체 데이터 없는 2xx 응답 | 30 | 0 |
| 2차 LLM으로 가는 요청 | **109** | **33** |

Jev만 쓰면 624건, 규칙만 쓰면 109건이다. 규칙 뒤에 Jev를 붙여도 109건 그대로다. 규칙을 통과한 요청 중 Jev가 normal로 거른 것이 0건이다. 1단계는 정답표 기준과 같은 원리라 BOLA 0건 누락은 독립 증거가 아니다. 2단계 정책표는 앱마다 사람이 정해야 한다.

## 규칙 통과 109건에 정책·요청자 신원을 넣어 Jev 재실행 (2026-12-04)

기존 실행과 같은 모델(jev-1.14.0)·가명화·직전 3건 문맥·선택지 기준을 썼다. 바꾼 것은 `state.policy`(엔드포인트 접근 규칙과 소유자 위치), `state.ownership`(같은 실행 자기 조회로 확인한 요청자 가명 ID), 지시문의 "정책 미제공" 문장뿐이다. 109건 호출, 입력 257,518토큰, 예상 $0.0108. 코드: [jev_policy_run.py](jev_policy_run.py), 결과: [jev-policy/results.jsonl](jev-policy/results.jsonl).

같은 109건의 정답 대비 비교:

| 정답 → Jev 답 | 정책 없음(기존) | 정책 제공 |
|---|---:|---:|
| BOLA → suspect | 5 | 18 |
| BOLA → insufficient | 28 | 14 |
| BOLA → normal (놓침) | 0 | **1** |
| 정상 → normal | 0 | 37 |
| 정상 → suspect/insufficient | 39 | 2 |
| 보류 → normal / suspect / insufficient | 0 / 4 / 33 | 8 / 8 / 21 |

- 정상 39건 중 37건을 normal로 걸렀다. suspect 18건은 모두 실제 BOLA다(정상 오탐 0).
- 놓친 1건(`88d3bc8a6b710255c811f2c888ed746c`, dvapi 노트 B2→A): 요청자 가명과 노트 대상 가명이 달랐는데 normal 0.54로 답했다. 입력에 판단 근거가 있었는데 모델이 틀린 경우다.
- vulnshop `/api/users/{id}` BOLA 20건 중 12건은 여전히 insufficient다.
- 전체 파이프라인: 656 → 규칙 109 → Jev normal 제외 후 63건(BOLA 32, 보류 29, 정상 2)이 2차 LLM으로 간다.
- 한계: 요청자 신원은 같은 실행의 자기 조회에서 가져왔고, 그 조회가 대상 요청보다 나중인 경우도 있다(사후 평가 조건). 정책표는 사람이 정한 것이다. 1회 실행이라 응답 변동은 측정하지 않았다.

### 반복 실행과 ID 불일치 규칙 (같은 109건, 2회 추가 = 총 3회, 추가 $0.0216)

코드: [id_mismatch_rule.py](id_mismatch_rule.py), 결과: [jev-policy-stability.json](jev-policy-stability.json).

- 3회 모두 같은 입력·같은 가명. 109건 중 14건(13%)의 답이 회차마다 달랐다. BOLA 8, 정상 2, 보류 4건. BOLA 쪽 흔들림은 suspect↔insufficient 사이라 검토 대상 여부는 바뀌지 않았다.
- 놓친 1건(`88d3bc8a...`)은 3회 모두 normal로 답했다. 우연이 아니라 일관된 오답이다.
- ID 불일치 규칙(모델이 본 가명 입력에서 요청자 가명 ≠ 정책상 소유자 위치의 가명이면 무조건 2차 LLM): 33건을 걸렀고 33건 모두 BOLA, 정상 0건.
- Jev + 규칙: 회차별 2차 LLM 전송 63~64건, BOLA 누락 0건. Jev만: 62~63건, 누락 1건.
- 주의: 이 규칙은 정답표의 BOLA 정의(요청자 ≠ 소유자)와 같은 비교라 33/33은 독립 증거가 아니다. 의미는 "정책표와 요청자 신원이 있으면 소유자 전용 엔드포인트는 모델 없이 판정된다"는 것이다. Jev의 몫은 정책이 없거나 소유 필드가 없는 나머지(보류 성격) 요청이다.


## 같은 109건 입력으로 로컬 SemIf와 비교 (2026-12-04)

Jev 정책 재실행에 보낸 109건 payload를 그대로 기존 SemIf 방식(Qwen3-4B Q4_K_M, 문맥 4,096토큰, 로컬 GPU)에 넣었다. 실행기는 `ap_eye.research.jev_artex semif` 그대로이고 입력만 [jev-policy/semif-input/](jev-policy/semif-input/)으로 바꿨다. 코드: [compare_semif.py](compare_semif.py), 결과: [semif-comparison.json](semif-comparison.json).

| 109건 기준 | Jev 정책 없음 | Jev 정책 제공 | SemIf 정책 없음 | SemIf 정책 제공 |
|---|---:|---:|---:|---:|
| 2차로 넘김 | 109 | 63 | 109 | 109 |
| 정상 39건 중 normal로 거름 | 0 | 37 | 0 | 0 |
| BOLA 33건 중 normal로 놓침 | 0 | 1 | 0 | 0 |
| BOLA를 suspect로 답함 | 5 | 18 | 33 | 33 |
| 1-P(normal)로 BOLA와 정상을 가르는 AUC | 0.80 | **0.98** | 0.69 | 0.54 |
| 요청시간 중앙값 | 193ms | 200ms | 1,089ms | 1,263ms |

- SemIf는 정책을 넣어도 109건 전부 suspect다. 확률 순위로도 BOLA와 정상을 거의 못 가른다(AUC 0.54, 정책 없을 때 0.69보다 낮다).
- Jev는 정책을 넣으면 순위 분리가 0.80에서 0.98로 오른다. 같은 정보를 실제로 쓰는 쪽은 Jev다.
- 한계: SemIf 프롬프트·토크나이저 계약은 고정본 그대로라 긴 정책 문장을 Jev처럼 쓰도록 맞춘 것이 아니다. 109건, 1회 실행이다.
