# AP-EYE 로컬 흐름 데모

기본 대상은 [`fixtures/target.json`](fixtures/target.json)에 정의한다. 데모가 띄우는 테스트 서버와 인증값을 공통 실행 경계에 전달하며, 실제 로컬 앱의 연결 방법은 [로컬 API 대상 연결](../target-connection.md)을 참고한다.

OpenAPI와 합성 트래픽에서 API를 목록화하고, **데모에만 명시한 고정 숫자 규칙**으로 이상 징후를 표시한 뒤, **로컬에서만** 실행되는 테스트 API를 읽기 전용으로 검사합니다. API ID를 통해 인벤토리, 경고, 검사 결과, 보고서를 연결합니다. 플랫폼 기본 규칙에는 미보정 403 다객체 규칙 하나만 있으며 정상 기준선·백분위 보정은 하지 않습니다.

플랫폼 코드(인벤토리, 분석기 연결부, 실행 경계, 판정, 5단계 실행, 대시보드)는 [`src/ap_eye/`](../ap_eye/)에 있고, 이 폴더는 그 플랫폼을 합성 입력·로컬 테스트 API·모의 분석기로 실행하는 데모 설정입니다. 구조와 파일명 규칙은 [`src/README.md`](../README.md)를 참고하세요.

`src/platform_demo`에서 대시보드를 실행합니다. Python 3.10 이상과 npm 명령이 필요하며 npm 패키지 설치는 필요하지 않습니다. 출력된 로컬 주소를 브라우저에서 엽니다.

```powershell
cd src/platform_demo
npm run dev
```

서버는 기본적으로 `http://127.0.0.1:52173`에서 실행됩니다. 이 포트가 다른 프로그램에 사용 중이면 `AP_EYE_PORT` 환경 변수로 변경할 수 있습니다. 개요 화면의 **검사 다시 실행** 버튼을 누르면 백엔드가 완료한 단계마다 01→05 표시가 바뀌고, 마지막에 세 판정의 근거가 갱신됩니다. 명령줄 실행만 필요하면 저장소 루트에서 `python src/platform_demo/run_demo.py`를 사용합니다. JSON과 Markdown 결과는 `src/platform_demo/output/`에 생성됩니다.

상단 메뉴는 `/overview`, `/inventory`, `/behavior`, `/scan`, `/evidence`의 별도 주소로 이동합니다. 로고는 사용자가 제공한 `AP-EYE_Logo.png`를 사용합니다. 글자는 로컬에 포함한 페이퍼로지 5~9 굵기만 사용합니다. 폰트 원본과 이용 조건은 [제작자 안내](https://freesentation.blog/paperlogyfont)와 [`ap_eye/dashboard/web/fonts/OFL-license.txt`](../ap_eye/dashboard/web/fonts/OFL-license.txt)를 참고하세요.
좁은 화면에서는 메뉴 버튼으로 탐색을 열고, 단계·상태·판정 카드가 화면 폭에 맞춰 재배치됩니다.

화면은 제공된 Linear 스타일 참고의 어두운 바탕, 얇은 경계선, 로고를 따른 파란색 실행 버튼을 적용했습니다. 이상 징후와 BOLA는 서로 다른 근거이므로 화면에서도 별도 영역에 표시합니다. 기능 회귀 확인은 `npm test`로 실행합니다. 이 명령은 허용 범위 밖 대상·계정의 요청이 HTTP 전송 전에 거부되고 `SCAN_GUARD_DENY` 로그가 남는지도 확인합니다.

## 10월 16일 전사에서 가져온 데모 요구

- 01:07:25~01:07:37: “데모는 따로 준비 안 해놨고 너 코드 같은 것만 좀 돌리는 거”에 이어 “한번 데모를 만들어 봐. 아키텍처를 잘 만들어서”라고 요청했습니다.
- 43:31 부근: 수집·분석 결과를 “대시보드에다 뿌려주고” 그래프, 리포팅, 정책 위반 알림으로 보여주는 구상을 말했습니다.
- 01:16:47~01:17:31: 모니터링과 취약점 검사 결과를 보여주고, 바로 실행해 시연할 수 있는 형태를 제안했습니다. 전사의 `MPM 런 데브`는 발음상 `npm run dev`로 해석했습니다.

이 발언을 화면의 API 목록, 트래픽 막대 그래프, 이상 징후 알림, 검사 실행 버튼, 판정 필터와 계정별 HTTP 근거에 대응시켰습니다. 정책 편집과 외부 ML·AI 연동은 현재 화면에 구현된 기능으로 표시하지 않습니다.

## 보여주는 흐름

1. `fixtures/openapi.json`의 API 명세와 `fixtures/behavior_replay.json`의 합성 이벤트를 `GET /api/records/{recordId}`로 연결합니다.
2. 현재 5분 구간에 요청 10건 이상·서로 다른 객체 10개 이상이면 합성 데모 전용 규칙(`fixtures/demo_rules.json`)이 경고합니다. 정상 8구간은 조직 ML 모의 분석기의 벡터 시연에만 쓰며 규칙의 기준선이 아닙니다. 경고는 트래픽 신호이며 인가 위반 판정이 아닙니다.
3. 허용된 `GET /api/records/{2,3,4}`만 가상 계정 두 개로 각 1회 조회합니다. 요청 직전에 로컬 주소, 객체 번호, 계정을 확인하고 총 6회로 제한합니다.
4. 합성 접근 정책(`fixtures/access_policy.json`)과 두 계정의 응답 객체 ID·소유자를 대조합니다. 객체 2는 비공개인데 alice도 같은 객체를 받아 `BOLA`, 객체 3은 alice의 접근을 차단해 `정상`, 객체 4는 공개·공유 정책이 없어 `보류`입니다. 정책이나 응답 객체가 확인되지 않으면 `보류`로 남깁니다. 결과마다 정책, 두 응답, 판정 이유를 남깁니다. 토큰 값과 전체 응답 본문은 보고서에 넣지 않습니다.

## 분석기 입출력 계약

트래픽 분석기는 공통 결과 계약을 사용합니다. 기본 규칙 분석기는 정규화 이벤트를 받고, 데모의 조직 ML 모델은 별도 어댑터가 이벤트를 벡터로 바꿔 전달합니다. 구현은 `src/ap_eye/analyzers/`(`contract.py` 계약, `baseline.py` 기본 분석기), 확인은 `src/ap_eye/tests/test_default_analyzer.py`와 `test_mock_analyzer.py`입니다. 결과는 행동 차이 신호일 뿐이며 BOLA 판정에 쓰지 않습니다.

**입력**

| 필드 | 형식 | 의미 |
|---|---|---|
| `input_kind` | `http-events-v1` | 정규화 이벤트 입력 형식 |
| `api_id`, `actor` | 문자열 | API 템플릿 경로와 가명 사용자 |
| `events` | 객체 목록 | 시간·API·사용자·객체 ID·HTTP 상태가 있는 요청 이벤트 |
| `observed_start` | 시간 | 평가할 현재 구간 시작 시각 |

기본 분석기는 ID·시간 등이 누락된 입력을 정상으로 처리하지 않습니다. 데모의 ML 어댑터는 이 이벤트를 요청 수·서로 다른 객체 수 벡터로 바꿔 모델에 전달합니다.

**결과**

| 필드 | 형식 | 의미 |
|---|---|---|
| `analyzer`, `version` | 문자열 | 분석기 이름과 버전 |
| `api_id` | 문자열 | 입력과 같은 값 |
| `status` | `ok` · `unavailable` · `error` | 아래 상태 정의 |
| `score` | 숫자 또는 `null` | 이상 점수. 클수록 평소와 다릅니다 |
| `threshold` | 숫자 또는 `null` | 이 값보다 점수가 크면 이상입니다 |
| `anomalous` | 참·거짓 또는 `null` | `score > threshold` |
| `error` | 문자열 또는 `null` | `ok`가 아닐 때의 이유 |
| `detail` | 객체 | 분석기별 근거. 비어 있어도 됩니다 |

**상태**

| 상태 | 의미 | `score`·`threshold`·`anomalous` | `error` |
|---|---|---|---|
| `ok` | 분석기가 실행되어 점수를 냈습니다 | 모두 채움 | `null` |
| `unavailable` | 분석기가 연결되지 않았거나 꺼져 있습니다(`AnalyzerUnavailable`) | `null` | 이유 |
| `error` | 분석기가 실행 중 실패했거나 계약에 맞지 않는 결과를 냈습니다 | `null` | 이유 |

`run_analyzer`는 예외를 밖으로 던지지 않습니다. 분석기 예외, 필드 누락, 숫자가 아닌 점수, 이름·버전 불일치는 모두 `error` 결과로 바뀌므로 분석기 하나가 실패해도 나머지 흐름은 멈추지 않습니다.

**규칙 분석기 `baseline-rules` 1.0.0**: 플랫폼 기본값(`src/ap_eye/analyzers/rules.json`)은 미보정 `denied_multi_object_403` 규칙 하나만 알립니다. 이 합성 데모만 `fixtures/demo_rules.json`의 고정 숫자 `many_objects`를 명시해 5분 요청 10건·서로 다른 객체 10개 이상에서 알립니다. 점수 1/기준 0은 알림 발동을 뜻하며 거리 점수가 아닙니다. `python run_behavior_rules.py`는 합성 대조 구간도 같은 데모 규칙으로 재생합니다. 별도 입력 파일은 플랫폼 기본 규칙을 사용합니다. `normal_starts`는 공통 이벤트 입력 계약이 아니라 데모의 조직 ML 어댑터에만 부착됩니다. [규칙 설정 매뉴얼](../ap_eye/analyzers/README.md)에 입력·한계가 있습니다. 실시간 수집이나 운영 탐지 성능 검증이 아닙니다.

## 모의 분석기 (조직 ML 모델 연결 예시)

조직이 자기 API 트래픽으로 학습한 모델을 분석기 연결부에 붙이는 방법을 보여주는 예시입니다. 계약(`src/ap_eye/analyzers/contract.py`)은 고치지 않고, 모델을 함수 하나로 감싸 `run_demo.py`의 `ANALYZERS` 목록에 추가했습니다.

| 파일 | 역할 |
|---|---|
| `train_mock_analyzer.py` | 별도 합성 벡터 구간(`fixtures/traffic.json`)으로 scikit-learn `IsolationForest`를 학습해 `models/mock-iforest.joblib`로 저장 (조직이 오프라인에서 하는 학습에 해당) |
| `mock_analyzer.py` | 이벤트 입력을 두 숫자 특징으로 변환한 뒤 저장된 모델로 채점하는 데모 어댑터 `mock-iforest` 0.1.0 |
| `requirements.txt` | 모의 분석기용 `scikit-learn` |

- 점수 방향: scikit-learn의 `score_samples`는 클수록 정상이라 부호를 뒤집어 "클수록 이상"으로 맞추고, 모델의 판정 경계(`offset_`)를 기준으로 씁니다.
- 학습 데이터가 합성 정상 구간 8개이므로 **모의 분석기, 정확도 평가 아님**입니다. 화면과 보고서에 그렇게 표시합니다.
- 연결 상태 확인: 환경변수 `AP_EYE_MOCK_ANALYZER`를 `off`로 두면 "연결 안 됨", `error`로 두면 "실패"가 표시되고 기본 분석기와 나머지 단계는 그대로 동작합니다. scikit-learn이나 모델 파일이 없을 때도 "연결 안 됨"으로 표시됩니다.

```bash
pip install -r requirements.txt
npm run dev                                   # 학습 후 대시보드 실행 (기본: 연결됨)
AP_EYE_MOCK_ANALYZER=off npm run dev          # 연결 안 됨 시연 (PowerShell: $env:AP_EYE_MOCK_ANALYZER="off"; npm run dev)
```

조직 모델을 붙일 때는 `mock_analyzer.py`의 `_predict`처럼 계약 입력을 받아 `make_result(...)`를 돌려주는 함수를 만들고 `ANALYZERS`에 추가하면 됩니다.

## 기술 선택 이유

| 선택 | 이유와 확인할 수 있는 것 |
|---|---|
| Python 표준 라이브러리의 JSON 처리 | 합성 명세와 관측 입력을 같은 API ID로 연결하는 핵심 흐름을 추가 서비스 없이 재현할 수 있습니다. |
| JSON 규칙 분석 | 데모 전용 고정 숫자 조건과 현재 관측값을 비교합니다. 플랫폼 기본 설정은 관측 전용이며 경고는 BOLA 판정과 분리됩니다. |
| 로컬 HTTP 서버와 `http.client` | 두 테스트 계정의 실제 HTTP 응답을 비교하고, 요청마다 실행 경계를 통과합니다. 프록시·리다이렉트·쿠키 저장소를 통한 범위 변경을 허용하지 않습니다. Python 문서는 [`http.server`를 운영 서버로 권장하지 않습니다](https://docs.python.org/3/library/http.server.html). 여기서는 루프백 전용 일회성 테스트 대상에만 사용합니다. |
| 결정적 3단계 판정 규칙 | 로컬 테스트 API와 별도로 작성한 합성 접근 정책을 응답의 객체 ID·소유자와 대조합니다. 정책이나 객체 동일성이 불명확하면 보류합니다. 이 규칙은 데모용이며 실제 앱의 공개·공유 권한을 자동 판별하거나 BOLA 탐지 성능을 검증하지 않습니다. |
| npm 실행 명령 + Python 로컬 서버 + HTML/CSS/JavaScript | 전사에서 요청한 즉시 시연 흐름을 `npm run dev` 한 명령으로 열 수 있게 했습니다. 검사 로직은 기존 Python 함수를 그대로 호출하므로 화면의 판정과 명령줄 판정이 달라지지 않습니다. 외부 프런트엔드 패키지와 네트워크 폰트가 필요 없습니다. |

이 데모는 **플랫폼 구성 요소의 연결을 확인하는 첫 단계**입니다. 호출 순서·빈도·객체 조회의 운영 환경용 모델, LLM을 이용한 검사 계획·설명, 다른 스캐너 어댑터, 실제 API 명세·로그 수집, 성능 측정은 구현하지 않았습니다. 능동 검사의 판정은 재현 가능한 응답과 소유 관계를 확인하는 결정적 로직입니다.
