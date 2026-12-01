# src

팀 자체 코드를 둔다. BOLA 판정 로직 실험, 평가 하네스 등.

ARTEX 운영 연동(#164)은 기존 `python -m ap_eye.ops`로 실행합니다. 로컬 모델(기본)과 OpenRouter(선택)는 [서버 환경변수](artex-model.env.example)로 선택하며 승인·실행·취소·저장·화면은 같은 제품 코드를 사용합니다. [실행 계약과 외부 API 전송 범위](../arch/164-artex-ops.md#기존-운영-앱에서-모델-선택)를 확인하세요.

- akto 기여용 코드는 여기가 아니라 fork 레포(예정, `AP-EYE/akto`)에서 작업한다. fork는 기여 지점이 정해지면 만든다.
- 예전 킥오프 데모는 2026-11-03 사용 종료로 제거했다. [삭제 전 코드·실험 기록](https://github.com/AP-EYE/workspace/tree/2eb35c49a5d803a28ddb1da28f0dae502e71207a/notes/%EC%96%91%EC%9C%A0%EC%83%81/%EB%8D%B0%EB%AA%A8%EC%BD%94%EB%93%9C)은 Git 이력에서 확인할 수 있다.

## 실제 요청으로 통합 서비스 실행

레포 루트에서 `python scripts/service.py up`을 실행해요. VulnShop, 수집 경로, 운영 화면과 로컬 LLM을 함께 띄우고 최초 계정을 준비해요. 실제 정찰, 로그인, 본인·타인 객체 조회가 1차 의심과 ES 세션을 거쳐 2차 결과로 저장되는지 확인해요. [계정 확인과 종료 방법](../docs/service-guide.md)을 참고해요.

## 기본 수집 데모만 실행

Docker Compose 2.24.4 이상이 필요합니다. 저장소 루트에서 실행하면 운영 화면, PostgreSQL, 테스트 API, 게이트웨이, Filebeat, Elasticsearch가 함께 뜹니다.

```sh
docker compose -f src/docker-compose.yml -f src/docker-compose.demo.yml up -d --build --wait --wait-timeout 150
```

- 운영 화면은 [http://127.0.0.1:52183](http://127.0.0.1:52183)에서 열 수 있습니다. 처음 로그인하려면 아래 명령으로 데모 계정을 만듭니다.
- 게이트웨이는 [http://127.0.0.1:58083/catalog.json](http://127.0.0.1:58083/catalog.json)에서 합성 상품 목록을 제공합니다. DB와 Elasticsearch는 Compose 네트워크 안에서 사용하고, 데이터는 데모 전용 볼륨에 저장합니다.

```sh
docker compose -f src/docker-compose.yml -f src/docker-compose.demo.yml exec ops python -m ap_eye.ops create-user demo admin
```

정상 요청 하나가 게이트웨이를 거쳐 Elasticsearch에 적재되는지 확인할 때는 다음 명령을 실행합니다.

```sh
docker compose -f src/docker-compose.yml -f src/docker-compose.demo.yml exec -T ops python -m ap_eye.tests.run_demo_smoke
```

종료할 때는 같은 Compose 파일로 `down`을 실행합니다. 계정과 로그 볼륨은 다음 실행에 다시 사용됩니다.

`develop` 대상 PR과 `develop`의 새 커밋에서는 GitHub Actions가 Python·화면 테스트, 별도 PostgreSQL 통합 테스트, 위 데모 기동과 로그 적재 검사를 실행합니다.

## 폴더 구조 (#55)

플랫폼 코드와 데모를 나눈다. 데모는 플랫폼 코드를 합성 입력으로 실행하는 예시 설정이다.

```
src/ap_eye/                   플랫폼 코드 (개발)
  inventory/                  명세·트래픽 → API 인벤토리
    __init__.py               명세와 트래픽 대조 (endpoint_inventory)
    store.py                  인벤토리 저장소 (PostgreSQL)
    openapi.py                명세 가져오기: OpenAPI 3.x, Swagger 2.0 (read_spec, import_spec)
    traffic.py                경로 정규화와 명세·트래픽 대조 (normalize_path, compare, record_traffic)
  gateway/                    게이트웨이 설정: nginx.conf(대상 앱은 AP_EYE_UPSTREAM), 로그 한 줄을 만드는 log.js (njs)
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
  scanner/                    승인된 GET 어댑터·HTTP/CLI (#104), 외부 스캐너 연결부
  targets.py                  비밀값 없는 로컬 대상 설정 검증
  evidence.py                 응답 해석·계정별 공개 근거·실패 코드 공통 계약 (#103)
  scan.py                     설정 기반 읽기 검사와 CLI
  pipeline.py                 5단계 실행 (입력 → 인벤토리 → 이상 징후 → 능동 검사 → 근거·보고서)
  dashboard/                  대시보드 서버(server.py)와 화면(web/)
  ops/                        로그인·권한이 있는 운영 대시보드 (서버·화면·로컬 실행기)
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

## 계정별 검사 근거 (#103)

[`ap_eye/evidence.py`](ap_eye/evidence.py)는 설정 기반 검사와 후속 GET 어댑터(#104)가 함께 쓰는 모듈이다.
[#107 연결 계약 초안의 5·6절](https://github.com/AP-EYE/workspace/blob/b660b8e0d499a50a3f99bd7c3d223a59dfa4c8bd/arch/2026-10-31-integration-contract.md)을 기준으로 구현했다.
11/3 통합용 필드·실패 코드·실행 출처 제안이며, #98/#107의 팀 합의가 끝났다는 의미는 아니다.

`findings[]` 하나는 `api_id, api_key, path`와 요청한 `record_id`, 별도 `access_policy`, 판정·사유를 묶는다.
그 안의 `evidence[]`에는 소유자 계정과 비교 계정의 근거가 순서대로 들어간다. 비교 계정이 여러 개면
각 쌍을 별도 finding으로 만들고 소유자 조회는 한 번만 실행한다. 공개 근거의 기존 5개 필드는 유지한다.

| 필드 | 의미 |
|---|---|
| `account` | 승인된 `TargetConfig.accounts[].name` 별칭. 원본 응답이나 모델이 정한 신원이 아니다 |
| `status` | 관측한 대상 API의 HTTP 상태(100~599 정수). 관측하지 못하면 `null`. 어댑터 서버의 HTTP 상태와 다르다 |
| `record_id` | 응답에서 요청 객체와 유일하게 일치한 ID. 원래 문자열/정수 자료형을 유지하고, 비교만 `targets.identifier()`로 문자열 정규화한다 |
| `owner` | 응답에서 확인한 소유자 ID를 문자열로 정규화한 값. 설정의 principal이나 정책에서 추정해 넣지 않는다 |
| `error` | 성공·실제 대상 HTTP 응답이면 `null`, 전송·해석·어댑터·경계 실패면 아래 고정 코드. 예외 전문은 넣지 않는다 |

확인되지 않은 `record_id, owner`는 `null`이다. 요청한 ID는 `findings[].record_id`에만 남는다.
불리언·실수·빈 문자열·`null`은 확인된 ID로 인정하지 않는다. 누락·중복·해석 실패 시 요청 ID를 복사해 채우지 않는다.
응답 전문·헤더·인증값은 근거 필드에 포함하지 않는다.

성공 예시: 요청 ID가 `"6"`이고 응답 ID가 정수 `6`이어도 같은 객체로 비교하되 자료형은 보존한다.
두 계정 모두 같은 객체를 받았다는 사실만으로 BOLA를 정하지 않고, 별도 접근 정책과 소유자 신원을 판정기가 함께 확인한다.

```json
{
  "api_key": "private-list",
  "record_id": "6",
  "evidence": [
    {"account": "bob", "status": 200, "record_id": 6, "owner": "2", "error": null},
    {"account": "alice", "status": 200, "record_id": 6, "owner": "2", "error": null}
  ]
}
```

### 공통 함수와 신원 연결

```python
from ap_eye.evidence import failure_response, interpret_response, serialize_evidence

# config, api, obj는 승인된 실행의 설정에서 선택한다.
# boundary는 실행 전체가 공유하는 기존 ScanBoundary다. 요청마다 새로 만들지 않는다.
account = config.account(obj.owner_account)
raw = boundary.read(api.key, obj.object_id, account.name)
interpreted = interpret_response(raw, api, obj.object_id)
public = serialize_evidence(interpreted, account=account, redact=boundary.redact)

# 후속 어댑터 통신이 실패했을 때의 표현. 실제 요청/예외 처리는 #104에서 구현한다.
failed = failure_response(account, source="adapter", reason="transport_error")
public_failure = serialize_evidence(failed, account=account, redact=boundary.redact)
```

`interpret_response()`는 기존 JSON Pointer 해석을 재사용하고 내부 결과의 `body`를 `{id, owner}` 또는 `null`로 줄인다.
이 내부 결과에는 응답이 반사한 인증값이 남아 있을 수 있으므로 공개용이 아니다.
`serialize_evidence()`는 선택한 계정과 응답의 계정이 같은지 확인하고, 계정·객체 ID·소유자 값에
해당 실행의 `boundary.redact`를 반드시 적용한다. 쿠키의 개별 값도 가린다. HTTP 상태·검증된 고정 오류 코드는
계약 값을 유지한다. 이미 공개용으로 마스킹한 근거는 다시 마스킹하지 않으며, 고정 판정·실행 출처도
짧은 쿠키 값과 우연히 겹친다는 이유로 바꾸지 않는다. 잘못된 계정·상태·알 수 없는 오류 코드는
입력을 되비추지 않는 `ValueError`로 중단한다. 계정에 사용할 인증값은 기존 경계에서만 환경변수로 해석한다.
이 함수들이 승인을 대신하거나 계정의 실제 로그인 신원을 새로 검증하지는 않는다.

보고서에는 직렬화한 근거를 사용한다. 모델로 보낼 경우에도 원본 응답을 보내지 않으며,
외부 전송 허용 범위는 #95/#107의 별도 계약을 적용한다. 근거 생성 자체가 외부 전송을 허용하지 않는다.

### 실패와 대상 응답 구분

| 상황 | `status` | `error` | 기존 판정 처리 |
|---|---|---|---|
| 대상이 실제 403/404 응답 | 실제 403/404 | `null` | 정책 확인 + 소유자의 동일 객체 200이 확인된 경우만 정상 |
| 대상 통신 실패 / 응답 읽기 중 실패 | 미관측이면 `null`, 이미 관측했으면 해당 상태 | `transport_error` | 보류 |
| 대상 응답 제한·해석 실패 | 관측한 상태 | `redirect_blocked`, `response_too_large`, `invalid_json`, `time_budget_exceeded` | 보류 |
| 객체 누락·중복·매핑 실패 | 200 | `object_missing`, `ambiguous_object`, `response_mapping_failed` | 보류. 목록 누락을 접근 차단으로 추정하지 않음 |
| 어댑터 자체 통신·실행 실패 | `null` | `adapter_transport_error`, `adapter_timeout`, `adapter_unavailable`, `adapter_invalid_response` | 보류 |
| 요청 전 경계 거부를 기록하는 경우 | `null` | `guard_approval_required`, `guard_method_not_allowed`, `guard_target_out_of_scope`, `guard_account_not_approved`, `guard_request_budget_exceeded`, `guard_time_budget_exceeded` | 보류. 대상에 요청한 것으로 세지 않음 |

예를 들어 어댑터 통신 실패는 아래처럼 기록하며 대상 403으로 변환하지 않는다.

```json
{"account":"alice","status":null,"record_id":null,"owner":null,"error":"adapter_transport_error"}
```

`failure_response()`는 허용된 `source`와 `reason`만 받고 대상 상태·본문을 받지 않는다.
어댑터/경계 오류 코드와 대상 HTTP 상태를 섞은 입력은 거부한다. 현재 configured 검사의 승인·경계 예외는
기존대로 호출자에게 전파하며, 이 작업에서 예외를 잡아 정상 종료나 빈 정상 finding으로 바꾸지 않는다.
실행 전체의 `running/completed/failed`와 계정별 HTTP 상태·판정은 별개다.

### 실행 출처와 호환 범위

공개 근거는 v1의 5개 필드를 유지하고 출처는 바깥 `active_scan.execution`에 추가한다.

```json
{"evidence_version":1,"scanner":"configured","adapter_version":null,"llm_used":false}
```

- `evidence_version`: 근거 계약 버전. `scanner`: 실제 요청 실행 경로의 기계 판독용 이름.
- `adapter_version`: configured 경로는 `null`; 후속 ARTEX 경로는 실제 어댑터 버전/커밋을 기록한다.
- `llm_used`: 그 검사 실행에서 실제 모델을 호출했는지 여부. ARTEX 경로에서 `false`를 그대로 복사하지 않는다.
- 기존 `engine` 설명 문장은 configured 경로에서 그대로 유지한다. 기계 판독에 이 문장을 비교하지 않는다.
- 기존 `findings`, 판정·사유, `evidence`, 요청 횟수, Markdown 보고서 형식은 유지한다. JSON에는 `execution`만 추가된다.
  `ap_eye.scan.interpret_response` import도 계속 사용할 수 있다. `guard/`, `verdict/`의 로직은 변경하지 않았다.

ARTEX 없이 `src/`에서 아래 테스트를 실행할 수 있다. 두 계정의 실제 loopback GET, 저장된 JSON/Markdown,
ID 자료형·불일치·해석 실패, 어댑터/경계 실패 구분, 인증값 제거를 확인한다.

```bash
python -m unittest -v ap_eye.tests.test_evidence ap_eye.tests.test_configured_scan ap_eye.tests.test_verdict
```

공통 Memos 사례·계정은 기존 [`examples/memos-local.json`](examples/memos-local.json)과
[`ap_eye/tests/run_memos_integration.py`](ap_eye/tests/run_memos_integration.py)를 유지한다.
Docker가 준비되면 `python -m ap_eye.tests.run_memos_integration --output .runtime/issue103-memos`로
변경하지 않은 Memos 0.9.0에서 4개 정답 사례 + 정책 미확인 대조군을 확인한다. ARTEX 연결·격리는 #104~#106의 후속 범위다.

2026-11-02 최종 점검: 집중 테스트 41개 통과. 짧은 쿠키 값에 의한 이중 마스킹·고정 코드 변형 반례를
추가하고 수정했다. `platform_demo/`의 `npm test`도 성공했다
(플랫폼 168개 중 135개 통과·PostgreSQL/게이트웨이 미연결로 33개 건너뜀, 모의 분석기 10개 통과,
범위 거부·보고서 마스킹 및 화면 테스트 통과). ARTEX 없이 기존 로컬 데모의 `BOLA, 정상, 보류`와
공통 근거를 `platform_demo/output/report.json`에 생성했다. Docker 데몬 조회가 15초 안에 응답하지 않아
Windows 경유 실행 대신 WSL 엔진 직접 연결과 일회용 loopback 중계로
[Memos 0.9.0 재검증](../docs/target-connection/2026-11-02-memos-issue103/README.md)을 완료했다.
정답 4/4 일치, 정책 미확인 대조군 보류, GET 10회, 인증값 미포함을 확인했고 기존 Memos 결과의
근거·판정·보고서 호환성도 확인했다. Docker Desktop의 Windows 연결 문제를 복구한 것은 아니며,
ARTEX 연동·전체 데이터셋 성능 평가와도 구분한다.

## 승인과 한도를 공유하는 로컬 GET 어댑터 (#104)

`ap_eye/scanner/`에 **HTTP 도구 → 실행별 어댑터 → 기존 ScanBoundary → 승인된 대상 API** 경로를 추가했다.
대상 응답은 #103의 공통 함수로 해석·마스킹하며 판정기를 호출하지 않는다. 실제 ARTEX Worker 도구 등록은 #106,
직접 통신 우회 차단과 버전 고정은 #105 범위다. 선행 구현은 미병합 PR #110이며, #98/#107의 계약 검토도 남아 있다.

- 진입점은 `127.0.0.1:<port>`의 **`POST /v1/read`** 하나다. 내부 제어 POST와 대상 API의 GET을 구분한다.
- 모델 입력은 `{"api_key":"detail","object_id":6,"account":"bob"}`처럼 정확히 3개 필드만 받는다.
  URL·헤더·인증값·메서드·승인 여부·실행 ID·한도 변경 필드는 거부한다.
- 신뢰된 실행자가 설정과 승인을 한 번 전달해 `ApprovedReadRun`을 만들고, 새 무작위 토큰을 해당 실행에 연결한다.
  HTTP 실행기는 토큰을 정적 `Authorization: Bearer ...` 헤더에 둔다. 모델 인수·프롬프트·URL·로그에 넣지 않는다.
- 모든 호출은 같은 `ScanBoundary`와 최초 마감 시간을 공유한다. 재시도·동시 호출·클라이언트 연결 끊김이 한도를 돌려주지 않는다.
- `evidence`는 기존 5개 필드다. `context.record_id`는 요청 객체, `evidence.record_id`는 확인된 응답 객체다.
  어댑터 HTTP 상태와 대상의 `evidence.status`는 별개다. 미확인 계정으로 근거를 만들지 않는다.
- 실행 출처는 `scanner=get_adapter`, `adapter_version=1`이다. 호출자의 LLM 사용을 알 수 없으면 `llm_used=null`이며,
  신뢰된 실행자만 실제 사용 여부를 지정한다. 기존 configured 경로의 `llm_used=false`는 바꾸지 않는다.

로컬 CLI는 아래처럼 `src/`에서 실행한다. 실제 대상이 실행 중이고 설정의 포트·두 계정과 인증 환경변수가
이번 승인 범위에 맞아야 한다. 예제 설정만으로 Memos가 생성되지는 않는다.

```powershell
# 신뢰된 실행기가 매 승인마다 새로 발급하고 서버·HTTP 실행기에만 전달한다.
$env:AP_EYE_ADAPTER_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python -B -m ap_eye.scanner --config examples/memos-local.json --approve --port 52175
```

CLI는 로컬 GET 최대 200회·60초로 제한하고, 토큰·설정·쿠키를 출력하지 않는다. 승인하지 않으면 리스너를 열지 않는다.
시간/요청 한도 종료는 종료 코드 3, Ctrl+C는 130, 시작 설정 오류는 2다. CLI는 외부의 완료 여부를 추측하지 않는다.
신뢰된 Python 제어기는 `ApprovedReadRun.finish()/cancel()/fail()`을 사용하고 `LocalReadAdapter` 컨텍스트를 닫는다.
중단은 새 요청을 막고 이미 허용한 요청의 종료를 기다린다. 이미 전송된 GET을 취소했다고 주장하지 않는다.

입출력·상태·승인 화면 연계·검증 범위는 [설계와 실행 기록](../docs/target-connection/2026-11-02-get-adapter/README.md)에 있다.

```bash
python -B -m unittest -v ap_eye.tests.test_get_adapter ap_eye.tests.test_evidence ap_eye.tests.test_configured_scan ap_eye.tests.test_verdict
```

2026-11-02 위 집중 테스트 **65개 통과**(신규 어댑터 24개). 실제 loopback 대상의 수신 기록으로
동시 8회 호출에서 GET 2회만 전송, 범위 위반·미승인·종료 이후 추가 전송 0회, 응답·오류·민감값 제외를 확인했다.
`platform_demo/`의 `npm test`도 성공했다(플랫폼 192개 중 **159개 통과·환경 미연결 33개 건너뜀**,
모의 분석기 10개 및 범위·마스킹·대시보드 JS 검사 통과).
이는 AP-EYE 어댑터와 로컬 HTTP 호출의 검증이며 실제 Worker 연동이나 네트워크 격리 성공은 아니다.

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
| `request_id` | nginx가 붙인 요청 ID |
| `client` | 보낸 쪽 IP·User-Agent의 지문(`ip`, `ua`)과 종류(`ip_kind`, `ua_kind`). 원문은 남기지 않는다(#188) |
| `connection` | 같은 TCP 연결 지문(`id`, 접속 주소·포트·nginx 연결 번호의 지문)과 연결 안 순번(`seq`). 같은 연결이면 같은 클라이언트다(#224) |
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
- `User-Agent`, `X-Forwarded-For`, `X-Real-IP`, `Forwarded` 등 IP·UA가 담기는 헤더도 `hmac:` 지문으로 바꾼다. 클라이언트 IP는 nginx가 본 접속 주소(`remote_addr`)만 쓰고 `X-Forwarded-For`는 믿지 않는다. 종류 구분은 `ap_eye/gateway/origin.js`, 정의는 [피처 정의 10절](../docs/research/2026-11-15-api-request-features/README.md#10-구현-screening-features3-188-요청-출처)
- 호스트에서 보내면 Docker NAT 때문에 IP가 모두 같다. 컨테이너별로 IP를 나눈 시험 트래픽은 `AP_EYE_TRAFFIC_RUN=<구분값> docker compose --profile traffic up client-a client-b client-c`(`platform_demo/origin_traffic.py`), 확인 테스트는 `ap_eye/tests/test_origin_traffic.py`
- 설정을 바꾸면 `docker compose restart gateway` (`nginx.conf`는 시작할 때 `AP_EYE_UPSTREAM`을 채워 넣는 틀이라 reload로는 반영되지 않는다). `log.js`만 바꿨으면 `docker compose exec gateway nginx -s reload`
- 확인 테스트(`ap_eye/tests/test_gateway_log.py`)는 게이트웨이가 떠 있을 때만 돈다

### 취약 앱 뒤에 붙이기 (#220)

교수님 11/20 피드백 4에 따라 취약 앱의 요청·응답을 모두 남긴다. `docker-compose.target.yml`(metadata.js)은 운영 앱용이라 본문을 남기지 않으니 이 게이트웨이를 쓴다.

1. 취약 앱을 그 앱의 방법대로 띄우고 호스트 포트를 확인한다. 예: VulnShop이 `localhost:3000`
2. `AP_EYE_UPSTREAM=host.docker.internal:3000 docker compose up -d gateway`
3. 브라우저·ARTEX 등 모든 요청을 앱 대신 `http://127.0.0.1:58080`으로 보낸다. 앱 포트로 바로 보낸 요청은 로그에 남지 않는다
4. `.runtime/gateway/access.log`에 한 줄씩 쌓이는지 본다. 테스트 API로 돌아가려면 `AP_EYE_UPSTREAM` 없이 다시 2번

- 앱이 같은 Docker 네트워크에 있으면 `서비스이름:포트`도 된다
- 앱이 `Host` 헤더를 검사해 403을 내면 앱의 허용 호스트에 `127.0.0.1:58080`을 넣는다
- Windows는 일부 포트를 예약해 둔다. 앱 포트를 못 열면 `netsh interface ipv4 show excludedportrange protocol=tcp`로 확인한다
- 본문은 JSON과 폼만 남긴다(위 `logged`). HTML 화면 위주의 앱은 응답 본문이 `skipped`로 남는다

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

### 세션 묶기 (#224)

1차에서 잡힌 요청 하나로 ES에서 같은 사용자의 요청(정찰 → 로그인 → 이후 요청)을 시간순으로 모은다. 이벤트는 위 공통 이벤트에 `basis`(`token`, `cookie`, `login`, `connection`, `ip`)와 `anchor`(기준 요청 여부)를 더한 것이다. 규칙과 근거는 [세션 묶기 근거](../docs/research/2026-11-22-세션-묶기-근거.md).

```bash
ES_PASSWORD=<elastic 비밀번호> python -m ap_eye.collector.session <request_id>
ES_PASSWORD=<elastic 비밀번호> python -m ap_eye.collector.session_summary <request_id>
ES_PASSWORD=<elastic 비밀번호> python -m ap_eye.model.stage2_session <request_id> [--first-stage file.json] [--dry-run]
```

```python
from ap_eye.collector.session import es_search, group_session
from ap_eye.collector.session_summary import summarize_session
events = group_session(es_search(), request_id)
summary = summarize_session(events)  # 32KB 이내 세션 요약 (#215)
```

### ES에서 피처 추출 (#242)

게이트웨이 파일 대신 ES(#212 공통 포맷)에서 기간 `[start, end)`의 로그를 읽는다. 문서는 `session.to_record()`로 게이트웨이 로그 한 줄 모양으로 되돌린 뒤 `to_event()`로 바꾸므로, 결과는 `read_gateway_log()`와 같은 `(이벤트, 집계)`다. 피처 추출(`collector_events`, `window`)은 그대로 쓴다.

- 정렬은 `@timestamp`(게이트웨이 시각) → `log.offset` → `http.request.id`이고, 페이지는 `search_after`로 넘긴다. 같은 초의 요청도 빠지거나 겹치지 않는다.
- 같은 로그를 파일로 읽은 이벤트·피처와 ES에서 읽은 것이 같은지 `tests/test_collector_es.py`가 Filebeat 변환을 흉내 내 확인한다.
- **실제 ES 확인 (2026-11-25, kkaturi14 PC).** start-local ES 9.5.7 + 위 compose의 Filebeat(`elastic` 프로필). 데이터는 실제 사용자 트래픽이 아니라 **직접 만든 시험 트래픽**이다.
  - test-api 로그: 그날 게이트웨이에 쌓인 187건(전체 테스트가 보낸 요청 157건, 직접 보낸 요청 30건)이 ES에서 모두 변환됐다(실패 0). 같은 기간 게이트웨이 파일도 187건이다. 직접 보낸 요청(alice·bob 각 12건, 서로 다른 기록 3개, alice의 403 3건)이 창 피처에 그대로 나왔다(`auth_failure_ratio` 0.25).
  - VulnShop 로그(`--ownership`으로 소유자 피처 포함): 시나리오 23건(비로그인 정찰 3, 로그인 2, 각자 내 정보 8·주문 목록 4, john이 남의 정보 3·주문 3). john의 `GET /api/users/{id}` 창은 `owner_other_ratio` 0.43(3/7), `GET /api/orders/{id}`는 0.67(2/3), jane은 0이다. 로그 파일로 계산한 값과 같다.
  - 두 경우 모두 출력에 토큰·지문·이름·이메일·카드번호가 없었다.
  - 정렬 키 매핑을 직접 조회했다(2026-11-26, 같은 PC, `GET filebeat-*/_mapping/field/http.request.id,log.offset,@timestamp`): `http.request.id` keyword, `log.offset` long, `@timestamp` date. `text` 필드였다면 정렬이 오류로 끝났을 것이다(#243 리뷰).

```python
from ap_eye.collector.es import read_es_events
from ap_eye.collector.session import es_search
events, stats = read_es_events(es_search(), start, end)  # start, end: 시간대가 있는 datetime
```

```bash
ES_PASSWORD=<elastic 비밀번호> python -m ap_eye.screening.es_features --start 2026-11-25T00:00:00Z --end 2026-11-25T01:00:00Z --spec openapi.yaml --windows-only
```

- 창은 `--start`부터 `--seconds`(기본 300) 간격으로 자른다. `--end`를 넘는 마지막 창은 계산하지 않고 `incomplete_tail_requests`로 센다.
- **`--spec <OpenAPI 파일>`을 준다(#243 리뷰).** 경로를 명세 템플릿으로 묶어 `/api/users/alice` 같은 숫자 아닌 값을 가린다. 명세에 없는 경로는 운영 자동 수집처럼 `GET /unmapped`로 바꾸고 객체(`record_id`)를 지운다(순차 표시 -1). 여러 번 줄 수 있고 JSON·YAML 모두 된다. 출력의 `spec_templates`, `unmapped_requests`로 몇 건이 바뀌었는지 본다. 명세 없이 돌리면 숫자·UUID 조각만 가려져서 이름이 남을 수 있어 경고를 낸다.
- `--ownership <설정 JSON>`을 주면 응답 소유자 피처(#233)도 계산한다. 소유자 규칙은 `/unmapped`로 바꾸기 전 원래 경로로 맞춘다.
- 가명 키는 `AP_EYE_PSEUDONYM_KEY`(16바이트 이상, 짧으면 CLI가 바로 오류를 낸다). 없으면 실행마다 새 키라 실행끼리 가명을 비교할 수 없다. 출력에는 가명과 숫자만 있다.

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

합성 데모(`npm run dev`)의 "API 인벤토리" 화면이 저장소를 읽는다. 아래 운영 화면과 별개다. 화면 예시: [`docs/research/assets/2026-10-30-inventory-ui.png`](../docs/research/assets/2026-10-30-inventory-ui.png)

- 시작할 때 `serve_dashboard.py`가 데모 명세와 게이트웨이 로그(`.runtime/gateway/access.log`, 있으면)를 저장소에 넣는다. 저장소는 `AP_EYE_DATABASE_URL`, 없으면 compose의 개발 DB다
- 목록을 대조 결과(`트래픽에만 있음`, `명세에만 있음`, `명세 + 트래픽`)와 출처로 거른다. 아래에 최근 이력 50건을 보여준다
- API마다 소유자, 중요도, 민감 데이터 종류(쉼표로 구분)를 입력해 저장한다. 빈 값으로 저장하면 지운다
- 저장소에 연결하지 못하면 빈 목록 대신 그 사실을 알리고 데모 실행의 API 목록을 보여준다. 연결은 5초 안에 포기한다
- 서버 API: `GET /api/inventory`(목록과 이력), `POST /api/inventory/annotate`(운영자 입력). 쓰기는 `Content-Type: application/json`만 받는다. 다른 사이트가 사용자의 브라우저로 JSON을 보내려면 CORS 사전 요청이 필요한데, 이 서버는 답하지 않으므로 막힌다
- 데모 명세에 호출되지 않는 `GET /api/records`를 넣어 `명세에만 있음`을 볼 수 있게 했다
- 운영자 입력의 변경 이력(누가 언제 바꿨는지)은 아직 남기지 않는다

## 모델 연결부 (#95)

이상 징후가 뜬 구간을 모델에게 **말로 설명**하게 한다. 설명은 보조 자료일 뿐이고 **BOLA 판정이 아니다**. 판정은 `verdict/read_bola.py`가 요청 근거로 따로 한다. 매뉴얼은 [`ap_eye/model/README.md`](ap_eye/model/README.md), 로컬 환경 셋팅·명령어·모델 비교는 [`../docs/model-local-setup.md`](../docs/model-local-setup.md).

- **쓰는 법:** `analyze_anomaly(anomaly, analysis_id=...)` 하나. `anomaly`는 `behavior_rules.evaluate`의 결과(또는 파이프라인 `anomaly` dict), `analysis_id`는 그 평가 레코드의 ID(#107 3절)다. 네트워크 예외를 던지지 않고 항상 결과 dict를 돌려준다.

```python
from ap_eye.model import analyze_anomaly, separate_fields
explanation = analyze_anomaly(anomaly, analysis_id=record["id"])  # 기본 백엔드 = 로컬 Ollama
record = separate_fields(anomaly, explanation, verdict)  # 설명과 판정을 다른 필드로 저장
```

- **입력(모델로 보내는 범위):** `config.json`의 `data_scope: "summary"`가 기본이자 유일값. 보내는 건 **허용 목록으로 다시 만든 요약뿐**이다. 코드가 요약을 새로 구성하므로, 호출자가 더 많은 필드를 넘겨도 그 값은 모델에 닿지 않는다.

| 보내는 것 | 안 보내는 것 |
|---|---|
| 발동한 규칙 이름(의심 사유), 규칙별 **관측값·기준값(유한 숫자만)** | API 이름(`api_id`)·구간 길이·이상 여부 표시, 요청·응답 본문, 인증값·토큰·헤더, 원시 객체 ID, `actor` 등 그 밖의 모든 필드 |

- **출력(결과 형식):** #107 연결 계약 4절의 필드를 따른다.

| 키 | 내용 |
|---|---|
| `analysis_id` | 입력으로 받은 평가 ID를 그대로 돌려준다. 주지 않았거나 형식이 잘못되면 `null` |
| `status` | `ok` / `unavailable`(모델을 쓸 수 없음) / `error`(입력·응답 문제) / `skipped`(1차 자료 부족·이상 아님이라 설명 생략) |
| `explanation` | LLM 의심 설명 문자열. `status`가 `ok`일 때만 값이 있고 그 외에는 `null` |
| `suggested_checks` | 추가 확인 항목 목록. 지금은 설명만 만들므로 항상 `[]` |
| `error_code` | `ok`이면 `null`, 그 외에는 아래 고정 코드 하나 |
| `model` | 모델 이름 (예: `exaone3.5:2.4b`). 모르면 `unknown` |
| `model_version` | 모델 버전. 네트워크로 조회하지 않고 `config.json`의 `model_version`(예: `ollama list`의 ID)을 쓴다. 설정과 같은 모델로 실행했을 때만 붙이고, 없거나 다른 모델이면 `unknown` |
| `transfer_policy` | 적용한 전송 범위(지금은 `summary`). 보낸 내용의 사본은 남기지 않는다. 설정을 못 읽었거나 범위가 잘못됐으면 `null` |
| `created_at` | 연결부가 결과를 만든 UTC 시각(`2026-11-04T05:12:00Z` 형식). 저장 시각과는 별개 |
| `meaning` | 항상 `"LLM 보조 설명이며 BOLA 판정이 아님"` |

- **`error_code` 목록:** 화면(#99)은 이 목록으로 문구를 보여주고, 목록에 없는 코드도 안전하게 표시한다. 상태는 결과를 어떻게 다룰지, 코드는 왜 그렇게 됐는지를 나타낸다.

| `status` | `error_code` | 뜻 |
|---|---|---|
| `unavailable` | `config_invalid` | 설정이 잘못됨(파일이 없거나 항목이 빠짐, endpoint가 루프백이 아님, 지원하지 않는 `data_scope` 등). 설정 파일로 읽든 호출부가 직접 넘기든 같고, `backend`를 직접 넘겨도 설정은 모든 항목을 갖춰야 한다 |
| `unavailable` | `model_unreachable` | 모델 서버에 연결할 수 없음(꺼짐·리다이렉트 거부 포함) |
| `unavailable` | `model_timeout` | 제한 시간 안에 응답이 없음 |
| `unavailable` | `model_error` | 모델 서버가 HTTP 오류나 오류 응답을 돌려줌(예: 모델 미설치 404, 내부 오류 500) |
| `unavailable` | `invalid_model_response` | 모델 서버 응답을 해석할 수 없음 |
| `error` | `invalid_input` | 평가 결과나 `analysis_id` 형식이 잘못됐거나, 설명 문장을 만들 수 없는 값이 들어옴 |
| `error` | `response_truncated` | 설명이 토큰 한도에서 잘림 |
| `error` | `empty_response` | 설명이 비어 있음 |
| `error` | `backend_error` | 그 밖의 백엔드 예외 |
| `skipped` | `skipped_insufficient_baseline` · `skipped_insufficient_data` · `skipped_disabled` | 1차 평가 `status`가 각각 그 값이라 설명 생략 |
| `skipped` | `skipped_no_alert` | 알림도 발동 규칙도 없어 설명할 것이 없음 |
| `skipped` | `skipped_no_signals` | 알림은 있지만 보낼 관측값·기준값(발동 규칙)이 없어, 모델이 근거 없이 지어내지 않도록 생략 |

- **설명 ≠ 판정:** 결과에는 `verdict` 키가 없다. 한 레코드에 같이 둘 때는 `separate_fields`로 `anomaly` / `ai_explanation` / `verdict`를 **다른 키**에 담는다.
- **로컬 전용·전송 제한:** `endpoint`는 루프백(`localhost`/`127.0.0.1`)만 허용해 데이터가 원격으로 못 나간다. 모델에는 발동 규칙 이름과 관측값·기준값만 보내고 API 이름·구간은 보내지 않으며, 규칙·지표 이름은 안전한 식별자만 보낸다.
- **모델을 못 써도 동작:** 연결 실패·시간 초과·**설정 오류**는 예외가 아니라 `unavailable` 결과로, **잘린(중간에 끊긴) 응답**은 `error`로 내려온다(`explanation=null`, `suggested_checks=[]`, 사유는 `error_code`). 1차 분석과 능동 검사는 그대로 진행된다. **1차가 자료 부족이거나 이상이 아니면 모델을 부르지 않고 `skipped`** 로 남긴다. 회귀 테스트 `ap_eye/tests/test_model_connector.py`가 네트워크 없이 이 경로들을 고정한다.
- **백엔드 교체:** 지금은 로컬 Ollama 1종. 무료 외부 API 등 다른 백엔드는 `backends/`에 추가하고 `config.json`의 `backend`만 바꾸면 되며, 호출자(`analyze_anomaly`)는 바뀌지 않는다. 외부 전송 백엔드는 데이터 외부 반출 제약을 먼저 확인한다.

## 운영 화면 (#80, 1단계: 틀과 로그인)

`ap_eye/ops/`. 합성 데모 대시보드(`ap_eye/dashboard/`)와 별개로, 로그인한 사용자에게 실제 저장소를 보여주는 운영 화면이다. 스택은 FastAPI + uvicorn에 정적 HTML·바닐라 JS를 얹었고, DB는 인벤토리와 같은 PostgreSQL(`psycopg`)이다. 운영 화면 실행에는 Node나 빌드 단계가 없다. 화면 예시: [`docs/research/assets/2026-10-30-ops-dashboard.png`](../docs/research/assets/2026-10-30-ops-dashboard.png)

Windows PowerShell 또는 Git Bash에서 **저장소 루트**를 기준으로 실행한다. Docker Desktop이 실행 중이어야 한다. `python`과 `docker compose`가 설치되어 있어야 하고, 처음에는 `pip install -r platform_demo/requirements.txt`로 Python 의존성을 설치한다. 실행 명령은 `src/docker-compose.yml`의 로컬 PostgreSQL 접속 정보를 프로세스 내부에서 읽는다. 접속 문자열이나 비밀번호를 명령줄에 적지 않는다.

```bash
cd src
docker compose up -d --wait postgres
pip install -r platform_demo/requirements.txt  # 처음 한 번
python -m ap_eye.ops.local create-user admin admin  # 계정이 없을 때만; 비밀번호는 화면에 표시되지 않는 터미널 입력 (10자 이상)
python -m ap_eye.ops.local                          # 운영 화면: http://127.0.0.1:52180
```

마지막 명령이 실행 중인 터미널을 유지하고 브라우저에서 `http://127.0.0.1:52180/traffic`에 접속해 로그인한다. 끌 때는 그 터미널에서 `Ctrl+C`. 포트가 이미 사용 중이면 먼저 기존 서버를 종료한다. `export`는 Git Bash 같은 POSIX 셸의 환경변수 설정 명령이라 Windows PowerShell에서는 동작하지 않는다. 이 로컬 실행기는 `export`가 필요 없다. 다른 DB에 연결할 때만 `AP_EYE_DATABASE_URL`을 따로 설정하고 `python -m ap_eye.ops`를 사용한다(그 전에 대상 DB를 반드시 확인할 것). 기본 계정은 없다.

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
- 트래픽 분석은 마지막으로 반영한 최대 5000건의 입력 배치를 사용한다. API 경로를 명세와 대조하고, 경로의 객체 자리 하나를 ID로 추출한다(불명확하면 null). 요청자는 가명 해시로 보관하고 비로그인 요청은 사용자별 분석에서 제외한다. 요청·응답 본문·헤더·쿼리는 분석 입력으로 저장하지 않는다. 명세 경로가 바뀌면 로그를 다시 반영해야 한다. 공통 300초 창에서 `recent_requests`는 요청 수, `recent_errors`는 HTTP **400~599** 응답 수를 관측 전용으로 보여준다. 별도 고정 지표 `error_ratio`는 **403·404** 응답의 비율이므로 `recent_errors / recent_requests`와 뜻이 다르다
- 트래픽 규칙(`/analyzers`)에서 관리자는 규칙마다 기본 300초 창(설정 가능)·별도 시간 창(1~86400초)·최근 N건(1~5000건, 1건은 단일 요청)을 선택해 고정 숫자 조건을 편집하고 로그 선택 없이 적용한다. 평가 시점은 기본 구간의 끝이며 요청마다 실시간 실행하는 기능은 아니다. 출고 기본값은 관측 변수 3개와 미보정 규칙 1개(`denied_multi_object_403`: 같은 사용자·API의 300초 안에 HTTP 403을 받은 서로 다른 객체 ID 5개 이상)다. 임계값은 보정되지 않은 고정값이며 403은 인가 판정이 아닌 트래픽 근거다. 서버는 설정 구조와 현재 적용본 버전을 검사하고 새 규칙 버전·감사 이력을 저장한다. analyst·viewer는 조회만 한다. 수동 `/api/analyzers/replay`도 평소 기준 선택 없이 현재 입력의 관측값을 평가하며, 자료가 불충분하면 정상으로 확정하지 않는다. 규칙 적용만으로 능동 검사를 시작하지 않는다
- 규칙 편집(#108): 관리자는 이름·설명·사용/알림 여부와 조건(요청 수·상태 코드 등 지표를 고정 숫자와 비교), 규칙별 평가 범위를 편집하고, AND/OR 묶음과 계산 지표를 구성할 수 있다. 평소 기준 선택·보정, 백분위, 변수별 관측 기간 UI는 없다. 출고 기본 경보 규칙은 `denied_multi_object_403` 하나뿐이며(꺼진 후보 `path_query_object_conflict`는 `analyzers/README.md` 참고, 출고 기본값에 없음) 새 규칙은 꺼진 상태로 추가한다. 서버는 설정 검증과 적용본 revision 일치를 요구하고, 잘못된 설정·권한 없는 저장은 거부한다. 변경 요약과 적용 확인을 거쳐 새 규칙 레코드·감사 이력을 남긴다. 설정 변경은 파일 `analyzers/rules.json`을 수정하지 않고, 관측값과 이상 징후를 BOLA 확정으로 표시하지 않는다
- 규칙 백업 관리(`/analyzers/backups`): 전역 메뉴가 아닌 트래픽 규칙(`/analyzers`) 화면 안의 관리자 전용 링크로 진입한다. 관리자만 현재 **적용된** 규칙 설정을 시점별로 PostgreSQL에 보관하고 `rules_YYYY-MM-DD_HHMMSS_<식별자>.json` 파일로 내려받을 수 있다. 파일명의 날짜·시각은 한국 시간이며 같은 초의 백업도 서로 다른 파일명으로 저장된다. 백업 화면은 `백업 하기`(현재 적용본을 DB에 저장)와 `백업 불러오기`(서버 보관 목록·내 파일)로 나뉜다. 목록에서 `백업 불러오기` 또는 `파일 다운로드`를 누를 수 있고, 내 파일은 `파일 선택하기` 또는 드래그 앤 드롭으로 지정한다. 불러오기 전에 선택한 백업명을 경고 카드에서 다시 확인하고 확인·취소를 선택한다. 로컬 백업 파일(최대 1MB)도 같은 경고와 서버 설정 검증을 거쳐 임시 규칙으로 불러온다. 규칙 화면 상단에 불러온 파일명과 현재 적용본과의 변경 여부를 표시한다. 불러오기는 현재 적용본을 즉시 덮어쓰지 않으며, 트래픽 규칙 화면에서 변경 요약을 확인하고 revision 보호된 ‘규칙 적용’의 경고를 확정해야 적용된다. 가져오는 동안 적용본이 바뀌면 초안을 버리고 재선택을 요청한다. 백업은 규칙 설정만 포함하며 로그·검증 결과·DB 전체의 백업은 아니다
- 트래픽 분석(`/traffic`)은 요청 추이, 수동 반영/설정된 자동 수집의 구간 평가 결과·근거·조치 상태를 조회한다. API·결과별로 거를 수 있다. 명세·로그 입력은 인벤토리로, 규칙 설정은 트래픽 규칙으로 모았다. 수동 재생은 API에서 별도로 수행할 수 있다. 자동 수집이 실행 중이 아니면 화면에 이를 명시한다. 대시보드도 수동 검증 건수를 실시간 알림으로 표시하지 않는다
### 수집 구간 평가 저장 형식 (#97)

로컬 로그의 최근 5,000줄·2MB 제한으로 첫 구간이 잘리면 그 구간의 기존 결과와 조치 상태를 보존한다. 같은 출처의 이전 입력과 현재 입력을 요청별 건수까지 비교해 누락된 근거가 있는 구간의 경계를 유지한다. 경계 이후 온전히 남은 구간은 규칙 변경 또는 같은 구간에 요청 추가 시 재평가할 수 있다. 이 보존 경계는 수집 완료를 증명하는 워터마크가 아니다.


게이트웨이 로그를 **수동으로 반영할 때** 사용자·API별 완료 시각 구간을 평가해 `ops_records(kind='analysis')`에 저장한다. 수동 재생 API(`/api/analyzers/replay`)의 `payload.origin='manual_replay'`, 수동 반영의 `import_window`, 자동 수집의 `auto_window`를 구분한다. 평가 payload에는 `environment`, `source_name`, `source_id`, `api_id`, `actor`, `start`, `duration_seconds`, `batch_id`, `result`, `state`, `revised`, `rules_revision`, `rules_digest`, `input_digest`가 있다. `result`에는 평가 상태·알림·이유·관측값·고정 숫자 조건의 일치 근거가 포함된다. 기준 미설정·불완전한 관측을 무근거 정상으로 표시하지 않는다. 완료된 시각만으로 로그 완전성을 증명할 수 없어 경보가 없는 자동/수동 수집 구간은 `insufficient_data`로 유보한다. 이상 징후는 BOLA 판정이 아니다.

구간 ID는 환경·서버가 정한 출처 ID·API·가명 사용자·시작 시각·구간 길이에서 정해진다. 로컬 파일 반영은 파일 식별자로 출처를 구분하고, 웹에서 붙여 넣은 로그는 내용이 같은 재반영만 같은 출처로 본다. 이 PR의 구간 평가 레코드는 새 입력·규칙으로 재평가되면 최신 상태를 덮어쓴다. 과거 결과의 불변 이력과 LLM 설명의 평가 버전 연결은 후속 #139 범위이며, 이 PR에서 해결했다고 간주하지 않는다. `GET /api/operations`는 실제 출처와 시험 출처를 분리해 조회한다. 분석용 저장 이벤트에는 원본 헤더·본문·쿼리나 인증 원문을 넣지 않는다.

### 게이트웨이 자동 수집 (#117, #97 PR 기반)

기본값은 **꺼짐**이다. 운영자가 신뢰하는 실제 게이트웨이의 기존 로그 파일을 설정한 뒤 `AP_EYE_AUTO_INGEST=1`, `AP_EYE_GATEWAY_LOG=<실제 절대 경로>`, `AP_EYE_TRAFFIC_SOURCE=<표시 이름>`을 서버 프로세스 환경에 전달해 기존 개발 서버(`python -m ap_eye.ops.local`)를 재시작한다. 내장 `test-api` 데모 로그 경로는 운영 입력으로 거부한다. 서버 로그인 계정과 DB는 기존 것을 사용한다. 시험 출처는 별도 `_test` DB에서만 허용하며 운영 DB로 옮기지 않는다. 자동 수집을 끄려면 `AP_EYE_AUTO_INGEST`를 제거한 뒤 서버를 재시작한다. 설정하지 않은 상태로 화면만 새로고침해도 수집·평가는 시작되지 않는다.

응답 소유자(#233): `AP_EYE_OWNERSHIP=<소유자 설정 JSON 경로>`를 함께 주면 수동 가져오기와 자동 수집 모두 저장 이벤트에 응답 소유자(가명)와 "남의 소유 객체" 표시를 넣는다. 1차 선별을 `AP_EYE_FIRST_STAGE=semif`로 띄우면 남의 객체를 읽은 창이 기준이 부족해도 의심으로 올라간다. 설정 파일은 서버가 뜰 때 한 번만 읽으므로, 바꾸면 서버를 다시 띄운다. VulnShop 예: `src/examples/ownership-vulnshop.json`. 형식과 동작은 [`docs/research/2026-11-15-api-request-features/README.md`](../docs/research/2026-11-15-api-request-features/README.md) 11절.

워커는 응답 요청 경로 밖에서 로그의 **완전한 새 줄만** 읽고, 정규화한 최대 5,000개 이벤트와 커서(파일 경로 해시·파일 세대·바이트 위치·마지막 256바이트 확인값)를 같은 트랜잭션에 저장한다. 한 번 읽은 요청이 보존 한도를 넘어도 그 읽기 안의 전체 요청을 처리한 뒤 최근 5,000건만 보존하며, 잘려 나간 구간은 완전하다고 간주하지 않는다. 화면의 받은 로그·해석 성공·해석 실패는 커서의 누적 건수이고 ‘보존된 분석용 입력’은 현재 스냅샷의 건수다. 출처 표시 이름을 바꿔도 같은 파일이면 처음부터 재수집하지 않는다. 여러 번 읽어도 같은 출처·구간의 분석 ID/조치 상태를 유지하고, 자동 평가 결과는 `analysis.payload.origin='auto_window'`로 구분한다. `GET /api/traffic/ingest-status` 및 `GET /api/operations`의 `ingest`에 `waiting`/`running`/`stalled`/`error`/`gap`/`stopped`와 누적 줄 수·최근 요청 시각을 표시한다. 화면과 API 조회는 읽기 전용이다. 원본 인증 헤더·본문은 평가 스냅샷에 저장하지 않는다. 자동 수집은 등록된 명세와 일치하는 경로만 템플릿 API로 보관하고 경로 변수의 실제 값은 출처별 해시로 가명화한다. 명세에 없는 경로는 비밀이 어느 세그먼트에 있을지 알 수 없으므로 `/unmapped`로 묶으며, 이 상태에서는 해당 API의 상세 인벤토리·객체별 규칙 평가가 불가능하다. 가명 해시는 원문을 평문 저장하지 않기 위한 것으로, 추측 가능한 짧은 식별자의 기밀성을 보장하지 않는다. 명세에 등록한 고정 경로 자체에도 비밀을 적지 않아야 하며, 기존 수동 반영(#97)의 보존 경로는 별도 점검이 필요하다.

로그 회전·잘림·같은 파일을 덮어쓴 변경·형식 오류는 `gap`으로 멈춘다. 관리자만 출처 원본과 누락 요청을 조사한 뒤 `GET /api/traffic/ingest-status`의 `recovery_token`을 사용해 `POST /api/traffic/ingest-recover`에 `{"recovery_token":"<최근 조회 값>","acknowledge_lost_requests":true}`를 보낼 수 있다. 복구는 누락을 메우지 않는다. 확인한 현재 파일의 **끝에서 새 출처 세대**로 재개하고, 이전 기준·결과를 새 세대에 이어 쓰지 않으며 이후 완전한 구간부터 평가한다. 파일이 조회 후 변경됐거나 마지막 줄이 불완전하면 409이므로 다시 확인한다. 관리자 복구를 감사 로그에 남긴다. 워커가 멈춘 뒤에는 서버·수집원 설정을 확인해 재시작한다. 자동 복구나 임의 커서 초기화는 하지 않는다.

수집기는 게이트웨이가 유실 없이 썼다는 외부 완전성 증명(watermark)을 받지 못한다. 벽시계상 닫힌 구간이라도 `alert=false`는 `insufficient_data`로 유보한다. 비경보 구간을 정상 트래픽으로 확정할 수 없다. 불완전한 줄은 커서를 넘기지 않고, 형식 오류/회전으로 누락된 구간은 평가를 중단한다. **양성 이상 징후도 누락 없는 전체 트래픽이라는 증거가 아니며 BOLA 확정 판정이 아니다.** 실제 운영 정확도·오경보율은 아직 측정하지 않았다. 저장 이벤트의 수명은 최신 스냅샷에서 최대 5,000건으로 제한하지만, 평가 결과와 인벤토리 자체의 별도 보존 정책은 정의되지 않았다.

자동 수집은 성공적으로 읽은 **새 완전한 줄이 있을 때** `traffic`과 `ingest_cursor`의 최대 5,000건 이벤트 스냅샷을 같은 트랜잭션에서 다시 쓴다. 새 줄이 없는 idle 틱에는 `traffic`을 갱신하지 않지만 `ingest_cursor`의 이벤트 포함 JSONB를 heartbeat와 함께 다시 쓰고 기존 구간을 재평가한다. 처리 완료 후 기본 2초를 기다리므로 동시 소스 수·로그 크기·DB 부하에 따라 실제 틱 간격은 더 길 수 있다. 분리된 로컬 `_test` DB의 단일 출처·단일 API/사용자·기준 없음 합성 입력을 30회 반복한 시험에서, 5,000건 보존 시 idle p95 392ms(커서만 30회 갱신), 틱마다 1건 추가 시 p95 331ms(두 레코드 각 30회 갱신)였다. 시험의 PostgreSQL `pg_column_size(payload)`는 마지막 틱에서 커서/트래픽 각각 약 367KB였다. 이는 [측정 조건·전체 결과](../docs/research/2026-11-06-auto-ingest-benchmark.md)의 **로컬 fixture 값**이며 운영 처리량, 다중 출처, 누적 장기 부하 또는 허용 SLA가 검증됐다는 뜻이 아니다. WAL 수치는 클러스터 공유 집계라 이 worker 단독 비용으로 귀속할 수 없다.

과거 [동일 경로 검증](../docs/research/2026-11-06-auto-ingest-e2e.md)은 변경 이전의 정상 기준 기반 시험 기록이다. #141에서 API가 제거되었으므로 현재 명령의 통과 근거로 재사용하지 않는다. 업데이트된 opt-in 실행기는 별도로 검증한다.

- 능동 검사는 admin만 설정 JSON 미리보기와 별도 승인 후 실행한다. #54의 공통 경계를 사용하며 운영 화면에서는 로컬 GET 최대 200회·60초로 제한한다. 인증값은 서버 프로세스의 `AP_EYE_TARGET_` 접두사 환경변수로만 전달한다. 기존 CLI 예제의 인증 환경변수 이름은 운영 화면용으로 변경해야 한다. 미리보기는 10분 유효하고 한 번만 실행할 수 있다. 페이지 조회·새로고침·이상 알림은 검사를 시작하지 않는다
- 분석·검사 결과와 조치 상태, 입력 반영, 규칙 변경, 검사 시작·완료·실패를 DB와 감사 이력에 남긴다. 결과의 조치 상태는 analyst·admin이 변경한다. 대시보드 건수는 최근 50회 실행 기준이며 입력·실행이 없으면 미실행으로 표시한다
- 대시보드의 API 트래픽 그래프는 설정한 실제 로그만 읽어 15초마다 갱신한다. 출처와 실제 여부를 확인해 반영한 로그로 전환할 수도 있다. 과거 출처 미확인 입력과 그 분석 결과는 삭제하지 않고 운영 집계에서 제외한다. 실제 입력이 없으면 트래픽 미연결로 표시한다. 시간별 요청량·4xx/5xx, API별 상위 10개 요청량과 구간별 수치를 보여준다. 비로그인 요청도 포함하며, 범위는 최근 관측 시각 기준 1/6/24시간 또는 읽은 로그 전체다. 최대 5000줄·2MB 범위이며 자료가 없는 구간은 0건으로 만들지 않는다. 그래프 조회는 DB 반영·분석·능동 검사를 실행하지 않는다
- LLM 상세 분석(#99): 트래픽 분석 결과 행의 `LLM 상세 분석` 버튼(analyst 이상)이 `POST /api/results/{id}/explain`을 호출한다. 서버가 저장된 평가 결과를 모델 연결부(`ap_eye.model.analyze_anomaly`)에 `analysis_id`와 함께 넘기고, 결과를 `ops_records(kind='explanation', id='explain-<분석 ID>')`에 저장한다. 같은 분석을 다시 요청하면 덮어쓴다. 화면은 상태(`ok`, `unavailable`, `error`, `skipped`)와 `error_code`를 그대로 보여주며, 모델이 꺼져 있어도 분석 결과와 검사는 영향받지 않는다. 설명은 BOLA 판정이 아니다. 자동 호출은 없고 사람이 누를 때만 모델에 요약값이 전달된다. 동시에 한 건만 실행한다(409)
- 운영 화면에는 실제 조직 ML 분석기·Akto·ARTEX가 연결되지 않았으며 미연결로 표시한다. LLM은 위 수동 상세 분석만 연결됐다. 기존 합성 모의 분석기를 실제 분석기로 사용하지 않는다. 실환경 탐지율·오경보율은 미측정이다
- FastAPI의 자동 문서(`/docs`, `/openapi.json`)는 로그인 없이 API 목록을 보여주므로 껐다
- 127.0.0.1에서만 열고 HTTPS가 아니다. 다른 PC에서 접속하려면 TLS를 앞에 두는 일이 먼저다
- 이전 프로젝트와 다른 점: 외부 CDN·폰트를 쓰지 않는다(데이터를 밖으로 보내지 않는 조직에서도 화면이 뜨게). Jinja2 서버 렌더링과 Tailwind는 아직 안 쓴다

## ScopeWeaver 버전 고정과 네트워크 격리 (#105)

[`scopeweaver_lab/`](scopeweaver_lab/README.md)은 ScopeWeaver v0.9.0의 실행 파일과
커밋 `a89795a98f9817d9ee50fdb152230ecac397a523`, Python/PostgreSQL/Memos 이미지 digest를
고정한 임시 로컬 연구 환경이다. Worker는 `network=none`이며 어댑터·DB·모델용 고정 채널만
사용한다. 대상 쿠키는 AP-EYE 실행 경계 측에 보관하고, 대상 loopback 제한을 유지한다.

```powershell
# src/에서 실행. 새 출력 경로를 사용한다. Windows WSL 엔진은 --docker-wsl 추가.
python -B -m scopeweaver_lab.lab check --output .runtime/issue105-run1 --approve-local
```

실제 ScopeWeaver HTTP/Bash/Python/기록 프록시 경로를 검사하고, #104 어댑터를 통한 Memos
GET 10회의 근거를 #103 결과와 비교한다. 종료 시 이 실행이 만든 컨테이너·볼륨만 정리한다.
DB는 제한 역할과 loopback SCRAM 인증을 사용한다. 모델 채널은 `not_prepared` probe이며,
실제 LLM Worker 도구 선택·호출은 #106에서 검증한다.

[설치·시작·종료 안내](scopeweaver_lab/README.md),
[통신 경로](../arch/2026-11-02-scopeweaver-isolation.md),
[검증 기록](../docs/target-connection/2026-11-02-scopeweaver-issue105/README.md).

## 로컬 모델의 Worker GET 도구 통합 (#106)

#105의 기본 모델 미준비 검사는 유지한다. 실제 Worker 검증은 별도의
[`worker_lab`](scopeweaver_lab/WORKER.md) 실행 경로를 사용한다. Qwen3-4B-Instruct-2507
Q4_K_M 가중치와 llama.cpp CPU 서버를 SHA-256/digest로 고정하고, 같은 모델 전용 채널에서
ScopeWeaver의 OpenAI 호환 프로토콜로 연결한다. 외부 OpenAI 서비스나 API 키를 사용하지 않는다.

```powershell
# src/에서 실행. 먼저 WORKER.md의 고정 이미지 준비 절차를 따른다.
python -B -m scopeweaver_lab.model --docker-wsl
python -B -m scopeweaver_lab.worker_lab check --docker-wsl --output .runtime/issue106-run1 --approve-local
```

`ap_eye_get_read` 하나를 `agents=["worker"], enabled=true, deferred=false`로 등록한다.
모델 입력은 승인된 `api_key, object_id, account` 세 값이다. 대상 인증과 승인·한도는 #104에
남는다. 검증기는 수동 HTTP 시험 2회와 실제 Worker GET 2회를 구분하고, tool-call/result ID,
어댑터 실행/요청 ID, 대상 수신 기록, 반환된 공통 근거를 대조한다. 미승인·범위·한도·장애의
추가 대상 요청은 0회여야 한다. Worker와 모델을 중지한 뒤 기존 `scan_target`의 10건을
#103 근거와 비교한다. 합계는 대상 GET 14회다. 새 판정 규칙이나 탐지 성능 평가는 포함하지 않는다.

[모델 준비·재현·제약](scopeweaver_lab/WORKER.md),
[통합 검증 기록](../docs/research/2026-11-02-worker-get-issue106/README.md).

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

### 통합 실행 (#100)

같은 Memos 사례로 수집 → 구간 평가 → LLM 상세 분석 → 승인 읽기 검사 → 운영 화면까지 한 번에 확인한다. 필요한 것: Docker Desktop 실행, 이미지 `neosmemo/memos:0.9.0`·`nginx:1.31.5-alpine`·`postgres:17-alpine`(`docker pull`로 미리 받기), `pip install -r platform_demo/requirements.txt`, Chrome과 Playwright, Ollama와 `ollama pull exaone3.5:2.4b`. 11434 포트에 Ollama가 이미 떠 있으면 "모델 사용 불가" 확인을 건너뛴다.

```powershell
# 저장소 루트에서
python -B docs/integration/2026-11-06-e2e/run_check.py
```

약 2분 뒤 `All checks passed`가 나오면 성공이다. 새 컨테이너·DB·계정을 만들고 끝나면 지운다. 결과는 `docs/integration/2026-11-06-e2e/evidence/`(`validation.json`, 화면 캡처 6장)에 덮어쓴다. 사례·예외 결과 설명은 [11/6 통합 실행 기록](../docs/integration/2026-11-06-e2e/README.md), 시연 순서는 [11/6 시연 자료](../discussion/2026-11-06%20시연%20자료.md)에 있다. 화면을 켜 두고 직접 눌러 보려면 [Memos 지속 테스트 환경](memos-test-target.md)을 쓴다.

## 대상 앱 연결 템플릿

팀 공통 대상으로 연결을 확인하려면 [Memos 지속 테스트 환경](memos-test-target.md)을 사용한다. 전용 포트·테스트 DB·별도 계정을 만들고 화면에 시험 출처를 표시한다. 일반 대상 앱 설정과 운영 트래픽 집계는 아래 템플릿을 따른다.

[로컬 대상 앱 연결](target-gateway.md)에 upstream·API 접두사·게이트웨이 포트를 설정하는 방법을 정리했다. 특정 앱과 계정은 포함하지 않으며, 접속 정보와 키는 Git에서 제외되는 `.runtime/target-gateway/gateway.env`에 둔다.
