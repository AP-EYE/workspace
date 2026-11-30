# #214 OPTION 1 파일럿 — vuln-bank / vulnshop 전체피처(screening-features/6) 정상-only IsolationForest

> **범위**: 연구용 **오프라인** 소규모 파일럿 산출물(데이터 + 모델 파일 + 재현 스크립트)이다. 운영 대시보드/서빙 경로에 **활성화되지 않았고**, 임계값은 `threshold_validated=false`이다. BOLA 탐지 성능이 아니며 운영 성능 주장이 아니다. 지표는 전부 **window 단위**(요청·캠페인 단위 아님).
>
> 기준 커밋: `origin/develop` `0628db6`. 관련 이슈: #214 (양유상 자율공격 수집, `../issue214-autonomous-campaign-20261126/`).

## 0. 한눈에 보기

| 질문 | 답 |
|---|---|
| 무슨 데이터로 학습했나 | **우리 fixture 게이트웨이에서 생성한 합성 정상 트래픽만** (앱당 요청 6,595건 → 정상 window 289개, 그중 train 211). #214의 `unknown` 907건은 **학습·보정·평가 어디에도 사용하지 않았다**. |
| 어떤 공격으로 확인했나 | #214의 `attack_attempt` 라벨(vuln-bank 106, vulnshop 143)을 fixture 게이트웨이에 **동형 재현(본문 원문 없음)** 해서 재생. 라벨은 의도 + 독립 증거로 산출, HTTP status로 역산하지 않음. |
| 모델 | scikit-learn `IsolationForest(n_estimators=100, contamination="auto", random_state=172, n_jobs=1)`, 피처 9개, 임계값 = 정상 calibration 점수 분위수(`threshold_validated=false`). |
| 모델 파일 | `models/vulnbank-iforest-pilotA.joblib`, `models/vulnshop-iforest-pilotA.joblib` (+ `SHA256SUMS`, `MODEL_CARD.md`). 로드 후 재스코어링 테스트가 `results.json` 수치를 재현함을 확인. |
| 핵심 결론 | 전체피처 모델은 `request_count` 단독 베이스라인보다 못하다 → 탐지는 주로 **트래픽량(OOD) 신호**. `owner_other_ratio`는 공격 쪽 0% present, BOLA 라벨 0건. |

## 1. 학습 데이터 (정상)

- **출처**: 격리 fixture 스택(vuln-bank run `454c5dc0632f`, vulnshop run `b5e68ece8803`)의 owner-aware 게이트웨이(`log.js`)를 실제 wall-clock으로 통과한 **합성 정상 트래픽**. 계정·객체는 모두 fixture seed가 만든 합성 데이터이다. 실사용자 데이터 없음.
- **생성 방법**: 파라미터화된 generator(핵심 로직: 단일 스레드, Poisson형 간격 `actor_rps=0.5`, 한 actor가 5~120건마다 재로그인해 새 토큰 = 새 actor, 타임스탬프 위조 없음, 라벨은 별도 sidecar ledger에만 기록하고 ES/피처에는 없음). seed `214`.
- **분할**: 시간 순서 `train → calibration → evaluation → (공격)`, actor 집합은 split 간 서로소(30 / 10 / 10 actor), phase 길이 5 / 3 / 3분.
- **규모** (두 앱 동일 파라미터; 원본 phase/ledger와 `results.json`에서 재계산):

| split | 읽기 요청 | 로그인 요청 | ES 요청 합 | window 수 |
|---|---:|---:|---:|---:|
| train | 4,595 | 91 | 4,686 | 211 |
| calibration | 957 | 21 | 978 | 40 |
| evaluation | 912 | 19 | 931 | 38 |

  - 정상 요청은 전부 HTTP 200. 정상 코퍼스는 **앱당 단일 읽기 엔드포인트**(vuln-bank `GET /api/v1/payments/merchant_id/{id}`, vulnshop `GET /api/users/{id}`)이다. 로그인 요청(`POST …/login`)은 토큰이 없어 actor가 없으므로 window가 되지 않는다(`anonymous_requests_in_range`: 91/21/19).
  - **window 단위**: `(api_id, actor=토큰 지문, 60초 슬롯)`. **feature_version = `screening-features/6`**, 서빙 경로(`ap_eye.screening.es_features`)로 추출.
  - 두 앱의 window 수가 211/40/38로 같은 것은 같은 generator 파라미터의 결과이며 `data/*/windows.json`에서 재계산해 확인했다.
- **#214 `unknown` 907건은 사용하지 않았다.** 정상 코퍼스는 전적으로 위 합성 fixture 트래픽이고, #214 수집분(라벨 `attack_attempt` 포함)은 **공격 재생 입력(method/path/actor/basis 메타)** 으로만 쓰였다. 정상 window에는 공격 ledger 행이 하나도 없음(누수 assert L3/L3b/L4 통과, `results.json`의 `leakage_assertions`).

## 2. 공격 트래픽 (검증용)

- **출처**: #214 `attack_attempt` 라벨 — vuln-bank **106건**, vulnshop **143건**(#214 README 표와 재생 건수·basis 합계 일치: vuln-bank 70+8+18+7+3=106, vulnshop 51+34+27+16+11+4=143).
- **동형 재현**: #214 공개 projection에는 `request_body_sha256`만 있어 본문을 복원할 수 없다. 그래서 method / path / actor(A, B1, B2, anonymous) / basis만 사용해 `label_rules.PAYLOAD_MARKERS`와 같은 마커 계열의 **재구성 payload**(SQLi/XSS/prompt injection 문자열, 잘못된 자격증명 로그인, 잘못된 가입, 일반 계정의 admin 경로 접근, 무토큰 private 경로)를 만들어 fixture 게이트웨이로 재생했다. **원문 본문이 아니다.**
- **라벨 방법**: `label = f(basis, evidence)` — 시나리오 의도(basis)가 독립 fixture 증거(payload 마커 존재, 자격증명이 fixture 계정과 불일치, admin 경로+비관리자 actor, 무토큰+private 경로 등)로 뒷받침될 때만 `attack`, 아니면 `unverified`. 함수 시그니처에 HTTP status가 없다(assert `L10b`), 라벨이 여러 status에 걸침(`L11`). 재생 106/143건 전부 `attack`, `unverified` 0, `unknown` 재생 0.
- **재생 status 분포는 원본과 다르다** (같은 요청이 fixture에서 다른 응답을 받음; `results.json` `status_original_vs_replayed`):

| 앱 | 원본(#214) | 재생(fixture) |
|---|---|---|
| vuln-bank | 400:9, 500:71, 401:18, 200:5, 404:1, 429:2 | 401:69, 500:26, 400:4, 200:5, 429:2 |
| vulnshop | 400:34, 401:62, 201:4, 200:15, 500:10, 404:2, 403:16 | 400:55, 401:32, 201:6, 500:12, 200:14, 404:8, 403:16 |

- **window로 측정된 공격**: 토큰 없는 anonymous 요청(vuln-bank 30, vulnshop 81)은 actor가 없어 window 자체가 생기지 않는다. 인증 요청 76 / 62건이 각각 27 / 45개 공격 window를 만든다(공격 actor 3개 토큰뿐 → CI가 넓음).
- 기본 재생 설정: `--gap-clip 6`, 공격 구간 vuln-bank 02:21:23–02:26:23Z, vulnshop 02:21:24–02:29:24Z (UTC, 2026-11-30).

## 3. 모델

- **알고리즘**: `sklearn.ensemble.IsolationForest(n_estimators=100, contamination="auto", random_state=172, n_jobs=1)`. 이는 서빙 screening analyzer(`src/ap_eye/screening/analyzers.py`의 `IsolationForest`)와 동일한 estimator/하이퍼파라미터이다. (PyOD가 아니라 scikit-learn을 직접 사용했다.)
- **학습**: train split 정상 window 211개만(앱별 별도 모델). 스코어 = `-score_samples(X)` (클수록 이상).
- **입력 피처 9개 (Track A)**: `request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio`. 선정 규칙: 정상·공격 **양쪽 모든 window에서 present**인 컬럼만(값·라벨은 보지 않고 presence만), 하드 제외(`response_bytes_*`/`response_object_sum`=가짜-present, `owner_other_ratio`/`sequential_owner_count`=희소해서 presence 자체가 누수, `ip_reputation`/`ip_distinct_count`=상수). `median_gap/min_gap`, `distinct_object_count`, `sequential_object_ratio`는 일부 window에서 missing이라 탈락. Track B(+object 피처) 결과는 Track A와 동일 컬럼.
- **임계값**: held-out **정상 calibration** 점수의 `(1−budget)` 분위수 — `fp5`(95%), `fp10`(90%), `max_cal`(최대). 다른 입력 없음. **`threshold_validated=false`** (운영 미검증, 보정 40 window뿐).
- **모델 파일**: §5, `models/MODEL_CARD.md`. **연구용 오프라인 산출물이며 어떤 대시보드/서빙 경로에도 활성화되지 않았다.**

## 4. 결과 (`data/*/results.json`에서 생성, `scripts/make_tables.py`)

아래 표는 `scripts/make_tables.py`가 `results.json`에서 렌더링한 것이며, 생성기는 `windows.json`에서 피처 present 수를 재계산해 `results.json`과 일치함을 assert한다. 원 파일럿 요약(`results-summary_ko.md`)의 모든 표 행과 글자 단위로 일치함을 확인했다.

### 앱: vulnbank

- window 수: train 211 / cal 40 / eval 38 / 공격(라벨) 27 (공격구간 전체 window 27)
- 공격 요청: 재생 106 (attack 라벨 106, unverified 0), 토큰없음(anonymous) 30 → **window 불가**, 인증 76, 공격 window 포함 76; unknown 재생 0
- 상태코드 분포 원본 {'400': 9, '500': 71, '401': 18, '200': 5, '404': 1, '429': 2} vs 재생 {'401': 69, '500': 26, '400': 4, '200': 5, '429': 2}
- 채택 컬럼(Track A): request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio
- Track B == Track A: True

| 피처 | 정상 present | 공격 present | 공격 missing 사유 |
|---|---:|---:|---|
| request_count | 100.0% (289/289) | 100.0% (27/27) | - |
| requests_per_second | 100.0% (289/289) | 100.0% (27/27) | - |
| distinct_object_count | 100.0% (289/289) | 3.7% (1/27) | {'incomplete_object_ids': 26} |
| sequential_object_ratio | 94.5% (273/289) | 0.0% (0/27) | {'no_numeric_object_steps': 27} |
| sequential_owner_count | 0.0% (0/289) | 0.0% (0/27) | {'no_sequential_owner': 27} |
| owner_other_ratio | 100.0% (289/289) | 0.0% (0/27) | {'no_owner_identity': 27} |
| median_gap_seconds | 97.2% (281/289) | 44.4% (12/27) | {'needs_two_requests': 15} |
| min_gap_seconds | 97.2% (281/289) | 44.4% (12/27) | {'needs_two_requests': 15} |
| auth_failure_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| not_found_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| other_error_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| response_bytes_mean | 100.0% (289/289) | 100.0% (27/27) | - |
| response_bytes_max | 100.0% (289/289) | 100.0% (27/27) | - |
| response_bytes_sum | 100.0% (289/289) | 100.0% (27/27) | - |
| request_bytes_mean | 100.0% (289/289) | 100.0% (27/27) | - |
| duration_ms_mean | 100.0% (289/289) | 100.0% (27/27) | - |
| response_object_sum | 100.0% (289/289) | 100.0% (27/27) | - |
| ip_distinct_count | 100.0% (289/289) | 100.0% (27/27) | - |
| ua_distinct_count | 100.0% (289/289) | 100.0% (27/27) | - |
| ua_automation_ratio | 100.0% (289/289) | 100.0% (27/27) | - |
| ip_reputation | 0.0% (0/289) | 0.0% (0/27) | {'reputation_unknown': 27} |

| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |
|---|---|---:|---|---|---|
| A | fp5 | 0.6604 | 0.0% [0, 0.0918] | 33.3% [0.1864, 0.5218] | 9/27 |
| A | fp10 | 0.6377 | 0.0% [0, 0.0918] | 44.4% [0.2759, 0.6269] | 12/27 |
| A | max_cal | 0.7264 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |
| B | fp5 | 0.6604 | 0.0% [0, 0.0918] | 33.3% [0.1864, 0.5218] | 9/27 |
| B | fp10 | 0.6377 | 0.0% [0, 0.0918] | 44.4% [0.2759, 0.6269] | 12/27 |
| B | max_cal | 0.7264 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |
| A_no_ua | fp5 | 0.6610 | 0.0% [0, 0.0918] | 22.2% [0.1061, 0.4076] | 6/27 |
| A_no_ua | fp10 | 0.6515 | 2.6% [0.0047, 0.135] | 22.2% [0.1061, 0.4076] | 6/27 |
| A_no_ua | max_cal | 0.7720 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |
| A_request_count_only | fp5 | 0.6225 | 2.6% [0.0047, 0.135] | 0.0% [0.0, 0.1246] | 0/27 |
| A_request_count_only | fp10 | 0.5681 | 10.5% [0.0417, 0.2413] | 63.0% [0.4423, 0.7847] | 17/27 |
| A_request_count_only | max_cal | 0.7913 | 0.0% [0, 0.0918] | 0.0% [0.0, 0.1246] | 0/27 |

공격 basis별 recall (Track A, fp5): negative_auth_probe 2/12, prompt_injection_payload 2/4, sql_payload 5/11, xss_payload 1/2

무결성/누수 assert: **전부 통과** (29/29)

### 앱: vulnshop

- window 수: train 211 / cal 40 / eval 38 / 공격(라벨) 45 (공격구간 전체 window 45)
- 공격 요청: 재생 143 (attack 라벨 143, unverified 0), 토큰없음(anonymous) 81 → **window 불가**, 인증 62, 공격 window 포함 62; unknown 재생 0
- 상태코드 분포 원본 {'400': 34, '401': 62, '201': 4, '200': 15, '500': 10, '404': 2, '403': 16} vs 재생 {'400': 55, '401': 32, '201': 6, '500': 12, '200': 14, '404': 8, '403': 16}
- 채택 컬럼(Track A): request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio
- Track B == Track A: True

| 피처 | 정상 present | 공격 present | 공격 missing 사유 |
|---|---:|---:|---|
| request_count | 100.0% (289/289) | 100.0% (45/45) | - |
| requests_per_second | 100.0% (289/289) | 100.0% (45/45) | - |
| distinct_object_count | 100.0% (289/289) | 2.2% (1/45) | {'incomplete_object_ids': 44} |
| sequential_object_ratio | 94.5% (273/289) | 0.0% (0/45) | {'no_numeric_object_steps': 45} |
| sequential_owner_count | 0.0% (0/289) | 0.0% (0/45) | {'no_sequential_owner': 45} |
| owner_other_ratio | 100.0% (289/289) | 0.0% (0/45) | {'no_owner_identity': 45} |
| median_gap_seconds | 97.2% (281/289) | 24.4% (11/45) | {'needs_two_requests': 34} |
| min_gap_seconds | 97.2% (281/289) | 24.4% (11/45) | {'needs_two_requests': 34} |
| auth_failure_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| not_found_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| other_error_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| response_bytes_mean | 100.0% (289/289) | 100.0% (45/45) | - |
| response_bytes_max | 100.0% (289/289) | 100.0% (45/45) | - |
| response_bytes_sum | 100.0% (289/289) | 100.0% (45/45) | - |
| request_bytes_mean | 100.0% (289/289) | 100.0% (45/45) | - |
| duration_ms_mean | 100.0% (289/289) | 100.0% (45/45) | - |
| response_object_sum | 100.0% (289/289) | 95.6% (43/45) | {'object_count_unknown': 2} |
| ip_distinct_count | 100.0% (289/289) | 100.0% (45/45) | - |
| ua_distinct_count | 100.0% (289/289) | 100.0% (45/45) | - |
| ua_automation_ratio | 100.0% (289/289) | 100.0% (45/45) | - |
| ip_reputation | 0.0% (0/289) | 0.0% (0/45) | {'reputation_unknown': 45} |

| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |
|---|---|---:|---|---|---|
| A | fp5 | 0.6714 | 0.0% [0, 0.0918] | 35.6% [0.2322, 0.5016] | 16/45 |
| A | fp10 | 0.6322 | 2.6% [0.0047, 0.135] | 66.7% [0.5207, 0.7864] | 30/45 |
| A | max_cal | 0.7200 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |
| B | fp5 | 0.6714 | 0.0% [0, 0.0918] | 35.6% [0.2322, 0.5016] | 16/45 |
| B | fp10 | 0.6322 | 2.6% [0.0047, 0.135] | 66.7% [0.5207, 0.7864] | 30/45 |
| B | max_cal | 0.7200 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |
| A_no_ua | fp5 | 0.6804 | 0.0% [0, 0.0918] | 37.8% [0.2511, 0.5237] | 17/45 |
| A_no_ua | fp10 | 0.6482 | 0.0% [0, 0.0918] | 37.8% [0.2511, 0.5237] | 17/45 |
| A_no_ua | max_cal | 0.7417 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |
| A_request_count_only | fp5 | 0.6225 | 2.6% [0.0047, 0.135] | 0.0% [0, 0.0787] | 0/45 |
| A_request_count_only | fp10 | 0.5681 | 10.5% [0.0417, 0.2413] | 77.8% [0.6373, 0.8746] | 35/45 |
| A_request_count_only | max_cal | 0.7913 | 0.0% [0, 0.0918] | 0.0% [0, 0.0787] | 0/45 |

공격 basis별 recall (Track A, fp5): negative_auth_probe 0/9, regular_actor_admin_probe 7/24, sql_payload 6/10, xss_payload 3/5

무결성/누수 assert: **전부 통과** (29/29)



### 핵심 결론 (정직한 해석)

1. **전체피처가 `request_count` 단독 베이스라인보다 못하다.** 같은 fp10에서 vuln-bank: 전체(A) recall 44.4%(12/27) vs `request_count`만 63.0%(17/27); vulnshop: 66.7%(30/45) vs 77.8%(35/45) (베이스라인 eval FPR 10.5%로 A의 0~2.6%보다 높으므로 동일 FPR 비교는 아님). → 탐지력은 주로 **트래픽량 신호**이고 다른 피처가 더하는 것이 없다.
2. **`owner_other_ratio`는 공격 쪽 0% present**(`no_owner_identity`) → 소유자 기반(BOLA 계열) 신호가 이 파일럿에서 전혀 측정되지 않았다. `sequential_owner_count`도 정상·공격 모두 0% present. **BOLA 라벨 0건**(#214 공격 조합에 cross-account 없음).
3. `max_cal` 임계(서빙 analyzer의 기본 방식과 같은 "정상 최대치")에서는 **recall 0%**(0/27, 0/45). fp5/fp10에서만 탐지되며, 이는 보정 40 window의 분위수에 민감한 값이다.
4. **단일 엔드포인트 OOD 혼입**: 정상 window는 앱당 한 엔드포인트, 공격 window는 다중 엔드포인트라, 모델이 "다른 엔드포인트 분포"를 이상으로 잡는 효과가 recall에 섞였을 수 있다(`A_no_ua` 변형이 ua 피처의 기여를 따로 보여줌: ua 분리력은 드라이버 UA 선택의 산물일 수 있음).
5. 공격 basis별로 편차가 크고(`negative_auth_probe` vuln-bank 2/12, vulnshop 0/9 등) window 수가 작아 CI가 넓다.

## 5. 모델 파일과 검증

| 파일 | sha256 | 크기 |
|---|---|---:|
| `models/vulnbank-iforest-pilotA.joblib` | `e1e5b6360e7c648374f421c9dbabb554aa75a3f72605e1c825c7b40e74bf0688` | 389,233 B |
| `models/vulnshop-iforest-pilotA.joblib` | `ea3e59902e5d1d9245c2450d11ce2659d8bf01299e2cdb9263d07e1819311552` | 401,981 B |

- **정직한 주석**: 원 파일럿 코드는 모델을 메모리에서만 학습하고 디스크에 저장하지 않았다. 이 joblib 파일은 **PR 패키징 단계에서** 같은 로직·같은 하이퍼파라미터·같은 train split으로 `scripts/train_and_package.py`가 새로 학습해 저장한 것이다(원 파일럿 실행 시점의 객체 자체가 아님). 재현성은 아래 테스트로 확인했다: 새로 학습한 모델의 임계값·검출 수가 파일럿의 `results.json`과 **정확히 일치**한다.
- **joblib 번들**(dict): `model`(IsolationForest), `columns`, `feature_version`, `hyperparameters`, `thresholds`(fp5/fp10/max_cal), `threshold_validated=False`, `trained_on`, `status`(오프라인), `versions`(scikit-learn 1.8.0, numpy 2.5.5, joblib 1.6.0).
- **검증 테스트** `scripts/test_model_reproduces_results.py`: joblib을 로드 → `windows.json`의 cal/eval/attack window를 재스코어링 → `results.json`의 `tracks.A` 임계값(1e-12)·`eval_fp`·`attack_detected`·basis별 검출·cal FPR과 일치 확인, train split 재학습 점수와 비트 단위 동일 확인, SHA256SUMS 일치 확인.

```
C:/Python314/python.exe -W ignore scripts/test_model_reproduces_results.py
test_sha256_manifest ... ok / test_vulnbank ... ok / test_vulnshop ... ok   (Ran 3 tests, OK)
vulnbank: (eval_fp, attack_detected, attack_n) fp5 (0,9,27)  fp10 (0,12,27)  max_cal (0,0,27)
vulnshop: (eval_fp, attack_detected, attack_n) fp5 (0,16,45) fp10 (1,30,45)  max_cal (0,0,45)
```

> **보안 주의**: joblib/pickle은 신뢰할 수 없는 출처에서 로드하면 임의 코드 실행 위험이 있다. 이 파일은 위 sha256으로 검증한 뒤에만 로드할 것. 서빙 번들 신뢰 경로(skops allowlist)와는 무관하며, 이 파일을 운영 모델로 업로드하지 말 것.

## 6. 데이터 파일과 보안 처리

- `data/<app>/windows.json`: 집계된 window 피처 벡터(21개 `values`), split, label, basis, **토큰 지문의 sha256 앞 10자**(`actor`), 시작 시각. 원문 요청/응답·토큰·계정 정보 없음.
- `data/<app>/results.json`: 위 파일의 집계 지표·assert 결과. 로컬 절대경로 없음(`run_dir`는 상대경로).
- **커밋하지 않은 것(의도적)**: 원본 gateway access log, `normal_ledger.jsonl`, `attack_ledger.jsonl`(요청 ID·재구성 payload 문자열 등 포함), ES 덤프. 필요한 집계는 `results.json`에 이미 있다.
- **비밀/PII 스캔**: `scripts/secrets_scan.py` (Bearer 헤더, Authorization, JWT, password/secret/token key=value, 이메일, 13–19자리 카드번호(+Luhn 표시), private key). `--self-test`는 알려진 위험 문자열을 심어 **양성 대조**가 모두 검출되고 정상 값(0.016666666666666666 같은 긴 float)은 오탐하지 않음을 증명한다. 최종 스캔 결과는 PR 리뷰 보고서/커밋 메시지에 기록한다.

```
C:/Python314/python.exe scripts/secrets_scan.py --self-test
C:/Python314/python.exe scripts/secrets_scan.py data README.md models/MODEL_CARD.md scripts
```

## 7. 한계

- `threshold_validated=false`: 임계값은 정상 40 window의 분위수일 뿐 운영 검증 없음.
- 공격은 **재구성 payload**(원문 아님)이고 status 분포가 원본과 다름 → 응답 의존 피처는 원본 트래픽과 다르다.
- **window 단위** 지표, 공격 window 27/45개뿐, 공격 actor 3개 토큰 → Wilson 95% CI가 넓음. anonymous 공격은 window 불가.
- 정상은 앱당 단일 엔드포인트 → OOD 혼입 가능. 정상 11분/앱의 **소규모 파일럿**(bulk 아님), 정상 코퍼스는 합성이라 실제 사용 분포 아님.
- BOLA 탐지 아님(라벨 0건, owner 피처 present 0%).
- 같은 pilot에서 cal로 임계 고르고 같은 공격으로 recall을 보고하므로 공격 쪽은 hold-out 일반화 추정이 아님(공격은 임계·피처 **값** 선택에 사용되지 않았으나, 컬럼 선택은 공격 window의 presence를 사용함 — 규칙 문서화된 presence-only parity).
- 원 파일럿 코드(replay/reconstruct/normal_gen/analyze)는 이 PR에 포함하지 않았다(fixture 로컬 경로·포트에 묶여 있음). 출처 무결성용 sha256: analyze.py `a862dbaf5abea525daf5079ea29fe2136dea969256435645a4d6d7a40eef8df0`, apps.py `48cbc962a68f10787d8322ca7a2cfe7c9494e3c04d0e54aec17d8fede13d957b`, attack_replay.py `d46fa53045412a114f138c18a07828b1b1b3acef101be910e477ff841c653f23`, gw.py `dc9ef6950e4b0b1975fbbc70b2391a746b4ec68d87f58ef48092c7f1c682963f`, model.py `473bcd991931367f3bcabbe5558e552912935e17a50d3d139ba74523c06bcc5b`, normal_gen.py `5ead9ed71b76c7ff7697531c1f08f8b6e73fc4ddae3c5b432aff1f85db83d14c`, reconstruct.py `ae21ff1d6fa503eaf060eedf36fbe1ad30b80a8cbf0afacef4c4265b675a7246`, summarize.py `4d08202533d6ece9694443c02b046483b9f382e9cf472296d4291ddbc805bad8`. 모델 학습·스코어링은 `scripts/pilot_model.py`에 값으로 복사했다.

## 8. 파일 구성

```
README.md  results-summary_ko.md
data/{vulnbank,vulnshop}/{windows,results}.json
models/{vulnbank,vulnshop}-iforest-pilotA.joblib  SHA256SUMS  MODEL_CARD.md
scripts/pilot_model.py  train_and_package.py  test_model_reproduces_results.py  make_tables.py  secrets_scan.py
```

독립 검증(별도 리뷰 PASS: 누수 규칙·수치)을 참고로 인용하지만, 이 문서의 모든 수치는 위 파일에서 재계산/재생성한 것이다.
