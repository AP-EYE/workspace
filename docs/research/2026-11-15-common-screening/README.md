# 공통 피처로 규칙·ML·SemIf를 선택하고 2차로 전달하기

2026-11-15. [#172](https://github.com/AP-EYE/workspace/issues/172)에서 먼저 만든 실행 가능한 임시안이다. [#174](https://github.com/AP-EYE/workspace/issues/174) 피처, [#175](https://github.com/AP-EYE/workspace/issues/175) 학습·평가, [#176](https://github.com/AP-EYE/workspace/issues/176) 2차 JSON의 최종 합의를 대신하지 않는다.

## A. 구현한 경로

```text
게이트웨이 공통 이벤트
  → 비밀값 제거·식별자 가명화
  → API·요청자·시간 구간별 공통 피처
  → 규칙 / 학습한 통계 모델 / SemIf 중 하나 선택
  → 정상은 모델 호출 없이 반환
  → 의심·모델의 정보 부족은 숫자 요약으로 2차 설명 요청
  → 1차 결과·LLM 설명·권한 판정을 별도 필드로 반환
```

현재 제품의 운영 화면에 새 선택 메뉴를 추가한 것은 아니다. **Python API와 비교 CLI에서 위 경로를 구현하고 실제 로컬 모델로 실행했다.** 기존 규칙 분석기·ARTEX 실행·대시보드 계약은 변경하지 않았다.

| 구현 | 파일 | 역할 |
|---|---|---|
| 수집 이벤트→피처 | [features.py](../../../src/ap_eye/screening/features.py) | 실제 수집 필드 투영, 구간 집계, 결측 이유, 시간 분리 |
| 공통 입력 분석기 | [analyzers.py](../../../src/ap_eye/screening/analyzers.py) | 고정 규칙, 학습 거리 모델, IsolationForest 대조군, SemIf |
| 단일 분석기 선택 | [pipeline.py](../../../src/ap_eye/screening/pipeline.py) | 선택한 분석기 한 개만 실행한 뒤 handoff |
| 2차 전달 | [handoff.py](../../../src/ap_eye/screening/handoff.py) | 기존 숫자 요약 계약 적용, 호출 횟수, 실패 분리 |
| 로컬 설명 모델 | [local_gguf.py](../../../src/ap_eye/model/backends/local_gguf.py) | 지정 GGUF의 CPU 설명 생성, 길이 제한·자원 해제 |
| 비교 실행기 | [screening_compare.py](../../../src/ap_eye/research/screening_compare.py) | 같은 사례의 여러 방식 비교와 증거 저장 |

`pipeline.screen()`은 선택한 1차 분석기만 실행한다. 비교 CLI는 연구 목적으로 모든 방식을 실행한 다음 선택한 방식의 결과를 2차로 보낸다. 두 경로를 혼동하지 않는다.

## B. 현재 수집 필드에서 정한 피처

기준 소스는 [게이트웨이 로그](../../../src/ap_eye/gateway/log.js), [공통 이벤트 변환](../../../src/ap_eye/collector/gateway.py), [기존 비밀값 제거 함수](../../../src/ap_eye/analyzers/security_features.py)다. 기존 운영 규칙용 `normalize_events`는 응답 크기·지연 시간을 제외하므로, 그 저장 결과를 사용하면 해당 값은 결측이다. 새 투영 함수는 공통 수집 이벤트에서 직접 읽는다.

| 피처 | 단위·계산 | 필요한 수집 값 | 결측 조건 |
|---|---|---|---|
| `requests_per_second` | 구간 요청 수 / 구간 초 | 시간·API·요청자 | 관측 범위를 보증하지 못하면 구간 생성을 거부 |
| `distinct_record_ids` | 구간의 서로 다른 객체 식별자 수 | 경로에서 명확히 추출한 단일 객체 식별자 | 한 요청이라도 식별자 미확인, 빈 구간 |
| `median_gap_seconds` | 정렬한 요청 간격의 중앙값 | 시간 | 요청 2건 미만 |
| `auth_failure_ratio` | 401·403 건수 / 요청 수 | 상태 코드 | 빈 구간 |
| `server_error_ratio` | 5xx 건수 / 요청 수 | 상태 코드 | 빈 구간 |
| `response_body_bytes_mean` | 요청당 응답 본문 바이트의 평균 | `response.bytes` | 한 건이라도 누락·형식 오류 |
| `request_body_bytes_mean` | 요청당 요청 본문 바이트의 평균 | `request.bytes` | 한 건이라도 누락·형식 오류 |
| `duration_ms_mean` | 요청당 소요 시간 평균 | `duration_ms` | 한 건이라도 누락·형식 오류 |
| `response_object_count_mean` | 이번 구현에서는 계산하지 않음 | 현재 공통 수집 이벤트에 없음 | `not_collected` |
| `ip_reputation` | 이번 구현에서는 계산하지 않음 | 현재 공통 수집 이벤트에 없음 | `not_collected` |

각 구간의 피처 키는 항상 있고 값은 숫자다. 구할 수 없는 값은 `null`이 아니라 `-1`이며(모든 피처가 0 이상이라 -1은 평소 나오지 않는다, #179 문서 4절), `missing`에 결측 이유가 남는다. 피처가 -1이면 참조 구간에서 제외하고, 평가 구간에서 -1이면 정상으로 통과시키지 않고 `unavailable`로 둔다. 일부 응답 크기만 남아 있어도 평균을 전체 요청의 평균처럼 쓰지 않는다. 누락을 0으로 채우지 않는다. 바이트는 0~1,000,000,000, 지연 시간은 0~86,400,000ms의 유한 숫자만 받는다.

요청자와 객체 식별자는 키 기반 HMAC으로 가명화한다. 본문·쿼리·헤더·IP·UA 원문은 새 피처 이벤트에 복사하지 않는다. 익명 요청을 같은 사용자로 묶지 않는다. 익명 전용 모델은 이번 범위에 없다. 단일 객체 식별자를 경로에서 명확히 구분하지 못하면 이벤트의 식별자는 `null`이다(피처 값이 아니라 이벤트 필드).

실제 데이터에는 설치별 비공개 가명화 키를 제공해야 한다. 예제 실행기의 공개 고정 키는 가상 데이터 재현용이다.

## C. 공통 입력과 결측 처리

피처 버전은 `screening-features/0`이다. 학습·보정 구간에서 완전히 확보되는 피처 목록을 먼저 고정한다. 평가 사례를 보고 피처를 새로 고르지 않는다.

공통 frame에는 기존 벡터 계약의 `api_id`, `features`, `baseline_windows`, `observed_window`와 다음 메타데이터가 들어간다.

| 필드 | 의미 |
|---|---|
| `case_id` | 사례 식별자. 평가 기대값은 포함하지 않음 |
| `reference_id` | 학습·보정 구간 묶음의 해시 |
| `feature_version` | 피처 정의 버전 |
| `reference_end` | 보정 구간의 끝 |
| `observed_start`, `observed_end` | 평가 구간. 과거 기준선 이후여야 함 |
| `window_seconds` | 구간 길이. 이번 실험은 60초 |
| `missing` | 관측에서 빠진 값과 이유 |
| `excluded_features` | 기준선에서 확보하지 못해 처음부터 제외한 피처 |

규칙·ML·SemIf는 **같은 frame**을 받는다. 고정한 피처가 평가 구간에서 빠지면 분석기는 `unavailable`과 1차 `insufficient`로 반환한다. 정상으로 처리하거나 사례별로 입력 차원을 바꾸지 않는다.

실행 실패 `error`, 입력·설정 부족 `unavailable`, 모델이 실행된 후 고른 `insufficient`는 따로 기록한다.

## D. 학습·보정·평가를 나눈 방법

이번 자료는 실행기가 직접 만든 **가상 게이트웨이 로그**다. 실제 게이트웨이 이벤트 변환 코드를 통과시켰지만 운영 수집 데이터는 아니다.

1. 앞의 16개 구간으로 평균·스케일 또는 IsolationForest를 학습한다.
2. 그다음 8개 구간으로 이상 점수의 임계값을 정한다.
3. 이후 7개 구간을 같은 입력으로 비교한다.

기준선은 API·요청자·구간 길이가 동일해야 한다. 시간대가 없는 시각, 겹치거나 뒤집힌 구간, 기준선보다 앞선 평가 구간은 거부한다. 적어도 학습 8개·보정 4개 구간이 필요하다. 전체 캡처 범위는 호출자가 별도로 선언해야 한다. 첫·마지막 이벤트 시각만으로 누락 없는 수집을 가정하지 않는다.

이 분리는 **이미 관측한 요청자의 미래 구간**을 평가하기 위한 것이다. 처음 보는 사용자에 대한 일반화 시험은 아니다. 학습 자료의 정상 기대값도 작성자가 정한 값이며 공격이 없다고 독립 검증된 것은 아니다.

## E. 비교한 분석기

### 규칙: `window-rules-provisional`

같은 공통 피처에서 과거 최댓값의 3배 초과, 요청 간격의 과거 최솟값 1/3 미만 등을 확인한다. 비율에는 0.2 하한을 둔다. 모두 시험용 고정 조건이다. 기존 `baseline-rules` 규칙 팩과 구분한다.

### 최소 학습 모델: `window-standardized-distance`

학습 구간에서 피처별 평균과 스케일을 학습한다. 평가값을 같은 기준으로 표준화한 뒤 절댓값 중 가장 큰 값을 이상 점수로 사용한다. 보정 구간의 최대 점수를 임계값으로 사용한다. 평가 데이터는 평균·스케일·임계값 계산에 넣지 않는다.

이는 단순한 학습 기반 통계 기준선이다. 복잡한 시계열 모델이나 검증된 운영 모델이 아니다. 분산이 없는 피처는 scikit-learn의 스케일 1 처리를 따른다. 보정 구간의 최대값이 특정 오탐률을 보장하지는 않는다. [StandardScaler 공식 문서](https://scikit-learn.org/stable/modules/generated/sklearn.preprocessing.StandardScaler.html)

### ML 대조군: `window-isolation-forest`

100개 트리, `random_state=172`, `contamination=auto`로 학습했다. `-score_samples`를 이상 점수로 쓰고 보정 구간의 최대 점수를 임계값으로 사용했다. [IsolationForest 공식 문서](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.IsolationForest.html)

### SemIf: `window-semif-provisional`

같은 피처의 현재값·과거 중앙값·최댓값·배율을 코드로 문장화한다. 정책 없이 이상징후 검토가 필요한지를 묻는다. 점수는 `1 - P(normal)`이며 0.05는 여전히 검증 전 임시값이다. 기존 제품 SemIf 어댑터의 기본 질문은 별도로 유지했다.

최댓값 선택지와 임계값 적용 결과는 둘 다 보존한다. 입력 수치가 같아도 질문·선택지 문구에 따라 결과가 바뀔 수 있다.

## F. 2차 연결과 판정 경계

1차에서 `normal`이면 2차 모델을 호출하지 않는다. `suspect` 또는 실행 성공 후의 `insufficient`는 기존 숫자 요약 계약을 통해 넘긴다. 1차 `unavailable`·`error`는 모델 호출 없이 사유를 보존한다.

전달하는 것은 실제 이상 점수·임계값, 숫자 피처, 과거 범위와의 숫자 비교다. 과거 범위 이탈은 계산한 관측 사실이며 ML의 개별 피처 기여도라고 주장하지 않는다. 모델·규칙의 선택 근거를 새로 지어내지 않는다. 요청자·API ID·본문·헤더·쿼리 원문은 2차 프롬프트에 들어가지 않는다.

2차는 지정한 로컬 GGUF를 CPU에서 읽는다. 출력 토큰 수를 제한하고 길이 제한으로 잘린 답변은 오류로 처리한다. 자동 모델 다운로드·외부 서버·다른 모델 fallback은 없다. 이 백엔드의 출력 토큰 제한은 벽시계 시간 제한을 의미하지 않는다.

반환 JSON은 다음 세 필드를 분리한다.

- `first_stage`: 입력이 같을 때 어떤 분석기가 어떤 신호를 냈는지
- `ai_explanation`: 2차 설명 또는 설명 실패 상태
- `judgment`: 현재는 `verdict=보류`, `confidence=null`, `evidence_refs=[]`

권한 근거가 없으므로 LLM 설명이 생성돼도 정상·BOLA로 확정하지 않는다. 기존 설정 검증은 `ollama` 형식만 지원하여 handoff는 그 설정을 검증용으로 사용하고 실제 모델은 명시적 backend 인자로 받는다. 서버 호출은 하지 않으며, 모델 버전은 잘못 추정하지 않고 `unknown`으로 남긴다. 설정 파일의 새로운 backend 종류를 추가한 것은 아니다.

## G. 실행 결과

최종 실행 근거는 `evidence/run-02`에 보존한다. 앞선 `run-01`은 최초 통합 실행이다. 최종 실행에서는 2차에 과거 범위 비교를 추가하고 선택 경로·로컬 파일 검사를 보완했다. 어느 결과도 덮어쓰지 않았다.

- [사례별 결과표·비교 그래프](evidence/run-02/observations.md)
- [공통 frame](evidence/run-02/frames.json), [학습·보정 구간](evidence/run-02/reference.json)
- [분석기 원시 결과](evidence/run-02/comparison.json), [2차 전달·실제 설명·보류 판정](evidence/run-02/handoff.json)
- [실행 환경·소스 해시](evidence/run-02/provenance.json), [실행·무결성 검증](evidence/run-02/verification.json)

작성한 7사례는 평소 구간, 요청 급증, 응답 크기 급증, 객체 접근 수 증가, 거부 응답 증가, 응답 크기 누락, 빈 구간이다. **독립 검토된 정답이 아니므로 정확도·재현율·오탐률을 계산하지 않는다.**

- 규칙과 최소 학습 모델은 이번 수작업 의심 사례 4개를 검토 후보로 표시했다.
- IsolationForest 대조군은 해당 4개를 정상으로 넘겼다. 이 실패를 제외하거나 숨기지 않았다.
- SemIf는 요청 급증·객체 수 증가·거부 응답 증가를 검토 후보로 표시했지만 응답 크기 급증은 정상으로 넘겼다.
- 모든 방식은 응답 크기 누락과 빈 구간을 정상으로 처리하지 않았다.
- 선택한 최소 ML의 요청 급증 사례 1건을 실제 로컬 LLM 설명으로 연결했다. 정상 구간은 호출 0회다.
- 나머지 의심 후보는 1회 설명 시연 예산 때문에 `pending`으로 남겼다. 설명 완료로 표시하지 않았다.

이 자료를 본 뒤 단순 학습 거리 모델을 추가한 탐색 순서이므로, 모델 선택의 독립 성능 근거로 사용할 수 없다. 다음 검증에서는 현재 설정을 고정한 뒤 별도 데이터를 사용해야 한다.

## H. 재현

`src`에서 실행한다. 아래는 현재 PC의 설치 경로다. `--output`에는 새 폴더를 지정한다.

```bat
set "SEMIF_HOME=D:\SJH_Data\Projects\semif-1f2dea3"
set "AP_EYE_SEMIF_GGUF=%SEMIF_HOME%\models\gguf\Qwen3-4B-Q4_K_M.gguf"
set "AP_EYE_SEMIF_TOKENIZER=%SEMIF_HOME%\models\tokenizer"
set "AP_EYE_SEMIF_REVISION=1cfa9a7208912126459214e8b04321603b3df60c"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
"%SEMIF_HOME%\.venv\Scripts\python.exe" -B -m ap_eye.research.screening_compare ^
  --output ../docs/research/2026-11-15-common-screening/evidence/run-03 ^
  --selected ml --semif --explain --gguf "%AP_EYE_SEMIF_GGUF%"
```

SemIf 환경에 추가한 의존성은 `scikit-learn==1.6.0`과 프로젝트의 PostgreSQL 드라이버다. 드라이버는 기존 경로 정규화 모듈의 import 때문에 필요하며, 이 실험은 DB를 연결하거나 수정하지 않는다. 실제 패키지 버전은 실행 검증 JSON에 기록한다.

규칙과 ML만 먼저 비교하려면 `--semif --explain --gguf ...`를 생략한다. 이때 SemIf는 `unavailable`이다. 선택 옵션은 `--selected rules`, `--selected ml`, `--selected semif`다. 실제 2차 실행은 비교 CLI에서 한 후보만 수행한다.

같은 피처에서 선택한 분석기만 실행하려면 아래 Python API를 사용한다. 이 예는 가상 자료의 평소 구간이므로 2차 모델을 호출하지 않는다.

```python
from ap_eye.research.screening_compare import fixture
from ap_eye.screening.features import Reference
from ap_eye.screening.analyzers import Rules, StandardizedDistance, SemIf
from ap_eye.screening.pipeline import screen

_, training, calibration, cases, _ = fixture()
reference = Reference(training, calibration)
frame = reference.frame(cases[0][1], case_id=cases[0][0])
stages = {"rules": Rules(reference), "ml": StandardizedDistance(reference), "semif": SemIf(reference)}
result = screen(frame, stages, selected="ml")
assert result["first_stage_state"] == "normal"
assert result["model_calls"] == 0
```

실제 자료는 `read_gateway_log`로 공통 수집 이벤트를 만든 뒤 `collector_events`로 투영한다. 캡처 범위·기준선 구간·요청자 묶음은 수집 근거로 지정해야 한다. 위 fixture의 시각·가명화 키·기대값을 실제 데이터에 그대로 쓰지 않는다.

저장된 결과표와 PNG를 다시 만들려면 레포 루트에서 다음 명령을 실행한다. 모델은 호출하지 않는다.

```bat
python docs/research/2026-11-15-common-screening/report.py --run docs/research/2026-11-15-common-screening/evidence/run-02
```

## I. 검증과 다음 반영 지점

104개 회귀 테스트가 통과했다. 검사 범위는 경계 시각·미래 구간 제외, 다른 요청자·API 분리, 결측·잘못된 숫자, 비밀값 제거, 기준선 고정, 선택하지 않은 분석기 호출 0회, 모델 실패 격리, 잘린 설명 거부, 기존 분석기·설명 계약이다. [테스트 기록](regression-tests.txt)

- #174의 피처 명칭·단위·결측 처리가 확정되면 `features.py`와 frame 버전을 맞춘다.
- #175의 독립 데이터로 학습·보정·평가를 다시 수행한다. 공격 혼입 조건과 새 사용자에 대한 평가를 추가해야 한다.
- #176과 JSON 필드·근거 참조·화면 표시를 합의한다. 현재 `evidence_refs`가 빈 보류 판정을 최종 권한 검증 완료로 읽지 않는다.
- 운영 화면 실시간 경로 연결: `AP_EYE_FIRST_STAGE=semif`로 운영 서버를 띄우면 게이트웨이 수집 창마다 `window-semif-with-numeric-guard`가 1차 선별을 하고 결과를 #176 2차 작업 대기열에 넣는다. 기본값은 `rules`(기존 규칙 엔진)다. 기준선은 같은 요청자·API의 직전 비어 있지 않은 창 12개(학습 8, 보정 4)이고, 모자라면 `insufficient_baseline`(정상 아님)으로 2차에 넘긴다. SemIf가 설치되지 않은 서버에서는 수치 가드만 동작하고, 가드 알림이 없으면 `unavailable`로 남긴다. 2026-11-20 이 PC(CPU, `Qwen3-4B-Q4_K_M.gguf`, llama.cpp, 16 threads)에서 실제 SemIf로 확인했다: 같은 요청자의 평소 창은 `normal`(0.9999996), 40개 객체 급증 창은 `suspect`(0.99997, 수치 가드도 발동), 호출당 약 6.8초(첫 호출은 모델 적재 포함 26.8초). 게이트웨이 반영부터 DB 저장·2차 등록까지는 `test_live_import_runs_real_semif_and_registers_suspect_for_stage2`로 확인한다. 위 SemIf 환경 변수를 설정하고 SemIf venv의 Python으로 실행하며, 변수가 없으면 이 테스트는 건너뛴다. 합성 시험 창 2개의 확인이며 탐지 성능 근거가 아니다.
- 실시간 경로 한계(#187 리뷰): 기준선 창의 수집 완결성은 확인하지 않는다. 확인된 유실은 `min_valid_start`로 빠지지만, 게이트웨이 재시작처럼 기록 자체가 안 된 유실은 알 수 없다. 개수·합계 피처는 유실되면 기준이 낮아져 더 민감해지지만, 비율 피처는 정상 요청만 빠지면 기준 비율이 올라갈 수 있다. 예: 기준 창 하나의 `auth_failure_ratio`가 0.8이 되면 수치 가드 한도가 2.4가 되어 비율(최대 1.0)로는 가드가 다시 걸리지 않고, SemIf도 같은 기준선을 본다. 수집 완결성 표시(watermark)가 생기면 기준 창에도 적용한다.

기존 기준선·SemIf 문서와 함께 읽으려면 [입력 비교 실험](../2026-11-15-semif-input-comparison/README.md), [초보자용 사용 설명서](../../guides/semif-first-stage-manual.md)를 참고한다.
