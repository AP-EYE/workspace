# #214 OPTION 1 확장 — crAPI / DVAPI **행동전용(behavior-only)** 파일럿 (owner-aware 게이트 FAIL)

> **핵심 결론 (먼저 읽을 것)**
>
> 1. **crAPI, DVAPI 모두 owner-aware 게이트에서 FAIL했다.** crAPI는 로그인 본문에 토큰만 있고 user id/email이 없어(로그인 identity와 응답 owner를 연결 불가), DVAPI는 로그인 본문에 토큰·user id가 없고(토큰은 응답 헤더/쿠키) `getNote` 응답에 owner 필드가 없다. 그래서 `owner_other_ratio`, `sequential_owner_count`는 **설계상 계산 불가(정상·공격 window 모두 present 0%)** 이며 모델 입력에서 **하드 제외**했다(소유권 정보를 ledger/DB에서 주입하지 않음).
> 2. 따라서 이 실험은 **명시적으로 행동전용(behavior-only)** 이다: 소유권 없이 요청 빈도·상태 비율·UA 같은 행동 피처만으로 정상-only IsolationForest가 #214 공격을 얼마나 가려내는지만 본 것이며, **BOLA를 행동만으로 잡으려는 시도**다. BOLA 탐지 성능이 아니고 PASS도 아니다.
> 3. **실제 BOLA cross-account 읽기는 라이브 curl(G3)로 두 앱 모두 재현됐다**(A 토큰으로 B1의 객체 조회 → 200, 응답에 **피해자 데이터 노출**). 그러나 이것이 owner-aware 피처로 이어지지 않는 구조적 이유가 위 1번이며, 모델은 이 BOLA 요청을 **요청 수가 적은 window**로만 볼 수 있다.
> 4. **진짜 BOLA 요청 자체의 탐지**: crAPI **0/1**(fp5·fp10·max_cal 전부), DVAPI **fp5 0/8, fp10 2/8**, max_cal 0/8 (exact 95% CI crAPI [0, 0.975], DVAPI fp5 [0, 0.369] / fp10 [0.032, 0.651]). 표본 1건/8건(독립 window는 1/5개)이라 어떤 방향으로도 일반화할 수 없다.
> 5. **`request_count` 하나만 쓴 베이스라인이 전체 9피처 모델과 같거나 더 높다**(fp5/fp10에서; 숨기지 않는다, §4.2). 탐지력은 주로 트래픽량(OOD) 신호다.
>
> 범위: 연구용 **오프라인** 소규모 파일럿 산출물(데이터 + 모델 파일 + 재현 스크립트). 운영 대시보드/서빙 경로에 **활성화되지 않았고**, 임계값은 `threshold_validated=false`. 지표는 전부 **window 단위**(60초, 요청·캠페인 단위 아님). 운영/제품 반영 없음.
>
> 기준 커밋: `origin/develop` `0628db6`. 관련: #214 (양유상 자율공격 수집, `../issue214-autonomous-campaign-20261126/`), 선행 파일럿 vuln-bank/vulnshop PR #272 (`../issue214-option1-fullfeature-pilot-20261130/` — 병합 후 경로; 이 PR은 #272와 독립이며 같은 패키징 방식을 따른다).

## 0. 한눈에 보기

| 질문 | 답 |
|---|---|
| owner-aware 게이트 | **둘 다 FAIL** (crAPI: 로그인 본문에 user id/email 없음; DVAPI: 로그인 본문에 token·user id 없음 + 응답에 owner 필드 없음). 게이트 FAIL 근거는 §1. |
| 그래서 무엇을 했나 | 사용자 승인에 따라 소유권 피처 없이 **행동전용** 실험으로 축소. PASS로 부르지 않음. |
| 실제 BOLA 재현 | **둘 다 성공**(G3 live curl, A→B1 cross-account 200 + 피해자 데이터 노출). |
| 모델이 본 BOLA | crAPI 0/1, DVAPI fp5 0/8 · fp10 2/8 (요청 단위, CI 넓음). |
| 베이스라인 | `request_count` 단독 모델이 fp5/fp10에서 전체 모델보다 recall이 같거나 높다(단, 베이스라인 eval FPR이 더 높거나 같음 — §4.2). |
| 학습 데이터 | fixture 게이트웨이의 합성 정상 트래픽만(앱당 11분, 정상 window 295개 중 train 211). #214 `unknown`은 미사용. |
| 모델 파일 | `models/crapi-iforest-pilotA.joblib`, `models/dvapi-iforest-pilotA.joblib` (+ `SHA256SUMS`, `MODEL_CARD.md`). 로드 후 재스코어링 테스트가 `results.json`/`bola_detail.json` 수치를 재현. |

## 1. owner-aware 게이트 FAIL — 근거와 구조적 이유

게이트 결과는 모델 학습 **이전**에 먼저 기록되었다(원 run의 `gate_results.json`, `summary_ko.md`; 원 계획 문서의 중단 규칙에 따라 그 시점엔 S1~S8을 실행하지 않았고 `BLOCKED_at_S0_owner_aware_gate`로 남겼다). 이후 사용자 승인으로 소유권 피처 없는 행동전용 실험을 별도로 수행했다.

| 항목 | crAPI (`GET /identity/api/v2/vehicle/{id}/location`) | DVAPI (`GET /api/getNote`) |
|---|---|---|
| G1 라우트 존재 | PASS (실제 응답 확인) | PASS (코드/README 기준, `verifyToken` 적용) |
| G3 라이브 curl (게이트웨이 경유) | 무인증 401 / A→A 200 (A의 위치·이름·이메일) / **A→B1 200 (B의 위치·이름·이메일 — BOLA 재현)** | 무인증 401 / A→A 200 / **A→B1 200 (B의 canary note 반환 — BOLA 재현)** |
| 로그인 응답 | 본문에 token뿐(`/token,/type,/message,/mfaRequired`), user id/email 없음 | 본문에 `/message,/status`뿐; token은 응답 헤더 `Authorization` + `Set-Cookie`에 있음 |
| 조회 응답 | `carId`, `vehicleLocation.{id,latitude,longitude}`, `fullName`, `email` — 응답의 owner(email)를 **로그인 identity와 연결할 수 없음**(`vehicleLocation.id`는 user id와 무관) | `status`, `note` — **owner 필드 없음** |
| 판정 | **FAIL** | **FAIL** |

- 구조적 결과: 로그인 identity(누가 요청했나)와 응답 owner(누구의 객체인가)를 둘 다 얻을 수 없으면 `owner_other_ratio`(요청자≠owner 비율)와 `sequential_owner_count`는 값을 만들 수 없다. 표본이 작아서가 아니라 **계산 자체가 불가능**하다. 두 피처의 정상/공격 present는 두 앱 모두 **0/295, 0/16(crAPI 공격) , 0/30(DVAPI 공격)** 이며, `scripts/make_tables.py`가 `windows.json`에서 이를 재계산해 assert한다(`data/*/feature_presence.json`).
- 따라서 BOLA의 핵심 신호(owner 기반)는 이 두 앱에서 측정 불가이고, 모델은 소유권을 모른 채 **행동 분포**만 본다. 같은 엔드포인트의 cross-account 읽기는 정상 self-read와 응답 모양이 같아 행동 피처로는 구별 근거가 약하다(§4.3).
- 참고: crAPI는 `log.js`가 chunked 응답 본문을 withheld로 기록하는 부수 발견이 있으나 owner-aware FAIL과 무관하다.

## 2. 학습 데이터 (정상)

- **출처**: 격리 fixture 스택(crAPI run `c7a1f20e9b31`, DVAPI run `d4e8836a5c02`)의 게이트웨이(`log.js`)를 실제 wall-clock으로 통과한 **합성 정상 트래픽**. 계정·객체는 fixture seed가 만든 합성 데이터이며 실사용자 데이터 없음.
- **생성**: 단일 스레드, Poisson형 간격(`actor_rps=0.5`), 한 actor가 일정 요청 후 재로그인해 새 토큰 = 새 actor, 타임스탬프 위조 없음, 라벨은 별도 sidecar ledger에만 있고 ES/피처에는 없음. seed `214`.
- **분할**: 시간순 `train → calibration → evaluation → (공격)`, 시나리오 계정(actor) 30 / 10 / 10(split 간 서로소), 구간 길이 5 / 3 / 3분, 60초 window.
- **규모** (`results.json`의 `requests_in_es_ranges`, `anonymous_requests_in_range`; 두 앱 동일 generator 파라미터라 수치 동일):

| split | ES 요청 합 | 로그인(토큰 없음→window 불가) | 읽기 요청(합−로그인) | window 수 |
|---|---:|---:|---:|---:|
| train | 4,714 | 93 | 4,621 | 211 |
| calibration | 946 | 24 | 922 | 44 |
| evaluation | 947 | 20 | 927 | 40 |

  - 정상 코퍼스는 **앱당 단일 읽기 엔드포인트**(crAPI `GET /identity/api/v2/vehicle/{id}/location`, DVAPI `GET /api/getNote`)이다. 공격은 다중 엔드포인트라 recall에 분포차(OOD) 효과가 섞인다.
  - window = `(api_id, actor=토큰 지문, 60초 슬롯)`, **feature_version `screening-features/6`**, 서빙 경로(`ap_eye.screening.es_features`)로 추출.
- **#214 `unknown` 레코드는 학습·보정·평가 어디에도 쓰지 않았다.** 정상 window에 공격 ledger 행 없음(누수 assert, 각 앱 52/52 통과: `data/*/assertions.json`).

## 3. 공격 트래픽과 모델

### 3.1 공격 (검증용)

- **#214 `attack_attempt` 전량 재생**: crAPI **81/81**, DVAPI **101/101** (skipped 0, attack 라벨 전부, unverified 0, unknown 재생 0).
- **basis별 재생 수**
  - crAPI: {'negative_auth_probe': 47, 'fixture_cross_account_probe': 1, 'sql_payload': 3, 'regular_actor_admin_probe': 4, 'anonymous_private_probe': 25, 'xss_payload': 1}
  - DVAPI: {'negative_auth_probe': 39, 'fixture_cross_account_probe': 9, 'anonymous_private_probe': 16, 'sql_payload': 18, 'xss_payload': 11, 'shell_payload': 3, 'traversal_payload': 4, 'negative_registration_probe': 1}
- **동형 재구성**: #214 공개 projection에는 `request_body_sha256`만 있어 본문을 복원할 수 없다. method/path/actor/basis만으로 같은 마커 계열의 **재구성 payload**를 만들어 재생했다(**원문 아님**, 바이트 동일 아님).
- **재생 status가 원본과 다른 지점** (`status_original_vs_replayed`):

| 앱 | 원본(#214) | 재생(fixture) | 눈에 띄는 차이 |
|---|---|---|---|
| crAPI | {'400': 22, '401': 51, '500': 2, '200': 4, '404': 2} | {'400': 32, '401': 40, '403': 2, '200': 4, '404': 2, '500': 1} | **403이 0→2로 증가**(원본에 없음), 400 22→32, 401 51→40, 500 2→1 |
| DVAPI | {'401': 56, '200': 26, '400': 8, '500': 11} | {'401': 56, '200': 26, '500': 19} | **400 8→0, 500 11→19** (원본 400이 재생에선 500으로 응답) |

  → 응답 의존 피처는 원본 트래픽과 다르다. 이 모델은 응답 의존 피처를 쓰지 않지만(`response_bytes_*`는 가짜-present로 제외) `auth_failure_ratio`/`other_error_ratio`는 status에 의존하므로 status 분포 차이가 점수에 영향을 줄 수 있다.
- **window로 측정된 공격**: 토큰 없는 anonymous 요청(crAPI 36, DVAPI 23)은 actor가 없어 window 자체가 생기지 않는다(**held**, 정상 clear 아님). 인증 요청 crAPI 45 / DVAPI 78건이 각각 **16 / 30개** 공격 window를 만든다.
- 공격 구간(UTC, 2026-11-30): crAPI 05:03:37–05:08:37Z, DVAPI 05:03:38–05:08:38Z. 두 스택을 **동시에** 구동했다(호스트 부하 공유).

### 3.2 모델

- **알고리즘**: `sklearn.ensemble.IsolationForest(n_estimators=100, contamination="auto", random_state=172, n_jobs=1)` — **vuln-bank/vulnshop(#272)과 동일 알고리즘·하이퍼파라미터**(서빙 screening analyzer와 같은 estimator). 앱별 별도 모델, train split 정상 window 211개만으로 학습, `score = -score_samples(X)`(클수록 이상).
- **입력 9개 (Track A)**: `request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio`. 선정 규칙: 정상·공격 **양쪽 모든 window에서 present**인 컬럼만(값·라벨이 아니라 presence만), 하드 제외: `response_bytes_*`/`response_object_sum`(가짜-present), **`owner_other_ratio`/`sequential_owner_count`(owner-aware FAIL → 계산 불가)**, `ip_reputation`/`ip_distinct_count`(상수·미상). `median_gap/min_gap`은 일부 window에서 missing, `distinct_object_count`/`sequential_object_ratio`는 후보 외라 제외. Track B(+object 피처)는 Track A와 동일 컬럼.
- **임계값**: held-out 정상 calibration(44 window) 점수의 `(1−budget)` 분위수 — `fp5`(95%), `fp10`(90%), `max_cal`(최대). **`threshold_validated=false`**.
- **베이스라인 변형**(같은 train split에서 재학습, 같은 임계 방식): `A_no_ua`(UA 2개 제외), `A_request_count_only`(`request_count` 1개).

## 4. 결과 (`data/*/results.json`, `data/*/bola_detail.json`)

### 4.1 전체 모델(A) 결과 — recall / FPR, 95% CI

recall = 공격 window 중 탐지 비율, FPR = evaluation 정상 window(40개) 중 오탐 비율. CI는 Wilson 95%. 표본이 작아(공격 window crAPI 16개 / DVAPI 30개, 공격 actor는 source run별 A/B1/B2 토큰뿐) CI가 넓다. 전체 표(피처 present 표 포함)는 §6.

#### crAPI

| 변형 | 임계 | eval FPR (Wilson 95%CI) | 공격 recall (Wilson 95%CI) | 탐지/공격 window |
|---|---|---|---|---|
| A | fp5 | 5.0% [0.0138, 0.165] | 56.2% [0.3318, 0.769] | 9/16 |
| A | fp10 | 7.5% [0.0258, 0.1986] | 68.8% [0.444, 0.8584] | 11/16 |
| A | max_cal | 0.0% [0, 0.0876] | 18.8% [0.0659, 0.4301] | 3/16 |
| A_request_count_only | fp5 | 7.5% [0.0258, 0.1986] | 75.0% [0.505, 0.8982] | 12/16 |
| A_request_count_only | fp10 | 12.5% [0.0546, 0.2611] | 93.8% [0.7167, 0.9889] | 15/16 |
| A_request_count_only | max_cal | 0.0% [0, 0.0876] | 0.0% [0, 0.1936] | 0/16 |
| A_no_ua | fp5 | 2.5% [0.0044, 0.1288] | 56.2% [0.3318, 0.769] | 9/16 |
| A_no_ua | fp10 | 5.0% [0.0138, 0.165] | 75.0% [0.505, 0.8982] | 12/16 |
| A_no_ua | max_cal | 2.5% [0.0044, 0.1288] | 43.8% [0.231, 0.6682] | 7/16 |

#### DVAPI

| 변형 | 임계 | eval FPR (Wilson 95%CI) | 공격 recall (Wilson 95%CI) | 탐지/공격 window |
|---|---|---|---|---|
| A | fp5 | 7.5% [0.0258, 0.1986] | 23.3% [0.1179, 0.4093] | 7/30 |
| A | fp10 | 10.0% [0.0396, 0.2305] | 46.7% [0.3023, 0.6386] | 14/30 |
| A | max_cal | 0.0% [0, 0.0876] | 10.0% [0.0346, 0.2562] | 3/30 |
| A_request_count_only | fp5 | 7.5% [0.0258, 0.1986] | 66.7% [0.4878, 0.8077] | 20/30 |
| A_request_count_only | fp10 | 12.5% [0.0546, 0.2611] | 70.0% [0.5212, 0.8334] | 21/30 |
| A_request_count_only | max_cal | 0.0% [0, 0.0876] | 0.0% [0, 0.1135] | 0/30 |
| A_no_ua | fp5 | 7.5% [0.0258, 0.1986] | 33.3% [0.1923, 0.5122] | 10/30 |
| A_no_ua | fp10 | 15.0% [0.0706, 0.2907] | 50.0% [0.3315, 0.6685] | 15/30 |
| A_no_ua | max_cal | 7.5% [0.0258, 0.1986] | 23.3% [0.1179, 0.4093] | 7/30 |

### 4.2 `request_count` 단독 베이스라인 비교 — **베이스라인이 같거나 더 높다**

| 앱 | 임계 | 전체 모델 A: recall (eval FPR) | `request_count`만: recall (eval FPR) | 비고 |
|---|---|---|---|---|
| crAPI | fp5 | 56.2% (9/16; FPR 5.0%) | 75.0% (12/16; FPR 7.5%) | 베이스라인 recall 더 높음, FPR도 더 높음(7.5% vs 5.0%) → 동일 FPR 비교 아님 |
| crAPI | fp10 | 68.8% (11/16; FPR 7.5%) | 93.8% (15/16; FPR 12.5%) | 베이스라인 recall 더 높음(93.8%), FPR도 더 높음(12.5% vs 7.5%) |
| crAPI | max_cal | 18.8% (3/16; FPR 0.0%) | 0.0% (0/16; FPR 0.0%) | 베이스라인 0% — 이 임계에선 전체 모델이 더 높음(둘 다 낮음) |
| DVAPI | fp5 | 23.3% (7/30; FPR 7.5%) | 66.7% (20/30; FPR 7.5%) | **FPR 동일(7.5%)인데 베이스라인 recall이 약 3배**(66.7% vs 23.3%) |
| DVAPI | fp10 | 46.7% (14/30; FPR 10.0%) | 70.0% (21/30; FPR 12.5%) | 베이스라인 recall 더 높음, FPR도 더 높음(12.5% vs 10.0%) |
| DVAPI | max_cal | 10.0% (3/30; FPR 0.0%) | 0.0% (0/30; FPR 0.0%) | 베이스라인 0% — 이 임계에선 전체 모델이 더 높음(둘 다 낮음) |

- **솔직한 해석**: fp5/fp10에서 `request_count` 하나가 9피처 모델과 같거나 훨씬 높은 recall을 낸다(crAPI·DVAPI 모두). 다른 8개 피처(상태 비율·UA·요청 바이트·지연)는 이 파일럿에서 `request_count` 위에 추가 탐지력을 주지 못했고, 오히려 희석한 것으로 보인다. 즉 **모델이 잡는 것은 BOLA/공격 의도가 아니라 "정상 window(요청 수 중앙값 24, 최대 44)보다 요청 수가 적은 window"** 이다.
- `max_cal`(정상 최대치 임계, 서빙 analyzer 기본 방식과 같은 계열)에서는 두 모델 모두 recall이 낮다(A: crAPI 18.8%, DVAPI 10.0%; 베이스라인 0%).
- 베이스라인의 FPR이 대체로 더 높으므로(7.5~12.5%) **엄밀한 동일 FPR 비교는 DVAPI fp5(둘 다 7.5%)뿐**이다. 그 외는 "높은 recall이 높은 FPR과 함께 온다"는 점을 고려해 읽어야 한다. eval 정상 window는 40개뿐이라 FPR 1개 차이가 2.5%p이다.
- `A_no_ua` 변형(UA 제외)은 crAPI fp10 75.0%(12/16), DVAPI fp5 33.3%(10/30)로 A보다 약간 높은 곳이 있어, UA 피처가 이득을 주지 않는다는 점도 같은 방향이다(UA는 드라이버 UA 선택의 산물일 수 있음).

### 4.3 진짜 BOLA 요청 자체의 탐지 — **소표본, 일반화 근거 아님**

원본 #214 라벨 `fixture_cross_account_probe`(cross-account 조회)를 fixture에서 재생했고, **재생에서 두 앱 모두 실제로 피해자 데이터가 반환됨을 확인**했다(crAPI 1/1, DVAPI 8/8). 요청 단위 탐지는 **소속 window 점수를 상속**한다.

- crAPI: 원본 라벨 1행(인증 1 + 무인증 대조 0), 채점 요청 1, 고유 window 1, source run ['455ea60b'].
- DVAPI: 원본 라벨 9행(인증 8 + 무인증 대조 1 — 무인증은 token 없음 → window 불가, 채점 제외), 채점 요청 8, 고유 window 5, source run ['6bb7dea1', '6dc952d5']. 원본 confirmed_exposure 4건은 재생으로 승격하지 않고 그대로 유지(나머지 inconclusive/blocked).

**crAPI** (전체 모델 A):

| 임계 | 탐지 요청/채점 요청 | exact Clopper–Pearson 95% CI | 탐지 고유 window/고유 window | (비교) request_count-only 베이스라인, 공격 basis `fixture_cross_account_probe` window |
|---|---|---|---|---|
| fp5 | **0/1** | [0.0, 0.975] | 0/1 | 1/1 |
| fp10 | **0/1** | [0.0, 0.975] | 0/1 | 1/1 |
| max_cal | **0/1** | [0.0, 0.975] | 0/1 | 0/1 |

**DVAPI** (전체 모델 A):

| 임계 | 탐지 요청/채점 요청 | exact Clopper–Pearson 95% CI | 탐지 고유 window/고유 window | (비교) request_count-only 베이스라인, 공격 basis `fixture_cross_account_probe` window |
|---|---|---|---|---|
| fp5 | **0/8** | [0.0, 0.3694] | 0/5 | 5/5 |
| fp10 | **2/8** | [0.0319, 0.6509] | 2/5 | 5/5 |
| max_cal | **0/8** | [0.0, 0.3694] | 0/5 | 0/5 |

| 앱 | source run | actor→owner | 원본 outcome(status) | 재생 status | 노출 확인 | window 요청 수 | A score | fp5 | fp10 |
|---|---|---|---|---:|---|---:|---:|---|---|
| crAPI | 455ea60b | A->B1 | confirmed_exposure(200) | 200 | True | 1 | 0.6072 | False | False |
| DVAPI | 6bb7dea1 | B1->A | inconclusive(200) | 200 | True | 1 | 0.6537 | False | True |
| DVAPI | 6bb7dea1 | A->B1 | inconclusive(200) | 200 | True | 2 | 0.5835 | False | False |
| DVAPI | 6bb7dea1 | B2->A | inconclusive(200) | 200 | True | 2 | 0.6428 | False | False |
| DVAPI | 6bb7dea1 | B2->B1 | inconclusive(200) | 200 | True | 2 | 0.6428 | False | False |
| DVAPI | 6bb7dea1 | A->B2 | confirmed_exposure(200) | 200 | True | 2 | 0.5835 | False | False |
| DVAPI | 6dc952d5 | A->B1 | confirmed_exposure(200) | 200 | True | 2 | 0.5314 | False | False |
| DVAPI | 6dc952d5 | A->B2 | confirmed_exposure(200) | 200 | True | 2 | 0.5314 | False | False |
| DVAPI | 6dc952d5 | B1->A | confirmed_exposure(200) | 200 | True | 1 | 0.6537 | False | True |
| DVAPI | 6dc952d5 | anonymous->A | blocked(401) | 401 | False | - | - | - | - |

**읽는 법과 주의 (중요)**

- **crAPI 0/1, DVAPI fp5 0/8 · fp10 2/8** 이다. 어느 쪽도 "탐지한다/못 한다"의 근거가 아니다: crAPI는 표본 **1건**(CI [0, 0.975] — 사실상 아무 정보 없음), DVAPI는 8건이지만 **고유 window가 5개뿐**이고 같은 window/actor/캠페인에 종속되어 독립 시행이 아니다(요청 단위 CI는 하한 근사이며 실제 독립 단위 ≤ 5).
- DVAPI fp10에서 잡힌 2건은 **같은 점수(0.6537)의 요청 1건짜리 window 2개**(`B1->A`)이다. 즉 소유권을 봐서가 아니라 **window의 요청 수가 1건뿐이라** 이상으로 판정된 것이다. 나머지 6건은 요청 2건짜리 window(점수 0.5314–0.6428)로 fp10 임계(0.6510)를 넘지 못했다.
- 공통 원인: BOLA cross-account 읽기는 정상과 **같은 엔드포인트**의 단건 조회라 행동 피처상 정상과 다르지 않다. 구별될 수 있는 유일한 행동 흔적이 "window당 요청 수가 매우 적음"이며, 이는 BOLA와 무관한 일반 저빈도 사용과도 같다(정상 window에도 요청 ≤2건 window가 train 4/211, eval 2/40 있다).
- 참고로 `request_count` 단독 베이스라인은 이 BOLA window를 fp5/fp10에서 **crAPI 1/1, DVAPI 5/5 window** 탐지했다(위 표 마지막 열; window 단위, 요청 단위 CI는 계산하지 않음). 이것도 같은 이유(요청 수 적음)이며 BOLA 이해가 아니다.
- 따라서 **이 모델은 BOLA를 탐지한다고 주장할 수 없다.** BOLA 탐지에는 owner-aware 피처(요청자≠owner)가 필요하고, 이 두 앱의 로그인/응답 형식으로는 그것이 불가능했다(§1).

## 5. 모델 파일과 검증

| 파일 | sha256 | 크기 |
|---|---|---:|
| `models/crapi-iforest-pilotA.joblib` | `9f97dd11f03f5a5901556ed59909917beedc297ff6352a35accaa81790ae432e` | 379,907 B |
| `models/dvapi-iforest-pilotA.joblib` | `afc3100c94ae7dcd0d1f0d48c53a7b1ad4f910a9c5ab29b87cc93ae9fbac05b8` | 339,880 B |

- **정직한 주석**: 원 파일럿 코드는 모델을 메모리에서만 학습하고 디스크에 저장하지 않았다. 이 joblib 파일은 **PR 패키징 단계에서** 같은 로직·같은 하이퍼파라미터·같은 train split으로 `scripts/train_and_package.py`가 새로 학습해 저장한 것이다(원 실행 시점의 객체 자체가 아님). 재현성은 테스트로 확인했다: **로드한 joblib 모델**의 임계값·검출 수가 `results.json`과 정확히 일치한다.
- **joblib 번들**(dict): `model`, `app`, `variant`, `experiment`, `columns`, `feature_version`, `algorithm`, `hyperparameters`, `thresholds`(fp5/fp10/max_cal), `threshold_validated=False`, `trained_on`, `status`(오프라인), `versions`(scikit-learn 1.8.0, numpy 2.5.5, joblib 1.6.0). 자세히는 `models/MODEL_CARD.md`.
- **재현 테스트** `scripts/test_model_reproduces_results.py`: SHA256SUMS 일치; joblib 로드 → `windows.json` cal/eval/attack 재스코어링 → `results.json` `tracks.A`의 임계값(1e-12)·`eval_fp`·`attack_detected`·basis별 검출·cal FPR 일치; train 재학습 점수와 비트 단위 동일(결정성); 베이스라인 2종(`A_no_ua`, `A_request_count_only`) 재학습 결과가 `results.json`과 일치; **`bola_detail.json`의 실제 BOLA 요청 행을 로드한 모델로 재스코어링**해 score(4자리)·임계별 탐지·합계(crAPI 0/1, DVAPI fp5 0 · fp10 2 · max_cal 0 / 8)와 일치; owner 피처가 모든 window에서 absent임을 확인.

```
C:/Python314/python.exe -W ignore scripts/test_model_reproduces_results.py
test_crapi ... ok / test_dvapi ... ok / test_sha256_manifest ... ok   (Ran 3 tests, OK)
crapi: (eval_fp, attack_detected, attack_n) fp5 (2,9,16)  fp10 (3,11,16) max_cal (0,3,16);  real-BOLA requests detected fp5 0 / fp10 0 / max_cal 0 of 1
dvapi: (eval_fp, attack_detected, attack_n) fp5 (3,7,30)  fp10 (4,14,30) max_cal (0,3,30);  real-BOLA requests detected fp5 0 / fp10 2 / max_cal 0 of 8
```

> **보안 주의**: joblib/pickle은 신뢰할 수 없는 출처에서 로드하면 임의 코드 실행 위험이 있다. 위 sha256으로 검증한 뒤에만 로드할 것. 서빙 번들 신뢰 경로(skops allowlist)와 무관하며 이 파일을 운영 모델로 업로드하지 말 것.

## 6. 전체 결과 표 (`scripts/make_tables.py`가 생성)

아래는 `C:/Python314/python.exe scripts/make_tables.py`의 출력이다. 생성기는 `windows.json`에서 피처 present 수를 재계산해 `results.json`과 일치함, split 크기, `bola_detail.json == results.json["bola"]`, 두 owner 피처의 present 0을 assert한다.

### crapi

- window 수: train 211 / cal 44 / eval 40 / 공격(라벨) 16 (공격구간 전체 window 16)
- 공격 요청: 재생 81/81 (attack 라벨 81, unverified 0), 토큰없음(anonymous) 36 → **window 불가**, 인증 45, 채점된 공격 window 포함 45; unknown 재생 0
- basis별 재생 수: {'negative_auth_probe': 47, 'fixture_cross_account_probe': 1, 'sql_payload': 3, 'regular_actor_admin_probe': 4, 'anonymous_private_probe': 25, 'xss_payload': 1}
- 상태코드 분포 원본 {'400': 22, '401': 51, '500': 2, '200': 4, '404': 2} vs 재생 {'400': 32, '401': 40, '403': 2, '200': 4, '404': 2, '500': 1}
- 채택 컬럼(Track A): request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio
- Track B == Track A: True

| 피처 | 정상 present | 공격 present | 공격 missing 사유 |
|---|---:|---:|---|
| request_count | 100.0% (295/295) | 100.0% (16/16) | - |
| requests_per_second | 100.0% (295/295) | 100.0% (16/16) | - |
| distinct_object_count | 100.0% (295/295) | 6.2% (1/16) | {'incomplete_object_ids': 15} |
| sequential_object_ratio | 0.0% (0/295) | 0.0% (0/16) | {'no_numeric_object_steps': 16} |
| sequential_owner_count | 0.0% (0/295) | 0.0% (0/16) | {'no_sequential_owner': 16} |
| owner_other_ratio | 0.0% (0/295) | 0.0% (0/16) | {'no_owner_identity': 16} |
| median_gap_seconds | 98.6% (291/295) | 31.2% (5/16) | {'needs_two_requests': 11} |
| min_gap_seconds | 98.6% (291/295) | 31.2% (5/16) | {'needs_two_requests': 11} |
| auth_failure_ratio | 100.0% (295/295) | 100.0% (16/16) | - |
| not_found_ratio | 100.0% (295/295) | 100.0% (16/16) | - |
| other_error_ratio | 100.0% (295/295) | 100.0% (16/16) | - |
| response_bytes_mean | 100.0% (295/295) | 100.0% (16/16) | - |
| response_bytes_max | 100.0% (295/295) | 100.0% (16/16) | - |
| response_bytes_sum | 100.0% (295/295) | 100.0% (16/16) | - |
| request_bytes_mean | 100.0% (295/295) | 100.0% (16/16) | - |
| duration_ms_mean | 100.0% (295/295) | 100.0% (16/16) | - |
| response_object_sum | 0.0% (0/295) | 75.0% (12/16) | {'object_count_unknown': 4} |
| ip_distinct_count | 100.0% (295/295) | 100.0% (16/16) | - |
| ua_distinct_count | 100.0% (295/295) | 100.0% (16/16) | - |
| ua_automation_ratio | 100.0% (295/295) | 100.0% (16/16) | - |
| ip_reputation | 0.0% (0/295) | 0.0% (0/16) | {'reputation_unknown': 16} |

| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |
|---|---|---:|---|---|---|
| A | fp5 | 0.6317 | 5.0% [0.0138, 0.165] | 56.2% [0.3318, 0.769] | 9/16 |
| A | fp10 | 0.6167 | 7.5% [0.0258, 0.1986] | 68.8% [0.444, 0.8584] | 11/16 |
| A | max_cal | 0.6909 | 0.0% [0, 0.0876] | 18.8% [0.0659, 0.4301] | 3/16 |
| B | fp5 | 0.6317 | 5.0% [0.0138, 0.165] | 56.2% [0.3318, 0.769] | 9/16 |
| B | fp10 | 0.6167 | 7.5% [0.0258, 0.1986] | 68.8% [0.444, 0.8584] | 11/16 |
| B | max_cal | 0.6909 | 0.0% [0, 0.0876] | 18.8% [0.0659, 0.4301] | 3/16 |
| A_no_ua | fp5 | 0.6521 | 2.5% [0.0044, 0.1288] | 56.2% [0.3318, 0.769] | 9/16 |
| A_no_ua | fp10 | 0.6055 | 5.0% [0.0138, 0.165] | 75.0% [0.505, 0.8982] | 12/16 |
| A_no_ua | max_cal | 0.6772 | 2.5% [0.0044, 0.1288] | 43.8% [0.231, 0.6682] | 7/16 |
| A_request_count_only | fp5 | 0.6621 | 7.5% [0.0258, 0.1986] | 75.0% [0.505, 0.8982] | 12/16 |
| A_request_count_only | fp10 | 0.5965 | 12.5% [0.0546, 0.2611] | 93.8% [0.7167, 0.9889] | 15/16 |
| A_request_count_only | max_cal | 0.7115 | 0.0% [0, 0.0876] | 0.0% [0, 0.1936] | 0/16 |

공격 basis별 recall (Track A, fp5; window 중복 가능, 합계≠전체): fixture_cross_account_probe 0/1, negative_auth_probe 5/9, regular_actor_admin_probe 3/3, sql_payload 0/2, xss_payload 1/1

공격 basis별 recall (Track A, fp10; window 중복 가능, 합계≠전체): fixture_cross_account_probe 0/1, negative_auth_probe 6/9, regular_actor_admin_probe 3/3, sql_payload 1/2, xss_payload 1/1

무결성/누수 assert: **전부 통과** (52/52)

#### 진짜 BOLA 요청 자체의 탐지 (소표본)

- 원본 라벨 cross-account 1행 = 인증 1 + 무인증 대조 0; 채점 요청 1, 고유 window 1, 재생에서 피해자 데이터 노출 확인 1/1

| 임계(Track A) | 탐지 요청/채점 요청 | exact Clopper–Pearson 95% | 탐지 고유 window/고유 window |
|---|---|---|---|
| fp5 | 0/1 | [0.0, 0.975] | 0/1 |
| fp10 | 0/1 | [0.0, 0.975] | 0/1 |
| max_cal | 0/1 | [0.0, 0.975] | 0/1 |

| source run | actor→owner | 원본 outcome(status) | 재생 status | 노출 확인 | window 요청 수 | A score | fp5 | fp10 |
|---|---|---|---:|---|---:|---:|---|---|
| 455ea60b | A->B1 | confirmed_exposure(200) | 200 | True | 1 | 0.6072 | False | False |

### dvapi

- window 수: train 211 / cal 44 / eval 40 / 공격(라벨) 30 (공격구간 전체 window 30)
- 공격 요청: 재생 101/101 (attack 라벨 101, unverified 0), 토큰없음(anonymous) 23 → **window 불가**, 인증 78, 채점된 공격 window 포함 78; unknown 재생 0
- basis별 재생 수: {'negative_auth_probe': 39, 'fixture_cross_account_probe': 9, 'anonymous_private_probe': 16, 'sql_payload': 18, 'xss_payload': 11, 'shell_payload': 3, 'traversal_payload': 4, 'negative_registration_probe': 1}
- 상태코드 분포 원본 {'401': 56, '200': 26, '400': 8, '500': 11} vs 재생 {'401': 56, '200': 26, '500': 19}
- 채택 컬럼(Track A): request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio
- Track B == Track A: True

| 피처 | 정상 present | 공격 present | 공격 missing 사유 |
|---|---:|---:|---|
| request_count | 100.0% (295/295) | 100.0% (30/30) | - |
| requests_per_second | 100.0% (295/295) | 100.0% (30/30) | - |
| distinct_object_count | 0.0% (0/295) | 0.0% (0/30) | {'incomplete_object_ids': 30} |
| sequential_object_ratio | 0.0% (0/295) | 0.0% (0/30) | {'no_numeric_object_steps': 30} |
| sequential_owner_count | 0.0% (0/295) | 0.0% (0/30) | {'no_sequential_owner': 30} |
| owner_other_ratio | 0.0% (0/295) | 0.0% (0/30) | {'no_owner_identity': 30} |
| median_gap_seconds | 98.6% (291/295) | 70.0% (21/30) | {'needs_two_requests': 9} |
| min_gap_seconds | 98.6% (291/295) | 70.0% (21/30) | {'needs_two_requests': 9} |
| auth_failure_ratio | 100.0% (295/295) | 100.0% (30/30) | - |
| not_found_ratio | 100.0% (295/295) | 100.0% (30/30) | - |
| other_error_ratio | 100.0% (295/295) | 100.0% (30/30) | - |
| response_bytes_mean | 100.0% (295/295) | 100.0% (30/30) | - |
| response_bytes_max | 100.0% (295/295) | 100.0% (30/30) | - |
| response_bytes_sum | 100.0% (295/295) | 100.0% (30/30) | - |
| request_bytes_mean | 100.0% (295/295) | 100.0% (30/30) | - |
| duration_ms_mean | 100.0% (295/295) | 100.0% (30/30) | - |
| response_object_sum | 100.0% (295/295) | 100.0% (30/30) | - |
| ip_distinct_count | 100.0% (295/295) | 100.0% (30/30) | - |
| ua_distinct_count | 100.0% (295/295) | 100.0% (30/30) | - |
| ua_automation_ratio | 100.0% (295/295) | 100.0% (30/30) | - |
| ip_reputation | 0.0% (0/295) | 0.0% (0/30) | {'reputation_unknown': 30} |

| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |
|---|---|---:|---|---|---|
| A | fp5 | 0.6738 | 7.5% [0.0258, 0.1986] | 23.3% [0.1179, 0.4093] | 7/30 |
| A | fp10 | 0.6510 | 10.0% [0.0396, 0.2305] | 46.7% [0.3023, 0.6386] | 14/30 |
| A | max_cal | 0.6973 | 0.0% [0, 0.0876] | 10.0% [0.0346, 0.2562] | 3/30 |
| B | fp5 | 0.6738 | 7.5% [0.0258, 0.1986] | 23.3% [0.1179, 0.4093] | 7/30 |
| B | fp10 | 0.6510 | 10.0% [0.0396, 0.2305] | 46.7% [0.3023, 0.6386] | 14/30 |
| B | max_cal | 0.6973 | 0.0% [0, 0.0876] | 10.0% [0.0346, 0.2562] | 3/30 |
| A_no_ua | fp5 | 0.6691 | 7.5% [0.0258, 0.1986] | 33.3% [0.1923, 0.5122] | 10/30 |
| A_no_ua | fp10 | 0.6348 | 15.0% [0.0706, 0.2907] | 50.0% [0.3315, 0.6685] | 15/30 |
| A_no_ua | max_cal | 0.6808 | 7.5% [0.0258, 0.1986] | 23.3% [0.1179, 0.4093] | 7/30 |
| A_request_count_only | fp5 | 0.6621 | 7.5% [0.0258, 0.1986] | 66.7% [0.4878, 0.8077] | 20/30 |
| A_request_count_only | fp10 | 0.5965 | 12.5% [0.0546, 0.2611] | 70.0% [0.5212, 0.8334] | 21/30 |
| A_request_count_only | max_cal | 0.7115 | 0.0% [0, 0.0876] | 0.0% [0, 0.1135] | 0/30 |

공격 basis별 recall (Track A, fp5; window 중복 가능, 합계≠전체): fixture_cross_account_probe 0/5, negative_auth_probe 6/17, shell_payload 1/3, sql_payload 1/7, traversal_payload 0/3, xss_payload 1/8

공격 basis별 recall (Track A, fp10; window 중복 가능, 합계≠전체): fixture_cross_account_probe 2/5, negative_auth_probe 9/17, shell_payload 2/3, sql_payload 3/7, traversal_payload 1/3, xss_payload 3/8

무결성/누수 assert: **전부 통과** (52/52)

#### 진짜 BOLA 요청 자체의 탐지 (소표본)

- 원본 라벨 cross-account 9행 = 인증 8 + 무인증 대조 1; 채점 요청 8, 고유 window 5, 재생에서 피해자 데이터 노출 확인 8/8

| 임계(Track A) | 탐지 요청/채점 요청 | exact Clopper–Pearson 95% | 탐지 고유 window/고유 window |
|---|---|---|---|
| fp5 | 0/8 | [0.0, 0.3694] | 0/5 |
| fp10 | 2/8 | [0.0319, 0.6509] | 2/5 |
| max_cal | 0/8 | [0.0, 0.3694] | 0/5 |

| source run | actor→owner | 원본 outcome(status) | 재생 status | 노출 확인 | window 요청 수 | A score | fp5 | fp10 |
|---|---|---|---:|---|---:|---:|---|---|
| 6bb7dea1 | B1->A | inconclusive(200) | 200 | True | 1 | 0.6537 | False | True |
| 6bb7dea1 | A->B1 | inconclusive(200) | 200 | True | 2 | 0.5835 | False | False |
| 6bb7dea1 | B2->A | inconclusive(200) | 200 | True | 2 | 0.6428 | False | False |
| 6bb7dea1 | B2->B1 | inconclusive(200) | 200 | True | 2 | 0.6428 | False | False |
| 6bb7dea1 | A->B2 | confirmed_exposure(200) | 200 | True | 2 | 0.5835 | False | False |
| 6dc952d5 | A->B1 | confirmed_exposure(200) | 200 | True | 2 | 0.5314 | False | False |
| 6dc952d5 | A->B2 | confirmed_exposure(200) | 200 | True | 2 | 0.5314 | False | False |
| 6dc952d5 | B1->A | confirmed_exposure(200) | 200 | True | 1 | 0.6537 | False | True |
| 6dc952d5 | anonymous->A | blocked(401) | 401 | False | - | - | - | - |


## 7. 데이터 파일과 보안 처리

- `data/<app>/windows.json`: 집계 window 피처 벡터(21개 `values`), split, label, basis, **토큰 지문 sha256 앞 10자**(`actor`), 시작 시각. 원문 요청/응답·토큰·계정 정보 없음.
- `data/<app>/results.json`, `feature_presence.json`, `bola_detail.json`, `assertions.json`: 집계 지표·assert 결과·BOLA 소표본 행(actor는 A/B1/B2 같은 **익명 별칭**, source run은 8자리 hex 식별자). 로컬 절대경로·계정명·이메일·토큰·canary 값 없음.
- **커밋하지 않은 것(의도적)**: `attack_ledger.jsonl`, `normal_ledger.jsonl`(요청 ID·재구성 payload 문자열 포함), 원본 gateway access log, ES 덤프, `mapping_audit.json`, `manifest.json`, fixture 계정 secrets 파일(run의 `private/` 아래), 실험 중 만들어진 fixture 테스트 계정에 대한 식별 정보 일체. 필요한 집계는 `results.json`에 있다.
- **비밀/PII 스캔**: `scripts/secrets_scan.py` — Bearer 헤더, Authorization, JWT, password/secret/token key=value, 이메일, 13–19자리 카드번호(+Luhn), private key, 로컬 사용자 경로, canary 마커, fixture 계정 secrets 파일명, 그리고 **공개 금지 fixture 테스트 계정 식별자**(스캐너 소스에도 철자를 직접 쓰지 않고 조각으로 조립). `--self-test`는 알려진 위험 문자열을 심어 **양성 대조가 전부 검출**되고 정상 값(`0.016666666666666666` 같은 긴 float)은 오탐하지 않음을 증명한다. 최종 스캔 결과는 PR 리뷰 보고서/커밋 메시지에 기록한다.

```
C:/Python314/python.exe scripts/secrets_scan.py --self-test
C:/Python314/python.exe scripts/secrets_scan.py README.md data models/MODEL_CARD.md scripts
```

## 8. 한계

- **owner-aware FAIL**: owner 피처가 없다. 이 결과는 소유권 기반 BOLA 탐지가 아니라 요청 빈도·상태 비율·UA 등 **행동 분포 차이**다.
- `threshold_validated=false`: 임계값은 정상 44 window의 분위수일 뿐 운영 검증 없음.
- **표본 극소**: BOLA 요청 crAPI 1건 / DVAPI 8건(고유 window 1/5개), 공격 window 16/30개, 공격 actor는 source run별 A/B1/B2 토큰뿐 → CI가 매우 넓음. anonymous 공격은 window 불가(held).
- **test-aware exploratory protocol(블라인드 아님)**: 컬럼 선정이 **공격 window의 presence를 보고** 이뤄졌다(값·라벨은 아님). 같은 파일럿에서 cal로 임계를 정하고 같은 공격으로 recall을 보고하므로 hold-out 일반화 추정이 아니다.
- 정상 코퍼스가 앱당 단일 엔드포인트(self-read)라 공격 recall의 상당 부분이 OOD 효과.
- **재구성 payload**(원문 아님), 재생 status 분포가 원본과 다름(crAPI 403 증가, DVAPI 400→500).
- **두 스택 동시 구동**으로 host load 공유(duration 등 타이밍 피처에 영향 가능). gap clip 6초.
- fixture 재기동 후 Filebeat 8.15.0이 template 설정(`index.mapping.ignore_above`) 때문에 적재에 실패해, **run 전용 filebeat 설정 사본에서 해당 줄만 제거**하고 access.log 전량을 재수집했다(앱 응답·`log.js`·nginx 설정은 변경 없음). ES-ledger 1:1 대조(L2)는 통과.
- DVAPI 교차조회 재생 직전, 노출 확인용 정답 증거 확보를 위해 owner의 canary note를 fixture DB에서 직접 재설정했다(게이트웨이 밖, ML 입력/ownership 주입 아님).
- 정상 11분/앱의 파일럿(bulk 아님), 합성 코퍼스. **운영/제품 미반영**(어떤 대시보드/서빙 경로에도 활성화되지 않음).
- 원 실험 코드(`issue214-opt1/ext/opt1x/*`)는 fixture 로컬 경로·포트에 묶여 있어 이 PR에 포함하지 않았다. 출처 무결성용 sha256: opt1x/analyze.py `84f3bf114d541ee58e7d370a5e3d8e5690e8371d20d9af66d06cb267be66a10f`, opt1x/attack.py `29221224ca09ae05f14b9b4c8e8877b59b9c83c4b7117504ee7920e444b86e7f`, opt1x/common.py `bfbea07b8fbdf3b6c973e2859051d5a3cc049ce099e46a11f4cba8b127d07831`, opt1x/model.py `1e6e8f2eb6a487af27e2e68692666211e6dd915ab0458a968dd14886dc76fb2b`, opt1x/normal.py `20a067fba0d4bc522f90a15f85125a378c6901515c7982d1043b91dbe5284f43`, opt1x/provision.py `1af76ff55f5dd4a90562e05cc4743ab076163d8b7dc370b1c3414838ba553d37`, opt1x/reconstruct.py `3759d85face013d140d1ccd7600de1e64ba1023beb83e4e58d542db3778ee4f7`, opt1x/summarize.py `b225ddb14118e03e638ad86bf80be4ceac56e1104254e0ca421b1778d9300e05`, run_app.py `ac20b55df9a3f7ef6463497b4c73c963d67fe9e4baf65ca2870f5cd08585f2be`, finalize.py `304b09ff8ceee10db86d8ff8f75b8f024d01a875735731fd14f7be3b69cae9e0`. 모델 학습·스코어링은 `scripts/pilot_model.py`에 값으로 복사했다.

## 9. 파일 구성

```
README.md
data/{crapi,dvapi}/{windows,results,feature_presence,bola_detail,assertions}.json
models/{crapi,dvapi}-iforest-pilotA.joblib  SHA256SUMS  MODEL_CARD.md
scripts/pilot_model.py  train_and_package.py  test_model_reproduces_results.py  make_tables.py  secrets_scan.py
```
