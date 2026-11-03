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

## 운영 화면 (#80, 1단계: 틀과 로그인)

`ap_eye/ops/`. 합성 데모 대시보드(`ap_eye/dashboard/`)와 별개로, 로그인한 사용자에게 실제 저장소를 보여주는 운영 화면이다. 스택은 FastAPI + uvicorn에 정적 HTML·바닐라 JS를 얹었고, DB는 인벤토리와 같은 PostgreSQL(`psycopg`)이다. Node나 빌드 단계는 없다. 화면 예시: [`docs/research/assets/2026-10-30-ops-dashboard.png`](../docs/research/assets/2026-10-30-ops-dashboard.png)

```bash
cd src
export AP_EYE_DATABASE_URL=postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye
python -m ap_eye.ops create-user admin admin   # 비밀번호는 실행할 때 입력 (10자 이상)
python -m ap_eye.ops                           # http://127.0.0.1:52180
```

- 역할: `admin`(규칙 변경, 검사 승인·실행, 계정 관리), `analyst`(조회, 조치 상태 변경, 운영자 입력), `viewer`(읽기만). 서버가 경로마다 필요한 역할을 요청마다 확인한다(`ops/server.py`의 `require(역할)` 의존성). 화면에서 메뉴를 숨기는 것만으로 막지 않는다
- 비밀번호는 표준 라이브러리 scrypt로 해시한다. 기본 계정·기본 비밀번호는 없다
- 세션은 서버에 저장하고(토큰은 해시만) 12시간 뒤 만료된다. 쿠키는 `HttpOnly`, `SameSite=Strict`. 쓰기 요청은 JSON만 받는다
- 같은 계정으로 15분 안에 5번 틀리면 15분 동안 로그인을 막는다(서버 메모리 기준, 다시 시작하면 풀린다)
- 화면의 시각은 한국 시간(KST)으로 보여준다. 저장소와 API는 UTC(`...Z`)로 주고받는다
- 로그인 성공·실패·잠김, 로그아웃, 권한 거부는 `audit_log`에 남는다. 관리자는 "감사 이력" 메뉴에서 본다
- API 인벤토리에서 실제 DB의 목록·대조 결과·출처 필터와 최근 변경 이력을 조회한다. admin·analyst는 소유자·중요도·민감 데이터 정보를 저장하고, viewer는 조회만 한다. 저장은 서버에서 권한을 확인하고 감사 이력에 남긴다
- 운영 인벤토리는 테이블에서 API·명세 설명·출처 대조·관측 시각·담당자·중요도를 보고 행별 상세·수정 버튼을 사용한다. Swagger/OpenAPI 작업의 `summary`·`description`은 명세를 다시 반영하면 표시된다. Shadow 후보·Zombie 후보·관측 기록 없음을 구분하며, 후보 조회는 검사를 실행하거나 DB 상태를 바꾸지 않는다. 자세한 근거는 [10/30 피드백 발췌](../review/2026-10-30-교수-인벤토리-피드백.md)와 [테이블 검증 기록](../docs/research/2026-10-31-inventory-table-validation.md)에 있다
- 인벤토리 화면에서 OpenAPI/Swagger JSON·YAML과 실제 API의 게이트웨이 JSONL을 반영한다. 기존 명세는 전체 교체하며, 해석 실패가 있는 명세는 저장하지 않는다. 로그 반영 시 출처 이름과 실제 로그 확인이 필요하다. 실제 여부는 운영자 확인을 신뢰하며 자동으로 증명하지 않는다. `AP_EYE_GATEWAY_LOG`로 실제 로그 경로를 명시한 경우 최근 5000줄·2MB를 버튼으로 읽을 수도 있다. 기본 경로는 없고, 내장 test-api의 `.runtime/gateway/access.log`는 운영 입력으로 받지 않는다
- 입력 연결 상태에서 최근 성공 반영의 API 수, 받은 로그 줄 수·해석 성공·실패·분석용 입력 수와 마지막 요청·반영 시각을 구분해 본다. 입력 전·과거 집계 누락은 0 대신 미집계로 표시하고, 거부된 입력은 이전 성공 배치를 바꾸지 않는다. 반영에 성공하면 상태가 즉시 갱신되며, 건수는 누적 수집량이나 수집기 정상 동작을 보증하지 않는다
- 트래픽 분석은 마지막으로 반영한 최대 5000건의 입력 배치를 사용한다. API 경로를 명세와 대조하고, 경로의 객체 자리 하나를 ID로 추출한다(불명확하면 null). 요청자는 가명 해시로 보관하고 비로그인 요청은 사용자별 분석에서 제외한다. 요청·응답 본문·헤더·쿼리는 분석 입력으로 저장하지 않는다. 명세 경로가 바뀌면 로그를 다시 반영해야 한다
- 트래픽 규칙(`/analyzers`)에서 관리자는 규칙을 편집하고 시간대·로그 선택 없이 바로 적용한다. 서버에서 설정 구조와 현재 적용본 버전을 검사하고 새 버전·감사 이력으로 저장한다. analyst·viewer는 규칙을 조회만 한다. 기존 `/api/analyzers/replay` 수동 검증 API는 별개로 유지하며, 이때 평소 기준 구간이 부족하면 정상으로 표시하지 않는다. 규칙 적용만으로 과거 트래픽을 재분석하거나 실시간 감시를 시작하지 않는다
- 규칙 편집(#108): 관리자는 규칙별 목록에서 설명·사용 여부·알림 여부·조건(지표, `<`/`≤`/`=`/`≥`/`>`, 평소 기준 백분위 또는 고정 숫자)을 확인하고 행별로 수정·삭제한다. 새 규칙은 처음부터 만들거나 기존 규칙을 복사하며, 설명과 조건을 반영하기 전 취소하면 초안도 바뀌지 않는다. 각 조건·묶음 블록 위에서 바로 앞 블록과 연결할 `그리고 (AND)` 또는 `또는 (OR)`를 선택한다. 한 블록의 연결을 바꿔도 다른 블록은 바뀌지 않는다. 같은 묶음 안에서는 왼쪽부터 계산하고 중첩 묶음은 괄호처럼 먼저 계산하므로 `(A OR B) AND C`와 `(A AND B) OR C`를 모두 생성·재편집·복사할 수 있다. 조건 사이와 목록에 결합 관계를 표시한다. 하위 묶음에는 조건 2개 이상, 규칙 전체에는 최대 16개 조건·직접 추가하는 묶음 8단계 제한이 있으며 서버가 허용하는 표현식 깊이도 확인한다. 비교 대상이 지표·고정값/기존 기준이 아닌 고급 조건식은 조건을 덮어쓰지 않고 읽기 전용으로 유지한다. 마지막 규칙은 삭제할 수 없다. 관찰 지표와 평소 기준은 모두 한글 설명과 변수명을 함께 표시하며, 평소 기준은 선택한 지표에 이미 정의된 기준만 고른다. 규칙 편집 중 새 평소 기준을 만들지 않고 해당 지표의 기준이 없으면 고정 숫자로 비교한다. 정상 기준 구간 선택은 규칙 저장에 필요하지 않으며, 평소 기준이 필요한 조건은 별도 평가 시 기준 부족이면 판정을 유보한다. ‘규칙에 쓸 지표’에는 요청 수·서로 다른 객체 수 등 기존 지표와 401/403/404/5xx 응답 수, 객체 ID 없는 요청 수, 상태 코드 종류 수·최소/최대/평균, 요청 시간 범위를 읽기 전용 고정 지표로 제공한다. 별도 집계 지표 생성 화면은 없고 이전에 저장된 사용자 집계 지표는 이름과 참조를 유지해 읽을 수 있다. ‘지표로 계산하기’에서는 새 계산 지표 이름을 사용자가 영문 소문자·숫자·밑줄로 정하고, 생성 뒤에는 참조 보호를 위해 이름을 고정한다. 계산식은 고정·기존·계산 지표 버튼과 계산기 키 또는 직접 입력으로 만들며 사칙연산·괄호·우선순위를 지원한다. 입력 중 계산식을 미리 보여준다. 삭제하려는 변수가 규칙·기준·다른 변수에 쓰이면 거부한다. 새 규칙은 꺼진 상태로만 추가한다. 백분위 기준은 같은 기준을 쓰는 다른 규칙과 공유한다. 고급 표현식(`not`, 지표 간 산술 비교 등)은 설명·사용·알림만 수정하고 조건식은 유지한다. 이용자 화면에는 원문 규칙 형식이나 JSON 입력창을 노출하지 않는다. 변경 요약을 확인한 다음 **규칙 적용**을 눌러 경고를 검토하고 ‘적용 확인’을 눌러 저장한다. 취소하면 편집 내용은 화면에만 남는다. 로그가 없어도 관리자 권한과 유효한 설정이면 적용할 수 있다. 서버는 `validate_rules()`와 적용본 revision 일치를 요구한다. 잘못된 설정·권한 없는 저장은 적용하지 않는다. 저장은 `ops_records`의 새 `rules` 레코드와 감사 이력에 남으며 `analyzers/rules.json` 파일은 바뀌지 않는다. 다른 관리자가 먼저 저장했거나 페이지를 오래 열어둔 경우 409를 반환하므로 새로고침 후 다시 수정한다. 기존 수동 검증 API에서 남기는 `rules_revision`은 검증 당시 적용본 ID이고 `rules_digest`는 실제 검증한 설정의 해시이므로 둘을 동일한 의미로 보지 않는다. 규칙 적용은 트래픽 평가를 실행하지 않으며, 주기적 자동 분석은 #97 통합 전까지 미연결이다. 기존 정상 기준과 새 규칙 버전 사이의 재보정·표시는 아직 통합 검증되지 않았다
- 규칙 백업 관리(`/analyzers/backups`): 전역 메뉴가 아닌 트래픽 규칙(`/analyzers`) 화면 안의 관리자 전용 링크로 진입한다. 관리자만 현재 **적용된** 규칙 설정을 시점별로 PostgreSQL에 보관하고 `rules_YYYY-MM-DD_HHMMSS_<식별자>.json` 파일로 내려받을 수 있다. 파일명의 날짜·시각은 한국 시간이며 같은 초의 백업도 서로 다른 파일명으로 저장된다. 백업 화면은 `백업 하기`(현재 적용본을 DB에 저장)와 `백업 불러오기`(서버 보관 목록·내 파일)로 나뉜다. 목록에서 `백업 불러오기` 또는 `파일 다운로드`를 누를 수 있고, 내 파일은 `파일 선택하기` 또는 드래그 앤 드롭으로 지정한다. 불러오기 전에 선택한 백업명을 경고 카드에서 다시 확인하고 확인·취소를 선택한다. 로컬 백업 파일(최대 1MB)도 같은 경고와 서버 설정 검증을 거쳐 임시 규칙으로 불러온다. 규칙 화면 상단에 불러온 파일명과 현재 적용본과의 변경 여부를 표시한다. 불러오기는 현재 적용본을 즉시 덮어쓰지 않으며, 트래픽 규칙 화면에서 변경 요약을 확인하고 revision 보호된 ‘규칙 적용’의 경고를 확정해야 적용된다. 가져오는 동안 적용본이 바뀌면 초안을 버리고 재선택을 요청한다. 백업은 규칙 설정만 포함하며 로그·검증 결과·DB 전체의 백업은 아니다
- 트래픽 분석(`/traffic`)은 요청 추이와 수동 규칙 검증 결과·근거·조치 상태를 조회한다. API·결과별로 거를 수 있다. 명세·로그 입력은 인벤토리로, 규칙 설정은 트래픽 규칙으로 모았다. 수동 재생은 API에서 별도로 수행할 수 있다. 주기적 자동 분석은 미연결이며 화면에 이를 명시한다. 대시보드도 수동 검증 건수를 실시간 알림으로 표시하지 않는다
- 능동 검사는 admin만 설정 JSON 미리보기와 별도 승인 후 실행한다. #54의 공통 경계를 사용하며 운영 화면에서는 로컬 GET 최대 200회·60초로 제한한다. 인증값은 서버 프로세스의 `AP_EYE_TARGET_` 접두사 환경변수로만 전달한다. 기존 CLI 예제의 인증 환경변수 이름은 운영 화면용으로 변경해야 한다. 미리보기는 10분 유효하고 한 번만 실행할 수 있다. 페이지 조회·새로고침·이상 알림은 검사를 시작하지 않는다
- 분석·검사 결과와 조치 상태, 입력 반영, 규칙 변경, 검사 시작·완료·실패를 DB와 감사 이력에 남긴다. 결과의 조치 상태는 analyst·admin이 변경한다. 대시보드 건수는 최근 50회 실행 기준이며 입력·실행이 없으면 미실행으로 표시한다
- 대시보드의 API 트래픽 그래프는 설정한 실제 로그만 읽어 15초마다 갱신한다. 출처와 실제 여부를 확인해 반영한 로그로 전환할 수도 있다. 과거 출처 미확인 입력과 그 분석 결과는 삭제하지 않고 운영 집계에서 제외한다. 실제 입력이 없으면 트래픽 미연결로 표시한다. 시간별 요청량·4xx/5xx, API별 상위 10개 요청량과 구간별 수치를 보여준다. 비로그인 요청도 포함하며, 범위는 최근 관측 시각 기준 1/6/24시간 또는 읽은 로그 전체다. 최대 5000줄·2MB 범위이며 자료가 없는 구간은 0건으로 만들지 않는다. 그래프 조회는 DB 반영·분석·능동 검사를 실행하지 않는다
- 실제 조직 ML 분석기·Akto·ARTEX·LLM 연결은 없으며 미연결로 표시한다. 기존 합성 모의 분석기를 실제 분석기로 사용하지 않는다. 실환경 탐지율·오경보율은 미측정이다
- FastAPI의 자동 문서(`/docs`, `/openapi.json`)는 로그인 없이 API 목록을 보여주므로 껐다
- 127.0.0.1에서만 열고 HTTPS가 아니다. 다른 PC에서 접속하려면 TLS를 앞에 두는 일이 먼저다
- 이전 프로젝트와 다른 점: 외부 CDN·폰트를 쓰지 않는다(데이터를 밖으로 보내지 않는 조직에서도 화면이 뜨게). Jinja2 서버 렌더링과 Tailwind는 아직 안 쓴다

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

## 대상 앱 연결 템플릿

팀 공통 대상으로 연결을 확인하려면 [Memos 지속 테스트 환경](memos-test-target.md)을 사용한다. 전용 포트·테스트 DB·별도 계정을 만들고 화면에 시험 출처를 표시한다. 일반 대상 앱 설정과 운영 트래픽 집계는 아래 템플릿을 따른다.

[로컬 대상 앱 연결](target-gateway.md)에 upstream·API 접두사·게이트웨이 포트를 설정하는 방법을 정리했다. 특정 앱과 계정은 포함하지 않으며, 접속 정보와 키는 Git에서 제외되는 `.runtime/target-gateway/gateway.env`에 둔다.
