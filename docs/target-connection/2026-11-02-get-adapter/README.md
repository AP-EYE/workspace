# #104 승인·한도를 유지하는 GET 어댑터

2026-11-02. [#104](https://github.com/AP-EYE/workspace/issues/104)의 로컬 HTTP 어댑터를 구현했다.
기준 develop은 `201f83d`, 선행 #103/PR #110은 `ca4277d`다. 원본의 미추적 작업은 유지하고 별도 작업 트리에서 개발했다.
PR #110은 아직 미병합이므로 이 브랜치는 선행 변경을 포함한다. 형식 합의·팀 승인·병합은 별도다.

## 아키텍처와 역할

**Worker HTTP 도구 → 로컬 어댑터 → 같은 실행의 ScanBoundary → 승인된 대상 API → 공통 계정별 근거**다.
어댑터는 대상 요청·근거만 제공하고 정책 판정과 화면 갱신은 기존 소비자에게 맡긴다. LLM이 실행 승인을 만들거나
관측 알림이 검사를 자동 실행하는 기능은 없다. 설정된 계정 신원·접근 정책은 기존처럼 운영자 입력을 신뢰한다.

- [목표 아키텍처](../../../arch/architecture.md)의 독립 실행 경계·교체 가능한 스캐너·근거/판정 분리를 따른다.
- [10/30 결정](https://github.com/AP-EYE/workspace/blob/201f83dfa88a18c64b003a62180b9eec49f9be61/discussion/2026-10-30%20회의록.md)과
  [10/31 태스크 공지](https://ap-eye.slack.com/archives/C0C5620LW0H/p1793376110605259)의 승인 후 읽기 검사에 한정한다.
  Akto·범용 식별자 자동 발견·새 판정 규칙·전체 운영 화면은 추가하지 않는다.
- [#107 연결 계약](https://github.com/AP-EYE/workspace/blob/b660b8e0d499a50a3f99bd7c3d223a59dfa4c8bd/arch/2026-10-31-integration-contract.md)
  5·6절의 5개 근거 필드와 요청/응답 ID 구분, 실패와 대상 403 구분을 유지한다.

## 승인 주체와 호출자 연결

`ApprovedReadRun(config, approved=True, caller_token=..., environ=..., llm_used=...)`은 **신뢰된 제어기 전용 Python API**다.
실행 생성 시 기존 `ScanBoundary`가 승인과 인증 환경변수를 검사한다. HTTP에는 생성·승인·설정 변경·재시작·종료 API가 없다.
도구 입력의 `approved`, `run_id`는 허용하지 않는다. 서버 인스턴스 하나는 하나의 실행만 제공한다.

제어기는 승인할 때마다 `secrets.token_urlsafe(32)`로 새 토큰을 만들고 서버와 신뢰된 HTTP 실행기에만 전달한다.
서버는 그 실행의 토큰 digest를 대조한다. 토큰 발급·갱신 책임은 제어기에 있으며 자동 재시작에 이전 토큰을 재사용하지 않는다.
대상 쿠키와 이 토큰은 별개다. 대상 쿠키는 AP-EYE 환경변수에서만 읽고, 어댑터 토큰은 대상에 전달하지 않는다.
모델에는 3개 선택 필드만 제공하고, 토큰은 도구의 서버 측 고정 헤더에 넣는다. URL·프롬프트·모델 스키마·로그에 넣지 않는다.

PR #102의 [`operations.py`](https://github.com/AP-EYE/workspace/blob/214da59f397fba7a93b556907a97ad728185cacc/src/ap_eye/ops/operations.py)는
admin 권한 확인 → 미리보기 설정 저장 → 같은 사용자의 plan 조회 → 승인 plan 1회 소비 → 실행 순서다.
후속 연결은 이 권한·소유자 검사와 단일 실행 lock을 유지한 상태에서 서버가 가져온 설정으로 `ApprovedReadRun`을 만든다.
웹 요청 본문의 `approved`만 어댑터에 넘기거나 도구가 `plan_id`로 승인을 조회하게 하지 않는다.
화면에서는 `AP_EYE_TARGET_` 인증 참조·200회/60초 제한도 유지해야 한다. 이번 CLI는 같은 숫자 상한을 적용하되,
신뢰된 로컬 파일의 기존 `AP_EYE_MEMOS_*` 인증 참조도 지원한다. **PR #102 코드를 병합하거나 실제 UI에 연결한 것은 아니다.**

## 고정 HTTP 계약 v1

`POST http://127.0.0.1:<port>/v1/read`, JSON 4 KiB 이하, `Content-Type: application/json`, 실행 토큰 헤더가 필요하다.
공개 호스트 바인딩 옵션은 없다. 다른 Host·브라우저 Origin, 중복 인증/길이 헤더, chunked/압축 전송은 거부한다.

```json
{"api_key":"detail","object_id":6,"account":"bob"}
```

정확히 3개 필드만 허용한다. API·계정은 문자열, 객체 ID는 문자열/정수이며 불리언·실수는 거부한다.
중복 JSON 키와 알 수 없는 필드도 거부한다. 승인된 API·객체·계정만 고르고 메서드는 대상 GET으로 고정된다.
API와 객체가 유효하더라도 그 객체에 승인되지 않은 계정이면 경계에서 거부한다.

성공 응답의 **형식 예시**는 다음과 같다. 이번 #104 검증은 합성 loopback API를 사용했으며 아래 예시를 새 Memos 실측으로 제시하지 않는다.

```json
{
  "execution": {"evidence_version":1,"scanner":"get_adapter","adapter_version":"1","llm_used":null},
  "run": {"status":"running","stop_reason":null,"requests_sent":1},
  "context": {"api_key":"detail","api_id":"GET /api/memo/{id}","record_id":6},
  "evidence": {"account":"bob","status":200,"record_id":6,"owner":"2","error":null},
  "error": null
}
```

`context.record_id`는 승인된 요청 객체, `evidence.record_id`는 실제 응답에서 확인한 객체이며 반환 ID 자료형을 유지한다.
`interpret_response`·`serialize_evidence`·`failure_response`를 재사용한다. 응답 본문·헤더·예외 문자열을 공개하지 않는다.
`llm_used`는 호출자를 관리하는 제어기만 설정한다. 알 수 없으면 `null`; 이 검증의 직접 HTTP 호출은 `false`다.
어댑터가 LLM을 직접 호출하지 않는다는 이유만으로 실제 Worker 실행 전체를 `false`라고 기록하지 않는다.
이 출처 필드나 근거 생성 자체가 외부 모델 전송을 승인하지는 않는다. 모델 제공자·전송 범위와 실행 환경의 승인은
후속 제어기가 별도로 확인해야 하며, 이번 구현·검증에서는 어떤 모델도 호출하지 않았다.

| 상황 | 어댑터 HTTP | 공개 결과 |
|---|---|---|
| 대상 200/403/404/리다이렉트/전송·매핑 오류 | 200 | 실제 관측 상태와 기존 `evidence.error`. 200 자체는 검사 성공/정상 판정이 아님 |
| 잘못된 인증 | 401 | 고정 `unauthorized`, 근거 없음 |
| 잘못된 입력/알 수 없는 필드 | 400 | 고정 `invalid_request`, 근거 없음 |
| 설정에 없는 계정 | 403 | `account_not_approved`, `evidence=null`; 신원을 추정해 만들지 않음 |
| 경계의 API·객체·계정 거부 | 403 | `guard_*`, 대상 상태·객체·소유자 `null` |
| 한도·만료·중단·종료 | 409 | 한도는 `guard_*`, 나머지는 `adapter_unavailable`, 대상 상태 `null` |
| 예상하지 못한 어댑터 내부 오류 | 503 | `adapter_invalid_response`, 실행 실패. 원래 예외 메시지 제외 |

인증/HTTP 형식 검사는 실행 정보도 반환하지 않는다. 인증된 선택 오류는 공개 실행 상태만 함께 반환할 수 있다.
경로/메서드가 다르면 404/405이며 대상 전송은 없다. 어댑터 자체에 연결하지 못한 경우는 응답이 없으므로,
후속 호출부가 #103의 `adapter_transport_error/timeout/unavailable`로 기록해야 한다. 이를 대상 403으로 바꾸지 않는다.

## 실행 수명과 자원

모든 도구 호출은 같은 `ScanBoundary`를 쓴다. 네트워크 전송은 오직 `ScanBoundary.read()`로 하며 기존 승인 범위·GET·리다이렉트 차단·
요청 수·응답 크기·시간 제한을 그대로 적용한다. 추가한 경계 API는 고정 `ScopeDenied.reason`과 같은 마감 시간의 읽기 전용 조회뿐이다.
재시도·동시 호출·대상 통신 실패·클라이언트 연결 끊김은 새 경계를 만들거나 요청 수를 돌려주지 않는다.

- `running`: 호출을 받는다. 모든 호출의 마감 시간은 실행 생성 때 정해진 하나다.
- `finish()`는 새 호출을 막고 `stopping`으로 둔 뒤 허용한 요청이 끝나면 `completed`가 된다. 대기 중 마감 시간이 지나면 `failed`다.
- `cancel()`/`fail()`은 즉시 새 호출을 막고 `failed`로 기록한다. 이미 허용한 1개 요청은 기존 경계의 제한 안에서 종료되기를 기다린다.
  이 메서드가 반환한 뒤에는 진행 중인 대상 요청도 없다. 이미 보낸 GET을 철회했다고 표현하지 않는다.
- `completed/failed`는 재시작할 수 없다. 새로운 설정·예산은 제어기의 새로운 승인과 새 토큰으로 별도 실행을 만들어야 한다.
- `completed`는 제어기가 실행을 끝냈다는 뜻이며 모든 사례 검사/정상/BOLA를 보장하지 않는다. 판정과 근거 완성도는 별도 소비자가 확인한다.
- `LocalReadAdapter` 컨텍스트 종료는 실행 취소·리스너 종료·HTTP 스레드 join을 수행한다. `finish()`만 호출했으면 컨텍스트도 닫는다.

실행 상태와 `stop_reason`은 이 로컬 어댑터의 제안 계약이다. #102의 저장 상태에 연결할 때 `stopping`은 진행 중으로 표시하고
`cancelled/time_budget_exceeded/request_budget_exceeded/adapter_error` 등 실패 사유를 보존해야 한다. 실제 저장·화면 연결은 후속 통합이다.

CLI는 [src/README](../../../src/README.md)의 명령으로 실행한다. `--approve` 없이는 열리지 않고 200회/60초를 넘는 설정은 거부한다.
토큰과 대상 인증값이 없는 경우 고정된 시작 오류만 출력한다. 완료 신호를 받는 HTTP API는 없으므로 CLI는 마감/한도 또는 Ctrl+C로 닫힌다.
실행 실패는 종료 코드 3, 취소는 130, 시작 오류는 2다. Python 제어기의 명시적 정상 완료는 `finish()`와 컨텍스트 종료로 처리한다.

## 검증

`src/`에서 `python -B -m unittest -v ap_eye.tests.test_get_adapter ap_eye.tests.test_evidence ap_eye.tests.test_configured_scan ap_eye.tests.test_verdict`:
**65개 통과**, 그중 신규 어댑터 테스트 **24개**다. 모의 전송 성공 횟수 대신 실제 로컬 HTTP 대상의 수신 목록을 확인한다.

| 반례 | 확인한 대상 수신 |
|---|---|
| 승인/인증 누락, 임의 실행 ID·승인·URL·헤더·메서드·예산 입력 | 0회 |
| 미승인 API·객체·계정, 쓰기 제어 메서드, 다른 Host/Origin, 중복/잘못된 JSON·HTTP 헤더 | 0회 |
| 2회 예산에 동시 호출 8개 | GET 2회, 나머지 6개 거부; 후속 재시도 3개 추가 0회 |
| 한 번 호출한 뒤 최초 마감 시간 경과 | 최초 GET 1회, 이후 0회 |
| 응답 중 만료, 완료 요청과 만료가 겹침 | 최초 GET 1회, 이후 0회; 실행 실패 유지 |
| 느린 요청 1개 진행 중 중단 + 대기 호출 | 최초 GET 1회, 대기/후속 전송 0회 |
| 종료·실패·취소된 실행 | 이후 0회, 같은 실행 재시작 안 됨 |
| 대상 통신 실패 2회 / 클라이언트 연결 끊김 후 재시도 | 예산 2회 소비, 그 뒤 추가 0회 |
| 서로 다른 계정 선택 | 대상 GET 2회, 각 승인된 인증값 사용. 어댑터 토큰은 대상에 전달하지 않음 |

실제 대상 403/404, 리다이렉트, JSON/객체/소유자 해석 실패를 구분하고 공개 근거의 자료형·마스킹을 확인했다.
반사된 쿠키·원본 본문·내부 예외는 응답/로그에 없으며, 종료 후 리스너와 서버 스레드도 닫힌다.

`src/platform_demo`의 `npm test`도 종료 코드 0으로 완료했다. 플랫폼 **192개 중 159개 통과, 33개 건너뜀**,
모의 분석기 **10개 통과**, 범위 거부·보고서 마스킹과 대시보드 JS 렌더링/필터/읽기 전용 결과 검사가 통과했다.
건너뛴 PostgreSQL/게이트웨이 검사는 이번 실행으로 검증했다고 표시하지 않는다.
명령·집계·검증한 코드의 Git blob ID는 [validation.json](validation.json)에 기록했다.

## 후속 연결과 한계

- #103/PR #110과 #98/#107 계약 검토·승인이 남아 있다. 새 실행 envelope·`llm_used=null`·중단 상태를 합의해야 한다.
- [ScopeWeaver `a89795a`의 HTTP 실행기](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/customtool.go)는
  고정 URL·메서드·헤더·본문 템플릿을 지원하며 응답을 `{status, body}`로 감싼다. #106은 그 **바깥 status와 안쪽 evidence.status를 구분**해야 한다.
  이 코드는 연결 지점 확인에만 사용했다. 이번에 외부 코드·Worker를 실행하거나 도구를 등록하지 않았다.
- #105는 Worker/기본 도구의 대상 직접 접근 차단, 버전/네트워크 구성을 실제로 검증해야 한다. loopback 리스너만으로 격리가 완성되지 않는다.
- #106은 정적 인증 헤더 주입, 실제 Worker 호출, 판정/보고서 연결, 제어기 종료를 검증해야 한다. LLM 호출 환경 준비를 #95에 의존시키지 않는다.
- 이번 결과는 합성 로컬 API의 실행 경계·출력 계약 검증이다. Memos는 #103에서 검증했지만 이 어댑터 경로로 새로 검증한 것은 아니다.
  실제 트래픽 전체 통합, Worker 도구 선택 품질, 탐지율·오경보율 개선을 주장하지 않는다.
