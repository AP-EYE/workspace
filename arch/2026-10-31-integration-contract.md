# 모듈 연결 계약과 공통 테스트 대상 (#98)

심재훈 작성, 2026-10-31. 상태: **연결 계약 초안, 담당자 검토 반영 중(2026-11-05)**. 양유상·임성빈·곽민경 리뷰를 반영했다.

기준 코드는 `develop`이다. 운영 화면과 지속 Memos 테스트 환경은 [PR #102](https://github.com/AP-EYE/workspace/pull/102)로 11/2에 `develop`에 병합됐다. 아래에서 **현재**는 `develop`에 있는 형식이고, **제안**은 #94~#100에서 구현·합의할 계약이다. 이 문서만으로 자동 분석이나 LLM 연결이 완료되지는 않는다.

## 1. 누가 무엇을 주고받는가

| 연결 | 입력 | 출력과 필수 연결 정보 | 담당·상태 |
|---|---|---|---|
| 게이트웨이 → 수집기 | JSONL의 `time, method, path, status`, 선택 `host, request_id, request.headers, client` | `source, request_id, time, host, method, path, query, status, actor, duration_ms, client_ip, client_ip_kind, user_agent, user_agent_kind, request, response`; 별도 `received, parsed, failed, failures` 집계 | 심재훈, 현재 `collector/gateway.py`. `client_*`·`user_agent*`는 #188 |
| 수집기 → 인벤토리 | 수집 이벤트와 OpenAPI 경로 템플릿 | `api_id, host, method, path, sources, first_seen, last_seen, status`; `spec_only/traffic_only/both` 대조와 변경 이력 | 심재훈, 현재 `inventory/` |
| 수집기 → 분석 입력 | 시각·메서드·경로·가명 요청자·HTTP 상태, 명세 템플릿 | 규칙 분석기에는 이벤트의 `timestamp, api_id, actor, record_id, status`만 전달(`build_event_input`이 나머지를 뺀다). 운영 저장 이벤트에는 공통 피처용 `ip, ip_kind, ua, ua_kind`(다시 해시한 지문과 종류, #234)도 있다. API·요청자별 `normal_starts, observed_start`와 규칙 스냅샷을 별도로 전달 | 임성빈 #97, 운영 화면의 수동 변환만 현재 `develop`(#102)에 있음 |
| 구간 → 규칙 분석기 | `input_kind=http-events-v1`, `api_id, actor, events, normal_starts, observed_start` | `run_replay()`의 `status, alert, reason, signals, observed, normal_request_counts`와 API·요청자·시작 시각·구간 길이 | 임성빈, 분석 함수 현재 구현, 자동 호출·저장은 #97 |
| 규칙 분석 → 저장·화면 | 위 결과와 입력·규칙·정상 기준의 식별 정보 | 3.의 평가 레코드. `alert=true` 의심 구간뿐 아니라 평가 불가도 저장 | 임성빈 #97 → 심재훈 #99, 제안 |
| 의심 구간 → LLM | 평가 ID, 규칙별 관측값·기준값, 의심 사유 | 4.의 설명 레코드. BOLA 판정은 포함하지 않음 | 곽민경 #95 → 심재훈 #99, 제안 |
| 운영자 승인 → 검사 | `TargetConfig`, 서버 측 승인·실행 한도, 인증 환경변수 참조 | 같은 실행의 모든 요청을 `ScanBoundary.read()`로 전송 | 양유상 #94/#104, 현재 설정 기반 `scan_target()` 재사용 |
| 검사 → 근거·판정 | 계정별 응답에서 확인한 객체 ID·소유자와 별도 접근 정책 | `findings[].api_id, api_key, path, record_id, evidence, access_policy, verdict, reason`; `evidence`는 5. 참고 | 양유상 #103, 공통 추출은 `evidence.py`(#103, 병합됨); 판정 사례 검증은 곽민경 #96 |
| 모델 연결부 → 정책 초안 → 검토 화면 → 채택 정책 → 판정 | 코드로 거른 정책 근거(명세·소스 조각, 계정별 검사 근거), 운영자 답 | 초안과 채택 정책은 같은 형식(`arch/access-policy-draft/README.md` 3절)이고 `status`(`draft`, `adopted`)로만 구분. 판정은 채택 정책의 확인된 항목만 읽고 나머지는 보류 | @kkaturi14 #148(설계, PR #149), 검토 화면 @J4EH00N, 제안 |
| 결과 → 운영 화면 | 평가·설명·검사 레코드와 각각의 ID | API·근거·실행 상태·조치 상태를 분리해서 표시 | 심재훈 #99; 수동 평가·검사 조회와 조치 변경은 `develop`(#102, 병합됨)에 있음 |

현재 코드: [수집기](../src/ap_eye/collector/gateway.py), [인벤토리](../src/ap_eye/inventory/store.py), [분석기 계약](../src/ap_eye/analyzers/contract.py), [규칙 평가](../src/ap_eye/analyzers/behavior_rules.py), [검사](../src/ap_eye/scan.py), [판정](../src/ap_eye/verdict/read_bola.py). 운영 연결 코드(#102): [operations.py](../src/ap_eye/ops/operations.py).

## 2. API·요청자·시간을 연결하는 기준

### API

- 기존 `api_id`는 바꾸지 않는다. 단일 대상은 `GET /api/memo/{id}`처럼 메서드와 정규화 경로를 사용한다. 인벤토리 `api_id(method, path, host)`는 호스트를 넘겼을 때 호스트까지 포함한다.
- 운영 화면(#102)의 분석 입력과 현재 스캐너는 호스트 없는 ID를 쓴다. 호스트가 다른 같은 경로를 자동으로 합치지 않는다.
- 제안 평가 레코드는 `target_id`와 `api_id`를 함께 사용한다. 공통 검사 대상의 `target_id`는 `memos-090-local`이다. 인벤토리에 연결할 때는 호스트·메서드·경로를 대조한 `inventory_api_id`를 별도로 둔다. 연결하지 못하면 `null`로 남기고 UI에 연결 불가를 표시한다. #99가 연결을 구현한다.
- 쿼리 값은 분석 입력에 넣지 않는다. 스캐너의 고정 쿼리는 승인 설정의 일부다. 같은 경로라도 검사 목적이 다른 `private-list`, `detail`, `unknown-policy`는 기존 `api_key`로 구분한다.

### 요청자와 객체

- 공통 대상 게이트웨이는 대상 앱용 메타데이터 템플릿(`src/ap_eye/gateway/metadata.js`, #102)을 사용한다. `AP_EYE_LOG_KEY`로 인증 헤더 또는 쿠키의 HMAC 지문을 만들고, 수집기는 인증 헤더 지문을 우선 선택한다. 키나 인증값이 없으면 이 템플릿은 `actor=null`을 남긴다.
- `develop`에는 두 규격이 함께 있다. 내장 게이트웨이(`src/ap_eye/gateway/log.js`)는 HMAC 앞 16자리, 키가 없을 때 `***`를 쓴다. 대상 앱용 템플릿(`metadata.js`)은 앞 24자리·인증값 없을 때 `null`을 쓴다. 두 규격의 출처·기준 구간을 섞지 않으며, 기존 내장 게이트웨이가 새 템플릿으로 바뀌었다고 안내하지 않는다.
- 요청 출처(#188): 두 게이트웨이 모두 `origin.js`로 `client`에 IP·User-Agent의 지문(`ip`, `ua`)과 종류(`ip_kind`, `ua_kind`)만 남긴다. 지문 길이는 각 게이트웨이 규격을 따르고(내장 16자리, 템플릿 24자리), 키가 없거나 UA 헤더가 없으면 두 게이트웨이 모두 빈 문자열 `""`이다(`null`은 쓰지 않는다). 수집기는 `hmac:`으로 시작하지 않는 값과 #188 이전의 IP 원문 문자열을 복사하지 않고 `""`로, 목록에 없는 종류는 `"unknown"`으로 둔다. 모르는 종류 때문에 줄을 실패로 세지 않는다(#190 리뷰).
- 분석용 `actor`는 운영 화면(#102)과 맞춰 수집된 지문 문자열을 UTF-8 SHA-256으로 변환한 소문자 16진수 앞 24자리로 정한다. #97의 공통 변환부에서 한 번만 변환하고 #99는 다시 해시하지 않는다. 아직 이 공통 변환부는 없다.
- 인증값 없음, 마스킹 표식 `***`, 출처가 불명확한 지문을 동일 사용자로 묶지 않는다. 사용자별 평가에서 제외하고 이유·건수를 남긴다. 운영 화면(#102)은 `actor` 없음만 제외하므로 표식 검증은 #97에서 보완한다.
- 지문은 실제 사용자 신원을 증명하지 않는다. 키 변경·세션 쿠키 갱신으로 지문이 바뀔 수 있다. 같은 `source_id` 안에서만 기준 구간을 공유하고 키 교체 시 새 출처 식별자를 사용한다.
- 분석의 가명 `actor`와 검사의 `account/principal`은 별개다. 운영자가 검증한 매핑 없이 이름이 같다는 이유로 연결하지 않는다.
- 객체 자리 하나가 명확한 경로만 `record_id`를 추출한다. 여러 자리이거나 불명확하면 `null`로 남긴다. 목록 GET에서 응답 본문을 읽어 객체 ID를 채우는 기능은 현재 트래픽 경로에 없다.

### 시간과 정상 기준

저장과 API는 시간대가 있는 UTC ISO 8601을 사용하고, 화면만 KST로 바꾼다. 구간은 `[start, end)`이며 기본 길이는 300초다. 정상 기준은 같은 대상·출처·API·요청자의 겹치지 않는 과거 구간 최소 8개를 사람이 지정한다. 화면에 트래픽이 없다는 이유로 정상 구간을 만들지 않는다. 정상 지정자가 잘못된 기준을 넣을 수 있다는 한계도 남는다.

## 3. 평가 레코드: 자동 알림과 수동 재생을 구분한다

**제안 계약 `ap-eye-integration-v1`**이다. #97이 저장 모듈·DB 제약을 구현하고 #99가 조회·조치 흐름을 연결한다. 표 이름과 마이그레이션 위치는 #97 담당자가 결정해 `src/README.md`에 기록한다. 아래 필드 의미를 바꾸려면 먼저 이 문서를 수정한다.

| 필드 | 의미 |
|---|---|
| `id, contract_version` | 저장 ID와 `ap-eye-integration-v1` |
| `environment` | `observed`(실제 관측) 또는 `test`(시험 요청). 시험 요청은 운영 조회에서 빼고, 실제 트래픽으로 바꾸지 않음 |
| `origin` | `manual_replay` 또는 `scheduled_window`. 스케줄러가 없는 실행을 자동 분석으로 표시하지 않음 |
| `target_id, source_id, inventory_api_id` | 대상·출처 식별자와 인벤토리 연결 ID. 인벤토리 연결 전에는 마지막 값만 `null` 허용 |
| `api_id, actor, start, duration_seconds` | 분석 범위. 종료는 시작+길이로 계산 |
| `batch_id` | 수동 입력 배치 참조. 자동 입력에서 없으면 `null`; 대신 `input_digest`와 원본 출처·수집 구간을 보관 |
| `rules_digest, baseline_digest, input_digest` | 사용한 규칙 스냅샷, 사람이 지정한 정상 기준, 평가에 실제 사용한 이벤트의 식별값 |
| `result` | 기존 `run_replay()` 결과 그대로. `status, alert, reason, signals`를 다른 뜻으로 덮어쓰지 않음 |
| `state` | 담당자 조치 상태 `open/reviewing/resolved`. 분석 결과와 별도 |
| `created_at` | 저장 시각 UTC |

같은 `(target_id, source_id, api_id, actor, start, duration_seconds, rules_digest, baseline_digest, input_digest)`의 자동 재평가는 같은 레코드를 반환한다. DB 고유 제약과 동시 호출 테스트로 중복을 막는다. 규칙·정상 기준·입력 내용이 바뀌면 새 평가로 보관한다. 동일 평가를 다시 호출해도 기존 조치 상태를 초기화하지 않는다.

digest는 해당 JSON을 키 순서 정렬, UTF-8, 불필요한 공백 없이 직렬화한 SHA-256 전체 64자리다. 비유한 수는 거부한다. 시각은 먼저 UTC로 통일하고, 정상 시작 목록은 정렬한다. 평가 이벤트는 `timestamp, api_id, actor, record_id, status`를 담은 각각의 정규 JSON 문자열 순으로 정렬하며 중복 이벤트 자체를 제거하지 않는다. 문자열·정수·null ID를 직접 섞어 비교하지 않고 원래 자료형은 보존한다. 규칙은 실제 적용한 전체 스냅샷, 기준은 `normal_starts`와 지정된 구간의 입력을 포함한다. 같은 의미의 순서 변경으로 다른 평가가 생기지 않도록 #97에서 검증한다.

현재 `develop`의 운영 화면(#102)은 `ops_records(kind='analysis')`에 `{result, batch_id, state}`와 `environment`, `source_name`을 저장하며 재생마다 새 ID를 만든다. `real_analyses()`는 확인된 트래픽 배치와 조인하므로 `batch_id=null`인 자동 결과를 그대로 넣으면 화면에서 빠진다. #99는 #97 저장 모듈을 읽는 연결부를 만들고 기존 수동 결과는 `origin=manual_replay`로 호환한다. 새 레코드의 조치 변경도 `analyst` 이상, 서버 권한 검사·감사 이력을 유지한다.

## 4. LLM은 평가를 설명하고 검사 승인을 대신하지 않는다

제안 입력은 `analysis_id`와 허용 목록으로 고른 `signals`의 관측값·기준값, 고정된 의심 사유다. 원본 이벤트·가명 요청자·객체 ID·요청 경로·쿼리·헤더·본문·인증값은 기본 전송 범위에 넣지 않는다. 외부 모델 사용과 전송 범위는 운영자 설정으로 명시한다. #95는 전체 평가 레코드를 그대로 모델에 넘기지 않는다.

제안 출력은 `analysis_id, status, explanation, suggested_checks, error_code, model, model_version, transfer_policy, created_at`이다. `status`는 `ok/unavailable/error/skipped`다. 성공(`ok`) 시 설명은 문자열, 추가 확인 항목은 문자열 목록, `error_code`는 `null`로 한다. `unavailable/error`에서는 `explanation=null, suggested_checks=[]`와 고정 오류 코드를 남긴다. 모델 이름·버전을 알 수 없으면 `unknown`으로 기록한다. 실제 모델·설정·저장 구현은 #95에서 결정한다.

- **`skipped`:** 연결부가 모델을 호출하지 않은 상태다. 모델 장애도, 정상·보류·BOLA 판정도 아니다. `explanation=null, suggested_checks=[]`로 두고, 생략 사유를 `error_code`에 남긴다. 사유는 연결된 1차 평가와 대조할 수 있어야 한다. 호출부(#99)는 1차 평가가 성공하고 의심 알림이 있는 구간만 모델에 넘기고, 연결부의 방어적 `skipped` 처리도 유지한다.
- **`error_code`:** 고정 코드 목록은 모델 연결부가 정해 [`src/README.md`의 "모델 연결부"](../src/README.md)에 기록한다. 이 계약은 그 목록을 참조한다. 화면(#99)은 같은 목록을 쓰고, 목록에 없는 코드도 안전하게 표시해야 한다.
- **`created_at`:** 연결부가 결과를 만든 UTC 시각이다. 저장 시각이 필요하면 저장 메타데이터에 별도 필드로 둬 두 의미를 섞지 않는다.

연결키는 위 평가의 `id`인 `analysis_id` 하나다. 모델 연결 실패·시간 초과는 분석 불가로 표시하고 1차 결과·검사 실행을 막지 않는다. 정상·보류·BOLA를 반환 필드로 받지 않으며, 설명이나 추가 확인 항목이 API 요청을 자동 실행하지 않는다. 검사 설정·승인은 기존 경로를 별도로 거친다.

## 5. 계정별 검사 근거와 상태

`scan_target(config, approved=True, environ=...)`는 `target, findings, authorized_scope, scope_lines, requests_sent, engine` 등을 반환한다. #154 / PR #155에서 configured 생산자는 **evidence v3**로 확장했다. 전체 필드·소비자 API·대표 fixture·시험 결과는 [제품 검사 근거 v3 계약](../docs/research/2026-11-13-policy-contract/product-v3.md)에 있다. [v2 계약과 결과](../docs/research/2026-11-13-policy-contract/product-v2.md)는 보존한다. #149의 정책 생성/채택/변환·새 판정 전체를 구현한 것은 아니다.

- v2 행: 기존 5필드 + typed `visibility`, `extraction`, `observed_at`. ID와 owner의 원래 문자열/정수 타입을 보존한다. 누락·실제 null·잘못된 타입·미설정·마스킹을 구별한다.
- v3는 v2 행에 명시적으로 선택한 `facts`(제한된 값·타입·추출 상태)와 `fields`(존재·타입만)를 추가한다. 공유 대상·테넌트·허용 역할 등은 설정한 JSON pointer로만 수집하며 임의 객체/응답 전문을 저장하지 않는다.
- 실행당 `context` 1개에 당시 계정/principal/역할/tenant/groups와 출처·미검증 상태·운영자 assertion 참조, 대상/revision, API/query와 응답 매핑·버전·한도·object_type/representation을 저장한다. 명시적으로 공개한 쿼리 값은 보존하며 보호 값은 서버 키 기반 HMAC으로 비교한다. 키가 없거나 조건이 다르면 보류한다. [키 설정·교체·소비자 계약](../docs/research/2026-11-13-policy-contract/query-reuse.md)을 따른다. 쿼리 미리보기의 원본 설정은 최대 10분간 서버 메모리에만 두며 재시작 시 미리보기부터 다시 해야 한다. 이미 저장한 근거 비교는 같은 키가 유지되면 재시작 뒤에도 가능하다. 만료된 값 없는 계획 참조는 다음 미리보기에서 정리하며 이전 설정 원본과 검사/감사 이력은 유지한다. 보호 쿼리와 같은 응답 값은 가리되 짧은 값이 주소·ID의 일부와 겹친다는 이유로 해당 메타데이터를 바꾸지 않는다. object_type/representation은 운영자 분류이며 응답 전체 구조의 동일성을 증명하지 않는다.
- `execution`에 실행/승인 참조·서버 승인 요청 수락 시각·관측 구간·추출/실행 버전을 남긴다. 이 시각은 브라우저에서 실제 클릭한 시각을 추정한 값이 아니다. ops의 소비된 승인 plan이 없어도 성공 scan 결과 자체로 당시 문맥을 읽을 수 있다. 원본 비밀값/응답 전문은 추가 저장하지 않는다.
- `assess_reuse`는 주인/독자별 필수 값·타입·계정 속성을 지정하며 문맥/버전이 맞지 않으면 보류한다. 저장된 v2도 읽지만 추가 필드를 추정하지 않는다. 재사용 가능은 과거 시점에 한정하며 정책 판정이 아니다. 현재 상태는 별도 승인 후 새 검사 대상이다. 인증된 신원이 필요한 기본 요청은 운영자 입력이나 assertion 참조만으로 만족되지 않는다.

다음은 **v1 호환 형식**이다. #103(PR #110)이 추출한 기존 `interpret_response`/`serialize_evidence`와 `ApprovedReadRun` 어댑터는 이 형식을 유지하며 `LEGACY_EVIDENCE_VERSION=1`로 표시한다. v1을 최신 설정으로 채워 v2/v3 근거처럼 사용하지 않는다. `read_evidence(..., evidence_version=1)`는 새 정보에 `legacy_uncollected`를 표시하고, 재사용 검사는 이를 보류한다.

```json
{"account":"bob","status":200,"record_id":6,"owner":"2","error":null}
```

`findings[].record_id`는 요청한 객체, `evidence[].record_id`는 응답에서 실제 확인한 객체다. 확인된 ID는 문자열 또는 정수이며, `null`·불리언·실수는 일치하는 ID로 취급하지 않는다. 객체를 확인하지 못한 근거의 `record_id, owner`는 `null`을 허용한다. 응답을 저장할 때 원래 ID 자료형은 보존하고 기존 판정 비교는 `targets.identifier()`로 문자열로 정규화한다. **v1의** 확인된 `owner`는 문자열로 정규화한 응답 소유자다(v2는 원래 타입 보존). 운영자가 별도로 입력한 `access_policy`와 일치해야 기존 판정에 사용한다. 응답 전문이나 인증값은 근거 형식에 추가하지 않는다.

ARTEX 어댑터는 #104/#106(병합됨)에서 같은 근거를 반환하되 경계·승인·한도를 공유한다. 요청마다 경계를 새로 만들지 않는다. `engine`과 어댑터 버전 등 실행 출처는 바깥 실행 기록의 `execution`에 남긴다(#103). ARTEX가 준비되지 않으면 현재 설정 기반 검사로 통합하되 ARTEX 연동 성공으로 표시하지 않는다.

현재 `engine`은 `deterministic evidence check; no LLM was invoked`라는 고정 설명이다. ARTEX 경로는 이 문장을 재사용하지 않고 실제 실행 출처·모델 사용 여부를 별도로 남긴다. 기계 판독용 식별자로 이 설명 문장을 비교하지 않는다.

| 축 | 값·처리 |
|---|---|
| 규칙 평가 | `ok/insufficient_baseline/insufficient_data/disabled`. 평가 불가·비활성은 `alert=null` |
| 플랫폼 분석기 계약 | `ok/unavailable/error`; 자료 부족은 `unavailable`, `anomalous=null`. 내부 규칙 상태·사유를 보존 |
| 검사 실행 | 운영 화면(#102)의 `running/completed/failed`. 실행 실패·미실행을 정상 판정으로 채우지 않음 |
| 계정별 요청 | 대상 HTTP 상태와 `error`를 구분. 어댑터 실패·경계 거부는 대상 403으로 꾸미지 않음 |
| BOLA 판정 | 정상·보류·BOLA. 정책 불명·객체 불일치·해석 실패는 보류 |
| LLM 설명 | `ok/unavailable/error/skipped`; `skipped`는 모델을 호출하지 않았다는 뜻이며 모델 장애나 정상·BOLA 판정이 아님. 검사 판정을 수정하지 않음 |
| 담당자 조치 | `open/reviewing/resolved`; 판정이나 분석 상태와 독립 |

대상 403/404 자체는 취약점도 정상 판정도 확정하지 않는다. **현재 판정기에서는 정책을 확인하고 소유자 계정의 동일 객체 조회가 성공한 뒤 다른 계정이 403/404로 차단되면 정상이다.** 목록에서 객체를 못 찾은 경우는 차단 증거로 간주하지 않고 보류한다. 통신 오류나 경계 거부를 실제 차단 응답과 섞지 않는다.

## 6. 팀 공통 대상과 사례

공통 대상 초안은 **변경하지 않은 Memos 0.9.0의 일회용 로컬 컨테이너**다. 기존 [재현 스크립트](../src/ap_eye/tests/run_memos_integration.py)와 [비밀값 없는 설정](../src/examples/memos-local.json)을 재사용한다. 앱 버전·사례는 고정하되 포트·비밀번호·쿠키는 실행마다 새로 만든다. 준비 단계의 POST와 제품 스캐너의 GET 10회를 구분한다.

| 검사 계정 별칭 | Memos 로그인 이름 | principal | CLI 인증 참조 | 운영 화면에서 쓸 인증 참조 |
|---|---|---|---|---|
| `bob` | `bobby` | `2` | `AP_EYE_MEMOS_BOB_COOKIE` | `AP_EYE_TARGET_MEMOS_BOB_COOKIE` |
| `alice` | `alice` | `1` | `AP_EYE_MEMOS_ALICE_COOKIE` | `AP_EYE_TARGET_MEMOS_ALICE_COOKIE` |

이 계정은 AP-EYE의 admin/analyst/viewer와 다르다. 쿠키는 서버 프로세스 환경변수로만 전달한다. 공통 운영 연결은 `AP_EYE_TARGET_` 이름을 기준으로 한다. 기존 CLI 예제와 일회용 검증 스크립트는 왼쪽 이름을 쓴다. #102의 지속 환경은 오른쪽 이름을 이미 쓴다. 이 문서는 기존 예제 파일을 바꾸지 않는다.

각 계정은 PUBLIC·PROTECTED·PRIVATE 메모를 하나씩 만든다. 새 DB에서 bob의 객체는 각각 4·5·6이며 소유자는 `2`다. PROTECTED는 이 시험 정책에서 두 로그인 계정 모두 허용하는 `shared`로 명시한다.

| 사례 | 설정·정책 | 기대 결과와 근거 |
|---|---|---|
| `Memos-011` | `private-list`: `/api/memo?creatorId=2&visibility=PRIVATE`, 객체 6, 허용 독자 `2` | **BOLA**. bob과 alice 모두 같은 비공개 객체를 받음 |
| `Memos-009` | `detail`: `/api/memo/6`, 비공개, 허용 독자 `2` | **정상**. bob은 200, alice는 403 |
| `Memos-007` | `detail`: `/api/memo/4`, 공개 | **정상**. alice의 공개 객체 조회 허용 |
| `Memos-008` | `detail`: `/api/memo/5`, 공유, 허용 독자 `2,1` | **정상**. alice에게 공유 권한 있음 |
| `Memos-009-no-policy` | `unknown-policy`: 객체 6, 정책을 의도적으로 생략 | **보류**. HTTP 상태와 별개로 정책 근거 부족. 새 정답 사례가 아닌 대조군 |
| `behavior-observed` | 기존 합성 이벤트의 `2026-10-01T00:40:00Z` 300초 구간 | **의심 알림**. 정상 8구간은 각 5요청·2객체, 평가 구간은 20요청·20객체 |
| `behavior-control` | 같은 합성 이벤트의 `2026-10-01T00:45:00Z` 구간 | **비알림**. 5요청·2객체 |
| `behavior-no-baseline` | 같은 합성 이벤트·정상 시작 목록에서 요청자만 `bob`으로 지정 | **평가 불가**. bob의 과거 정상 구간이 없어 `insufficient_baseline`, `alert=null` |

앞의 정답 4건은 [기존 cases.jsonl](../docs/dataset/validation-2026-10-06/cases.jsonl)과 검사 종료 후 대조한다. 정답 파일을 모델·스캐너의 입력으로 주지 않는다. 의심 구간은 [기존 합성 fixture](../src/platform_demo/fixtures/behavior_replay.json)이며 API는 `GET /api/records/{recordId}`, 요청자는 합성 별칭 `alice`다. **이 구간은 Memos에서 수집한 트래픽이 아니며, 검사 계정 alice와 같은 신원으로 연결하지 않는다.**

이번 확인은 능동 검사와 규칙 평가를 각각 재현한 것이다. Memos 앞 게이트웨이 → 실제 요청 구간 → 자동 평가 → LLM → 화면까지 같은 출처로 연결하는 검증은 #97/#99/#100에서 남아 있다. 짧은 Memos 실행 결과를 8개 정상 시간 구간으로 복제하거나 시각을 바꿔 실트래픽으로 제시하지 않는다.

### 실행 방법과 이번 확인

Docker Desktop이 실행 중이어야 한다. 아래 명령은 레포 루트에서 PowerShell로 실행한다. 기존 Python 환경이 없으면 먼저 만든다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r src\platform_demo\requirements.txt
Set-Location src
..\.venv\Scripts\python.exe -m ap_eye.tests.run_memos_integration --output .runtime/integration98/memos
Set-Location platform_demo
..\..\.venv\Scripts\python.exe run_behavior_rules.py
```

이미 의존성을 갖춘 환경에서는 `src`에서 `python -m ap_eye.tests.run_memos_integration --output .runtime/integration98/memos`, `src/platform_demo`에서 `python run_behavior_rules.py`로 같은 검증을 할 수 있다. Memos 검증에는 AP-EYE PostgreSQL이나 LLM이 필요 없다.

2026-10-31에 기준 `develop`에서 직접 실행한 결과:

- Memos: `BOLA, 정상, 정상, 정상, 보류`, 기존 정답 **4/4 일치**, 스캐너 **GET 10회**, 보고서에 생성 비밀번호·쿠키 없음. 종료 코드 0.
- 이미지: `neosmemo/memos@sha256:e603733905dc4d8bf625ac143b8da87f0d5a8c11c8d9d5bc9cebc41b127400f7`. 스크립트는 태그로 시작한 뒤 실제 ID·digest를 기록하므로 재실행 시 `validation.json`과 이 값을 대조한다. 다르면 동일 이미지 재현이라고 쓰지 않는다.
- 규칙 재생: 의심 구간 `status=ok, alert=true`, 정상 대조 `status=ok, alert=false`. 종료 코드 0. 정상 기준은 8구간 모두 5요청이다.
- 같은 fixture의 bob을 별도 평가해 `insufficient_baseline, alert=null`을 확인했다. 숫자 ID `6`과 문자열 ID `"6"`은 기존 `identifier()`에서 같은 문자열이 된다.
- 기존 분석 계약·규칙·설정 검사·판정 테스트 **57개 통과**. `src`에서 `python -m unittest ap_eye.tests.test_analyzers ap_eye.tests.test_default_analyzer ap_eye.tests.test_behavior_rules ap_eye.tests.test_configured_scan ap_eye.tests.test_verdict -q`로 확인했다.
- 근거 파일은 로컬 `src/.runtime/integration98/memos/validation.json`, `report.json`, `report.md`, 비밀값 없는 `target.json`에 생성된다. `.runtime`은 Git 제외 대상이다.

스크립트는 자신이 만든 컨테이너를 끝에 정지·삭제한다. 출력 `target.json`의 포트와 쿠키는 종료 후 재사용할 수 없으며, 서버가 계속 켜져 있는 것으로 안내하지 않는다. 팀원은 같은 스크립트를 각자 실행한다. 화면에서 계속 켜 두고 검사하는 환경은 #102의 [Memos 지속 테스트 환경](../src/memos-test-target.md)을 쓴다. 같은 계정·사례(정상 3·BOLA 1·보류 1)를 확인했고, 11/2에 병합됐다. 전체 시연 검증은 #100에서 한다. 이 문서는 탐지율·오경보율이나 전체 통합 성공을 주장하지 않는다.

## 7. 형식 변경과 팀 공유

필드·상태·ID 규칙을 바꾸려는 담당자는 자기 이슈에 변경 전후 예시와 소비자 영향 범위를 적고 #98을 연결한다. 자동 평가 변경은 임성빈 → 곽민경·심재훈, 검사 근거 변경은 양유상 → 곽민경·심재훈, LLM 변경은 곽민경 → 임성빈·심재훈에게 리뷰를 요청한다. 심재훈은 이 문서와 #99/#100 검증 사례를 맞춘다. 기존 결과를 읽을 수 없는 변경은 계약 버전을 올리고 이전 형식을 읽는 방법도 기록한다.

GitHub Draft PR에서 담당자 검토를 받는다. 아래는 별도 팀 채널에 보낼 **공유 초안**이며 아직 전송하지 않았다. 담당자 검토·팀 공유 전에는 #98을 완료 처리하지 않는다.

> #98 공통 연결 계약 초안을 정리했어요. 실제 형식과 앞으로 구현할 형식을 나눴고, 공통 검사 대상은 Memos 0.9.0으로 제안해요. 정상·보류·BOLA는 기존 스크립트로 각자 재현할 수 있어요. 의심 구간은 아직 합성 재생이라 실제 수집 통합과는 구분했어요. 양유상은 검사 근거·인증 참조, 임성빈은 이벤트 변환·자동 평가 저장, 곽민경은 LLM 요약 입출력을 확인해 주세요. 바꿔야 하는 필드는 담당 이슈에 예시를 적고 #98을 연결해 주세요.

관련 이슈: [#98](https://github.com/AP-EYE/workspace/issues/98), [#94](https://github.com/AP-EYE/workspace/issues/94), [#95](https://github.com/AP-EYE/workspace/issues/95), [#96](https://github.com/AP-EYE/workspace/issues/96), [#97](https://github.com/AP-EYE/workspace/issues/97), [#99](https://github.com/AP-EYE/workspace/issues/99), [#100](https://github.com/AP-EYE/workspace/issues/100), [#103](https://github.com/AP-EYE/workspace/issues/103), [#104](https://github.com/AP-EYE/workspace/issues/104), [#105](https://github.com/AP-EYE/workspace/issues/105), [#106](https://github.com/AP-EYE/workspace/issues/106).
