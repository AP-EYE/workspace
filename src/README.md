# src

팀 자체 코드를 둔다. BOLA 판정 로직 실험, 평가 하네스 등.

- akto 기여용 코드는 여기가 아니라 fork 레포(예정, `AP-EYE/akto`)에서 작업한다. fork는 기여 지점이 정해지면 만든다.
- 킥오프 데모 코드는 [`../notes/양유상/데모코드/`](../notes/양유상/데모코드/)에 있다.

## 폴더 구조 (#55)

플랫폼 코드와 데모를 나눈다. 데모는 플랫폼 코드를 합성 입력으로 실행하는 예시 설정이다.

```
src/ap_eye/                   플랫폼 코드 (개발)
  inventory/                  명세·트래픽 → API 인벤토리
    __init__.py               명세와 트래픽 대조 (endpoint_inventory)
    store.py                  인벤토리 저장소 (PostgreSQL)
    openapi.py                명세 가져오기: OpenAPI 3.x, Swagger 2.0 (read_spec, import_spec)
    traffic.py                경로 정규화와 명세·트래픽 대조 (normalize_path, compare, record_traffic)
  gateway/                    게이트웨이 설정: nginx.conf, 로그 한 줄을 만드는 log.js (njs)
  collector/                  수집 어댑터: 수집원 로그 → 공통 이벤트
    gateway.py                게이트웨이 JSON 로그 (read_gateway_log)
  analyzers/                  분석기 연결부
    contract.py               입출력 계약, 실행 틀
    baseline.py               기본 이벤트 규칙 분석기 (baseline-rules)
    behavior_rules.py          사용자·API·시간 구간 집계 및 규칙 평가 (#76)
    rule_config.py, rules.json 선언형 규칙 설정 검증·기본값
    README.md                  기본 분석기 JSON 규칙 설정 매뉴얼
  guard/                      실행 경계: 스캐너 밖에서 독립 동작
    boundary.py               요청 직전 허용 범위·계정·한도 확인 (ScanBoundary)
  verdict/                    판정: AP-EYE가 직접 판정
    read_bola.py              읽기 BOLA 정상·보류·BOLA (judge_read)
  model/                      공통 모델 연결부 (#95): 이상 징후 → LLM 상세 설명
    contract.py               전송 요약(데이터 범위 강제)·결과 형식·설명/판정 분리
    connector.py              백엔드 선택·호출, 실패 시 "분석 불가" (analyze_anomaly)
    backends/ollama.py        로컬 Ollama 백엔드 (stdlib urllib)
    config.json               백엔드·모델·엔드포인트·전송 범위 설정
    README.md                 모델 연결부 매뉴얼
  scanner/                    스캐너 어댑터 자리 (Akto, ARTEX). 아직 비어 있음
  targets.py                  비밀값 없는 로컬 대상 설정 검증
  scan.py                     설정 기반 읽기 검사와 CLI
  pipeline.py                 5단계 실행 (입력 → 인벤토리 → 이상 징후 → 능동 검사 → 근거·보고서)
  dashboard/                  대시보드 서버(server.py)와 화면(web/)
  tests/                      플랫폼 단위 테스트 (data/에 테스트용 입력)
src/platform_demo/            데모 = 플랫폼을 쓰는 예시 설정
  fixtures/                   합성 OpenAPI·트래픽·정책
  local_target.py             데모용 취약 테스트 서버
  mock_analyzer.py, train_mock_analyzer.py   모의 분석기 (scikit-learn)
  run_demo.py                 플랫폼 pipeline을 데모 설정으로 실행
  run_behavior_rules.py       행동 규칙 합성 이벤트 오프라인 재생 (#76)
  serve_dashboard.py          플랫폼 대시보드를 데모 실행으로 띄움
  test_*.py, test_dashboard.mjs              데모 단위 테스트
```

기본 분석기 JSON 규칙을 편집하려면 [설정 매뉴얼](ap_eye/analyzers/README.md)을 참고한다.

- `guard/`, `verdict/`는 `scanner/` 밖에 둔다. 아키텍처상 실행 경계는 스캐너 도구 밖의 독립 경계이고, 판정은 AP-EYE가 한다. `scanner/`에는 요청을 보내고 응답을 모으는 어댑터만 둔다.
- 패키지 이름은 `platform`이 아니라 `ap_eye`다. 최상위 `platform` 패키지는 Python 표준 모듈 `platform`을 가려서 scikit-learn 등 다른 라이브러리가 깨진다.
- 의존 방향은 데모 → 플랫폼만 허용한다. `ap_eye`는 `platform_demo`를 import하지 않는다.
- 검사 대상·계정·응답 해석·접근 정책은 설정으로 받는다. [로컬 API 대상 연결](target-connection.md)에 설정 계약, 실행 방법, Memos 실제 검증을 정리했다. 내장 데모도 같은 실행 경계와 판정을 사용한다.

## 인벤토리 레코드 (#67)

`ap_eye/inventory/store.py`의 PostgreSQL `apis` 테이블. API 하나가 한 행이다. 접속 문자열은 `AP_EYE_DATABASE_URL`로 준다.

| 열 | 내용 |
|---|---|
| `api_id` | `METHOD 경로` (예: `GET /records/{id}`). 호스트를 알면 `GET api.example.test/records/{id}` |
| `host`, `method`, `path` | 경로는 템플릿 형태 |
| `schema` | 명세에서 읽은 매개변수·스키마 (`JSONB`) |
| `sources` | 발견 출처 목록 (`TEXT[]`): `openapi`, `traffic` |
| `first_seen`, `last_seen` | 트래픽 관측 시각 (`TIMESTAMPTZ`). 시간대가 있는 ISO 8601만 받고, 읽을 때 UTC(`...Z`) 문자열로 돌려준다. 명세에만 있으면 비어 있다 |
| `status` | 대조 결과(#71): `spec_only`, `traffic_only`, `both`. 대조할 때마다 `sources`로 다시 매긴다 |
| `owner`, `criticality`, `sensitive_data` | 운영자 입력(#73): 소유자, 중요도(`high`, `medium`, `low`), 민감 데이터 종류 목록. 수집·대조는 건드리지 않는다 |

같은 `api_id`를 다시 넣으면 행을 새로 만들지 않고 출처를 합치고 관측 시각만 넓힌다. 이 처리는 SQL 한 문장(`INSERT ... ON CONFLICT`)이라 수집기 여러 개가 동시에 써도 값이 유실되지 않는다.

## 명세 가져오기 (#68)

결정 이유와 근거는 [명세 가져오기 결정 기록](../discussion/2026-10-28-API-인벤토리-명세-가져오기-결정.md)에 있다.

`ap_eye/inventory/openapi.py`. `parse_spec`이 문서 텍스트(JSON 또는 YAML)를 dict로 바꾸고, `read_spec`이 API 목록과 실패 목록을 돌려준다.

- 지원: OpenAPI 3.0·3.1, Swagger 2.0. 그 밖의 버전은 `ValueError`
- 경로에는 기본 경로를 붙인다: Swagger 2.0은 `basePath`, OpenAPI 3은 첫 번째 `servers` URL의 경로
- `schema`는 `{"parameters": [...], "request_body": ...}`. 경로 수준 매개변수를 물려받고, 같은 (name, in)이면 operation 쪽이 이긴다
- 문서 안 참조(`#/...`)는 펼친다. 재귀 스키마는 참조를 그대로 남긴다
- 외부 파일 참조와 찾지 못한 참조는 실패 목록에 남기고 API는 버리지 않는다
- JSON과 YAML 문서를 다룬다. YAML은 `yaml.safe_load`만 써서, 명세 파일이 파이썬 객체를 만들거나 코드를 실행하지 못하게 한다
- YAML의 날짜는 문자열로, 숫자 키(`200` 등)는 문자열 키로 바꿔 JSON과 같은 자료형으로 맞춘다
- 남이 준 명세가 프로세스를 멈추지 못하게 한도를 둔다: 중첩 깊이 200, 노드 100만 개. 자기 참조 별칭과 너무 깊은 문서는 `ValueError`, 참조를 펼친 크기가 한도를 넘으면 펼치기를 멈추고 실패 목록에 남긴다
- 저장소 테스트는 개발 DB(`ap_eye`)가 아닌 `ap_eye_test` DB를 쓴다. 처음 실행할 때 자동으로 만든다
- 저장소에는 호스트 없이 넣는다. 트래픽도 호스트를 빼고 메서드와 경로로만 대조한다(#71). 여러 호스트를 구분하는 일은 아직 정하지 않았다

## 게이트웨이 (#69)

고른 이유와 측정은 [게이트웨이 본문 로깅 비교](../docs/research/2026-10-30-게이트웨이-본문-로깅-비교.md)에 있다.

`docker compose up -d`로 nginx 게이트웨이(127.0.0.1:58080)와 테스트 API(`platform_demo/local_target.py`)가 같이 뜬다. 테스트 API는 포트를 열지 않아서 요청이 모두 게이트웨이를 거친다. 요청 하나가 `src/.runtime/gateway/access.log`에 JSON 한 줄로 쌓인다.

| 필드 | 내용 |
|---|---|
| `time` | 시각 (ISO 8601, 시간대 포함) |
| `request_id`, `client` | nginx가 붙인 요청 ID, 보낸 쪽 주소 |
| `method`, `host`, `path` | `path`는 쿼리를 뺀 원래 경로 (디코딩하지 않음) |
| `query` | 쿼리 문자열 |
| `status`, `upstream_status` | 게이트웨이 응답 상태, API 응답 상태 |
| `duration_ms` | 게이트웨이 처리 시간 |
| `request.headers`, `response.headers` | 헤더 이름은 소문자 |
| `request.body`, `response.body` | `bytes`, `logged`, `content` |

- `logged`: `full` 가린 내용을 남김, `withheld` 잘렸거나 읽지 못해 가릴 수 없어 내용을 남기지 않음, `none` 본문이 메모리에 없음 (요청 본문 64KiB 초과. chunked 요청이면 `bytes`도 `null`), `skipped` JSON·폼이 아님, `empty` 본문 없음
- 내용(`content`)은 끝까지 읽은 JSON과 폼만 남긴다. XML·텍스트·HTML과 잘린 본문은 가리지 못한 값이 남을 수 있어 남기지 않는다(#81 리뷰)
- `content`는 JSON 본문이면 객체, 아니면 문자열
- 헤더 이름, JSON 키, 쿼리·폼 키(디코딩한 뒤)가 `password`, `passwd`, `pwd`, `secret`로 끝나면 값을 `***`로, `token`, `apikey`, `session`, `sessionid`, `cookie`, `authorization`으로 끝나면 `hmac:` 지문으로 바꾼다. 같은 토큰은 같은 지문이라 원문 없이 요청자를 묶을 수 있다. 지문 키는 `AP_EYE_LOG_KEY`
- 설정을 바꾸면 `docker compose exec gateway nginx -s reload`
- 확인 테스트(`ap_eye/tests/test_gateway_log.py`)는 게이트웨이가 떠 있을 때만 돈다

## 수집 어댑터 (#70)

`ap_eye/collector/`. 수집원마다 다른 로그를 공통 이벤트로 바꾼다. 어댑터 1호는 게이트웨이(`gateway.py`)이고, 프록시 로그·트래픽 미러 어댑터도 같은 이벤트와 집계를 돌려준다.

```python
from ap_eye.collector.gateway import read_gateway_log

with open(".runtime/gateway/access.log", encoding="utf-8") as handle:
    events, stats = read_gateway_log(handle)
```

공통 이벤트는 요청 하나다.

| 키 | 내용 |
|---|---|
| `source` | 어댑터 이름 (`gateway`) |
| `request_id` | 수집원의 요청 ID. 근거를 원래 로그와 이을 때 쓴다 |
| `time` | UTC ISO 8601 (`...Z`). 시간대가 없는 값은 실패로 센다 |
| `host`, `method`, `path`, `query` | `path`는 쿼리를 뺀 원래 경로. 템플릿(`/records/{id}`)으로 묶는 일은 #71 |
| `status` | 응답 상태 (정수) |
| `actor` | 요청자. 인증 헤더 지문, 없으면 쿠키 지문(`hmac:...`). 둘 다 없으면 `null`(비로그인). `***`는 인증은 있었지만 지문 키가 없어 누구인지 모르는 경우 |
| `duration_ms` | 처리 시간 |
| `request`, `response` | `content_type`, `bytes`, `logged`, `content`. `logged`는 게이트웨이 표와 같다 |

집계는 `received`(받은 줄 수, 빈 줄 제외), `parsed`(이벤트가 된 수), `failed`(실패 수), `failures`(실패한 줄 번호와 이유, 최대 100개)다.

- 이벤트 수만 보면 "트래픽 없음"과 "못 읽음"이 구분되지 않는다. `received`가 0이면 데이터가 없는 것이고, `failed`가 있으면 그만큼 읽지 못한 것이다
- 실패한 줄은 버리지 않고 센다. 이유는 `invalid status` 같은 고정 문구라 줄 내용(민감 값이 섞였을 수 있음)이 집계에 남지 않는다
- `status`는 100~599 정수, `path`는 `/`로 시작하는 문자열, `method`는 영문 대문자, `request`·`response`는 객체여야 한다. 틀리면 실패로 센다(#83 리뷰)
- 테스트 샘플 `ap_eye/tests/data/gateway_access.jsonl`은 실제 게이트웨이를 거친 요청 10건이다

## 명세·트래픽 대조 (#71)

`ap_eye/inventory/traffic.py`. 수집 이벤트의 경로를 템플릿으로 묶고 명세와 대조한다.

```python
from ap_eye.inventory.traffic import record_traffic

result = record_traffic(conn, events)   # 명세는 import_spec(#68)으로 먼저 넣는다
```

- 경로 정규화: 명세 템플릿에 맞으면 그 템플릿을 쓴다(`/api/records/2` → `/api/records/{recordId}`). 같은 메서드의 템플릿이 먼저이고, 고정 조각이 많은 템플릿이 먼저라 `/users/me`가 `/users/{id}`보다 먼저 맞는다
- 명세에 없는 경로는 숫자, UUID, 16자 이상 16진수 조각을 `{id}`로 바꾼다(`/users/123` → `/users/{id}`). 날짜와 슬러그는 그대로 남는다
- 대조 결과는 `spec_only`(명세에만 있음, 안 쓰이는 API 후보), `traffic_only`(트래픽에만 있음, 명세에 없는 API 후보), `both`다. 경로가 명세 템플릿에 맞아도 메서드가 명세에 없으면 `traffic_only`다
- 항목마다 요청 수(`requests`), 상태별 수(`statuses`), `first_seen`, `last_seen`을 붙인다. 404만 나온 경로도 버리지 않고 상태별 수로 보여준다
- `record_traffic`은 트래픽에서 본 API의 관측 구간을 저장소에서 넓히고, 모든 행의 `status`를 다시 매긴다. 돌려주는 값은 이번 이벤트만의 대조가 아니라 저장소의 누적 상태(status별 `api_id` 목록)다. 이번 이벤트만 대조하려면 `compare(operations, events)`를 쓴다
- 트래픽이 명세보다 먼저 들어와 `/items/{id}`로 저장된 행은, 명세를 가져올 때(`import_spec`) 같은 메서드의 명세 템플릿 행으로 합친다
- 데모 데이터(데모 명세와 게이트웨이 샘플)에서는 `GET /api/records/{recordId}`가 `both`, `POST /api/login`이 `traffic_only`, `spec_only`는 없다(데모 명세의 API 하나가 호출됐다)
- `spec_only`는 "지금까지 한 번도 관측되지 않음"이다. 오래 안 쓰인 API는 아래 사라짐(#72)으로 따로 남긴다

## 변경 이력 (#72)

`api_changes` 표에 API별 변경을 시각과 함께 쌓는다. 조회는 `list_changes(conn, api_id=None)`.

| `change` | 언제 | `source` | `detail` |
|---|---|---|---|
| `added` | 명세를 가져왔는데 처음 보는 API | `openapi` | |
| `changed` | 같은 API의 스키마가 바뀜 | `openapi` | `before`, `after` 스키마 |
| `removed` | 이전 명세에 있던 API가 새 명세에 없음 | `openapi` | |
| `observed` | 트래픽에서 처음 본 API | `traffic` | `first_seen` |
| `gone` | 마지막 관측 뒤 설정한 기간이 지남 | `traffic` | `last_seen` |

- `import_spec`이 이전에 가져온 명세와 비교해 `added`, `changed`, `removed`를 남긴다. 같은 명세를 다시 넣으면 아무것도 남지 않는다
- `removed`된 API는 `openapi` 출처를 뺀다. 트래픽에서도 본 API는 `traffic_only`로 남고, 명세에만 있던 API는 행을 지운다(이력은 남음)
- `mark_gone(conn)`이 사라짐을 남긴다. 기준은 `AP_EYE_GONE_AFTER_DAYS`(기본 30일)이고 인자 `after_days`로도 줄 수 있다. 한 번 남긴 뒤 다시 관측됐다가 또 끊기면 새로 남긴다
- 다시 관측된 것(사라짐 뒤 재등장)은 따로 남기지 않는다. `last_seen`이 갱신되는 것으로 알 수 있다

## 인벤토리 화면 (#73)

`npm run dev`의 "API 인벤토리" 화면이 저장소를 읽는다. 화면 예시: [`docs/research/assets/2026-10-30-inventory-ui.png`](../docs/research/assets/2026-10-30-inventory-ui.png)

- 시작할 때 `serve_dashboard.py`가 데모 명세와 게이트웨이 로그(`.runtime/gateway/access.log`, 있으면)를 저장소에 넣는다. 저장소는 `AP_EYE_DATABASE_URL`, 없으면 compose의 개발 DB다
- 목록을 대조 결과(`트래픽에만 있음`, `명세에만 있음`, `명세 + 트래픽`)와 출처로 거른다. 아래에 최근 이력 50건을 보여준다
- API마다 소유자, 중요도, 민감 데이터 종류(쉼표로 구분)를 입력해 저장한다. 빈 값으로 저장하면 지운다
- 저장소에 연결하지 못하면 빈 목록 대신 그 사실을 알리고 데모 실행의 API 목록을 보여준다. 연결은 5초 안에 포기한다
- 서버 API: `GET /api/inventory`(목록과 이력), `POST /api/inventory/annotate`(운영자 입력). 쓰기는 `Content-Type: application/json`만 받는다. 다른 사이트가 사용자의 브라우저로 JSON을 보내려면 CORS 사전 요청이 필요한데, 이 서버는 답하지 않으므로 막힌다
- 데모 명세에 호출되지 않는 `GET /api/records`를 넣어 `명세에만 있음`을 볼 수 있게 했다
- 운영자 입력의 변경 이력(누가 언제 바꿨는지)은 아직 남기지 않는다

## 모델 연결부 (#95)

이상 징후가 뜬 구간을 모델에게 **말로 설명**하게 한다. 설명은 보조 자료일 뿐이고 **BOLA 판정이 아니다**. 판정은 `verdict/read_bola.py`가 요청 근거로 따로 한다. 매뉴얼은 [`ap_eye/model/README.md`](ap_eye/model/README.md), 로컬 환경 셋팅·명령어·모델 비교는 [`../docs/model-local-setup.md`](../docs/model-local-setup.md).

- **쓰는 법:** `analyze_anomaly(anomaly)` 하나. `anomaly`는 `behavior_rules.evaluate`의 결과(또는 파이프라인 `anomaly` dict)다. 네트워크 예외를 던지지 않고 항상 결과 dict를 돌려준다.

```python
from ap_eye.model import analyze_anomaly, separate_fields
explanation = analyze_anomaly(anomaly)          # 기본 백엔드 = 로컬 Ollama
record = separate_fields(anomaly, explanation, verdict)  # 설명과 판정을 다른 필드로 저장
```

- **입력(모델로 보내는 범위):** `config.json`의 `data_scope: "summary"`가 기본이자 유일값. 보내는 건 **허용 목록으로 다시 만든 요약뿐**이다. 코드가 요약을 새로 구성하므로, 호출자가 더 많은 필드를 넘겨도 그 값은 모델에 닿지 않는다.

| 보내는 것 | 안 보내는 것 |
|---|---|
| `api_id`(메서드+경로 템플릿), 구간 길이, 발동한 규칙 이름, 규칙별 **관측값·기준값(유한 숫자만)** | 요청·응답 본문, 인증값·토큰·헤더, 원시 객체 ID, `actor` 등 그 밖의 모든 필드 |

- **출력(결과 형식):**

| 키 | 내용 |
|---|---|
| `status` | `ok` / `unavailable`(모델 미연결·연결 실패·시간 초과·설정 오류) / `error`(입력 오류·빈 응답·잘린 응답) / `skipped`(1차 자료 부족·이상 아님이라 설명 생략) |
| `explanation` | LLM 의심 설명 문자열. `status`가 `ok`일 때만 값이 있고 그 외에는 `null` |
| `model` | 사용한 모델 이름 (예: `ollama:exaone3.5:2.4b`) |
| `sent` | 실제로 보낸 요약(감사용). 위 "보내는 것"만 들어 있다 |
| `error` | `status`가 `ok`가 아닐 때 사유 |
| `meaning` | 항상 `"LLM 보조 설명이며 BOLA 판정이 아님"` |

- **설명 ≠ 판정:** 결과에는 `verdict` 키가 없다. 한 레코드에 같이 둘 때는 `separate_fields`로 `anomaly` / `ai_explanation` / `verdict`를 **다른 키**에 담는다.
- **로컬 전용·전송 제한:** `endpoint`는 루프백(`localhost`/`127.0.0.1`)만 허용해 데이터가 원격으로 못 나간다. `api_id`는 메서드+경로만 보내고 쿼리스트링(`?token=...`)은 떼며, 규칙·지표 이름은 안전한 식별자만 보낸다.
- **모델을 못 써도 동작:** 백엔드 구성 실패·연결 실패·시간 초과·**설정 오류**는 예외가 아니라 `unavailable` 결과로, **잘린(중간에 끊긴) 응답**은 `error`로 내려온다(`explanation=null`). 1차 분석과 능동 검사는 그대로 진행된다. **1차가 자료 부족이거나 이상이 아니면 모델을 부르지 않고 `skipped`** 로 남긴다. 회귀 테스트 `ap_eye/tests/test_model_connector.py`가 네트워크 없이 이 경로들을 고정한다.
- **백엔드 교체:** 지금은 로컬 Ollama 1종. 무료 외부 API 등 다른 백엔드는 `backends/`에 추가하고 `config.json`의 `backend`만 바꾸면 되며, 호출자(`analyze_anomaly`)는 바뀌지 않는다. 외부 전송 백엔드는 데이터 외부 반출 제약을 먼저 확인한다.

## 파일명 규칙

- Python 모듈은 `snake_case.py`, 폴더는 역할 이름(명사)
- 테스트는 `test_<대상>.py`. 플랫폼 테스트는 `ap_eye/tests/`, 데모 테스트는 `platform_demo/`에 둔다
- 데모 스크립트는 맨 위에서 `import _path`로 `src/`를 import 경로에 넣은 뒤 `ap_eye`를 import한다

## 실행과 테스트

```bash
cd src
docker compose up -d --wait   # PostgreSQL (127.0.0.1:55432), 게이트웨이 (127.0.0.1:58080). 없으면 저장소·게이트웨이 테스트는 건너뜀으로 표시된다
pip install -r platform_demo/requirements.txt
cd platform_demo
npm run dev     # 대시보드 (http://127.0.0.1:52173)
npm test        # 플랫폼 테스트 + 데모 테스트 + 화면 테스트
```

플랫폼 테스트만 돌릴 때는 `src/`에서 `python -m unittest discover -v -s ap_eye/tests -t .`를 실행한다.
