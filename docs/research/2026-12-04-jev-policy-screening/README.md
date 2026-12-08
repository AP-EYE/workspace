# ARTEX 자료로 본 Jev 1차 선별: 정답표 채점, 규칙 필터, 정책 제공 재실행

**규칙 필터 → ID 불일치는 바로 2차 LLM → 나머지에 정책을 넣은 Jev 순서로 하면 656건 중 66~67건만 2차 LLM으로 가고 BOLA 35건은 모두 남는다.** 정책 없이 Jev만 쓰면 624건이 남는다.

- 원본 실행(Jev 1.14.0·SemIf 656건): [../2026-12-04-jev-artex/](../2026-12-04-jev-artex/README.md) (#293)
- 정답표(정상 611·보류 10·BOLA 35): [../2026-12-04-artex-ground-truth/](../2026-12-04-artex-ground-truth/README.md) (#302)
- 아래 채점은 모두 보류 10건을 뺐다. 정답표의 정책 구분(공개·본인 범위·소유자 전용)은 사람이 정했고 #302 리뷰에서 앱 소스와 대조했다.
- 재현에는 비공개 원문이 필요하다(`ISSUE214_PRIVATE_RAW`). `jev_policy_run.py prepare`는 가명 salt를 새로 뽑고 `--out requests-new.jsonl`처럼 새 파일에 쓴다. 공개 요청과 SemIf 입력 사본은 #316 리뷰 뒤 경로를 다시 가명화했다. 기존 결과는 실행 당시 입력의 해시(`original_payload_sha256`)로 대조할 수 있다. 가명화 후 모델은 재호출하지 않았다. [검증 결과](../2026-12-04-jev-artex/verification.json)

2026-12-06 갱신: #302 리뷰로 정답표가 바뀌었다(BOLA 33→35, 보류 39→10). 정책표에서 `/api/cart`·`/api/orders`·`/api/transactions`를 본인 범위에서 빼고 dvapi GET `/api/login`을 공개 자원에서 빼서, 규칙 통과 요청이 109건에서 127건으로 늘었다. 늘어난 18건만 같은 실행기로 Jev 3회(추가 $0.0049)와 SemIf 1회를 돌렸다. 기존 109건 입력과 결과는 그대로 두고 합쳐서 채점했다. 기존 109건에 준 dvapi `/api/user/{이름}` 정책 문장은 "정해지지 않음"이었고, 정답표에서는 이후 공유 허용(정상)으로 확정됐다.

## 기존 Jev·SemIf 결과 채점 (보류 10건 제외, 646건)

기존 실행 결과만 사용했다. 모델 추가 호출 0회. 코드: [score_models.py](score_models.py), 결과: [model-scores.json](model-scores.json).

| 기준 | Jev 1.14.0 | SemIf + Qwen3-4B |
|---|---:|---:|
| suspect만 탐지로 볼 때 재현율 | 5/35 (14.3%) | 35/35 (100%) |
| 같은 기준 정밀도 | 5/46 (10.9%) | 35/646 (5.4%) |
| 같은 기준 정상 오탐률 | 41/611 (6.7%) | 611/611 (100%) |
| suspect+insufficient를 검토 대상으로 볼 때 재현율 | 35/35 (100%) | 35/35 (100%) |
| 같은 기준 검토 대상 수 | 614/646 | 646/646 |
| BOLA를 normal로 놓친 수 | 0 | 0 |

해석: Jev는 BOLA를 normal로 놓친 적이 없지만 BOLA 35건 중 30건을 insufficient로 답했다. normal로 걸러낸 32건은 모두 실제 정상이다. 즉 Jev가 줄여주는 검토량은 646건 중 32건(5.0%)이다. SemIf 설정은 전부 suspect라 거르는 효과가 없다.

## 2차 LLM 전 규칙 필터 (모델 호출 0회)

정답 라벨을 쓰지 않고 상태 코드·경로·응답 데이터 유무만으로 거른 뒤, 남은 요청을 정답표와 대조했다. 코드: [prefilter.py](prefilter.py), 결과: [prefilter-result.json](prefilter-result.json).

| 단계 | 제외 | 그중 BOLA |
|---|---:|---:|
| 1. 2xx가 아닌 응답 | 350 | 0 |
| 2. 공개·본인 범위 엔드포인트 | 143 | 0 |
| 3. 객체 데이터 없는 2xx 응답 | 36 | 0 |
| 2차 LLM으로 가는 요청 | **127** | **35** |

Jev만 쓰면 624건, 규칙만 쓰면 127건이다. 규칙 뒤에 정책 없는 Jev를 붙이면 125건이다(정상 2건만 거름). 1단계는 정답표 기준과 같은 원리라 BOLA 0건 누락은 독립 증거가 아니다. 2단계 정책표는 같은 정책표를 정답표에도 쓰므로, 정책표가 틀리면 필터와 정답이 같은 방향으로 틀린다. 앱마다 사람이 정하고 소스로 검수해야 한다.

## 규칙 통과 127건에 정책·요청자 신원을 넣어 Jev 재실행

기존 실행과 같은 모델(jev-1.14.0)·가명화·직전 3건 문맥·선택지 기준을 썼다. 바꾼 것은 `state.policy`(엔드포인트 접근 규칙과 소유자 위치), `state.ownership`(같은 실행 자기 조회로 확인한 요청자 가명 ID), 지시문의 "정책 미제공" 문장뿐이다. 2026-12-04에 109건(입력 257,518토큰, $0.0108), 2026-12-06에 추가 18건(입력 38,503토큰, $0.0016)을 보냈다. 코드: [jev_policy_run.py](jev_policy_run.py), 결과: [jev-policy/results.jsonl](jev-policy/results.jsonl), [jev-policy/results-extra.jsonl](jev-policy/results-extra.jsonl).

같은 127건의 정답 대비 비교:

| 정답 → Jev 답 | 정책 없음(기존) | 정책 제공 |
|---|---:|---:|
| BOLA → suspect | 5 | 18 |
| BOLA → insufficient | 30 | 16 |
| BOLA → normal (놓침) | 0 | **1** |
| 정상 → normal | 2 | 54 |
| 정상 → suspect / insufficient | 26 / 54 | 8 / 20 |
| 보류 → normal / insufficient | 0 / 10 | 6 / 4 |

- 정상 82건 중 54건을 normal로 걸렀다. 정상 → suspect 8건은 모두 dvapi 공유 프로필이다. Jev에게는 "정책 정해지지 않음"으로 줬던 경로라, 정책 문장의 공백이 오탐으로 이어졌다.
- 추가 18건은 정상 18건이고 15건을 normal로 걸렀다. 나머지 3건은 빈 거래 목록(`/api/transactions`)인데 insufficient로 답했다.
- 놓친 1건(`88d3bc8a6b710255c811f2c888ed746c`, dvapi 노트 B2→A): 요청자 가명과 노트 대상 가명이 달랐는데 normal 0.54로 답했다. 입력에 판단 근거가 있었는데 모델이 틀린 경우다.
- 리뷰로 새로 BOLA가 된 vulnshop 2건(`d4bac885`, `a751b83f`)은 둘 다 insufficient다. 원문에서 B2의 신원을 알 수 없어 Jev에게도 요청자가 unknown으로 갔다.
- 전체 파이프라인: 656 → 규칙 127 → Jev normal 제외 후 66건(BOLA 34, 보류 4, 정상 28)이 2차 LLM으로 간다.
- 한계: 요청자 신원은 같은 실행의 자기 조회에서 가져왔고, 그 조회가 대상 요청보다 나중인 경우도 있다(사후 평가 조건). 정책표는 사람이 정한 것이다.

### 반복 실행과 ID 불일치 규칙 (같은 127건, 총 3회, 추가 $0.0216 + $0.0032)

코드: [id_mismatch_rule.py](id_mismatch_rule.py), 결과: [jev-policy-stability.json](jev-policy-stability.json).

- 3회 모두 같은 입력·같은 가명. 127건 중 14건(11%)의 답이 회차마다 달랐다. BOLA 8, 정상 6건. 추가 18건은 3회 모두 같은 답이었다. BOLA 쪽 흔들림은 suspect↔insufficient 사이라 검토 대상 여부는 바뀌지 않았다.
- 놓친 1건(`88d3bc8a...`)은 3회 모두 normal로 답했다. 우연이 아니라 일관된 오답이다.
- ID 불일치 규칙(모델이 본 가명 입력에서 요청자 가명 ≠ 정책상 소유자 위치의 가명이면 무조건 2차 LLM): 33건을 걸렀고 33건 모두 BOLA, 정상 0건. 요청자가 unknown인 vulnshop BOLA 2건은 이 규칙에 걸리지 않았고 Jev insufficient로 넘어갔다.
- 한계(2026-12-07, #304 리뷰): vuln-bank `/api/v1/payments/merchant_id/{id}` 4건에는 소유자 위치를 `debug_info.looked_up_by_merchant.id`(호출자)로 줘서, Jev 입력과 첫 규칙 모두 요청자끼리 비교했다. 규칙은 이제 반환된 `payments.items[].merchant_id`에 타인 ID가 하나라도 있으면 불일치로 보고, 빈 목록·잘린 목록·소유 필드 없음은 소유자 미확정으로 둔다. 4건은 빈 목록 1건, 본인 결제만 있는 2건, 보이는 항목은 본인 것이지만 1건이 잘린 목록 1건이라 불일치가 없고 집계도 바뀌지 않았다. Jev 입력과 결과는 실행 당시 그대로 두었고, 정책표 문장만 다음 prepare부터 바뀐다.
- Jev + 규칙: 회차별 2차 LLM 전송 66~67건, BOLA 누락 0건. Jev만: 65~66건, 누락 1건.
- 주의: 이 규칙은 정답표의 BOLA 정의(요청자 ≠ 소유자)와 같은 비교라 33/33은 독립 증거가 아니다. 의미는 "정책표와 요청자 신원이 있으면 소유자 전용 엔드포인트는 모델 없이 판정된다"는 것이다. Jev의 몫은 정책이 없거나 소유 필드·요청자 신원이 없는 나머지 요청이다.


## 같은 127건 입력으로 로컬 SemIf와 비교

Jev 정책 재실행에 보낸 payload를 그대로 기존 SemIf 방식(Qwen3-4B Q4_K_M, 문맥 4,096토큰, 로컬 GPU)에 넣었다. 실행기는 `ap_eye.research.jev_artex semif` 그대로이고 입력만 [jev-policy/semif-input/](jev-policy/semif-input/)(109건)과 [jev-policy/semif-input-extra/](jev-policy/semif-input-extra/)(18건)로 바꿨다. 두 실행의 실행기·모델·SemIf 파일 해시는 같다. 코드: [compare_semif.py](compare_semif.py), 결과: [semif-comparison.json](semif-comparison.json).

| 127건 기준 | Jev 정책 없음 | Jev 정책 제공 | SemIf 정책 없음 | SemIf 정책 제공 |
|---|---:|---:|---:|---:|
| 2차로 넘김 | 125 | 66 | 127 | 127 |
| 정상 82건 중 normal로 거름 | 2 | 54 | 0 | 0 |
| BOLA 35건 중 normal로 놓침 | 0 | 1 | 0 | 0 |
| BOLA를 suspect로 답함 | 5 | 18 | 35 | 35 |
| 1-P(normal)로 BOLA와 정상을 가르는 AUC | 0.80 | **0.89** | 0.66 | 0.44 |
| 요청시간 중앙값 | 192ms | 199ms | 1,034ms | 1,196ms |

- SemIf는 정책을 넣어도 127건 전부 suspect다. 확률 순위로도 BOLA와 정상을 가르지 못한다(AUC 0.44, 정책 없을 때 0.66보다 낮다).
- Jev는 정책을 넣으면 순위 분리가 0.80에서 0.89로 오른다. 같은 정보를 실제로 쓰는 쪽은 Jev다. 109건·옛 정답표 기준 0.98보다 낮다. 새 정답표에서 정상이 된 dvapi 공유 프로필 8건(정책 문장 "정해지지 않음")을 Jev가 suspect로 답했고, 새 BOLA 2건은 요청자 unknown으로 insufficient였다.
- 한계: SemIf 프롬프트·토크나이저 계약은 고정본 그대로라 긴 정책 문장을 Jev처럼 쓰도록 맞춘 것이 아니다. SemIf는 1회 실행이다.
