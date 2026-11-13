# 최종 리뷰 반영: 쿼리 보호와 과거 근거 비교

이 변경의 목적은 승인한 GET을 수행하고 필요한 관측을 보존해 나중에 정책이 바뀌었을 때 사용할 수 있게 하는 것이다. 정책 생성·채택·판정 연결 전체는 이 PR의 완료 조건이 아니다.

## 무엇을 보존하는가

`apis[].public_query_keys`로 운영자가 공개해도 된다고 명시한 조건은 값 그대로 실행 문맥에 보존한다. 지정하지 않은 조건은 기본적으로 보호한다. API 키·토큰·개인정보를 공개 항목으로 지정하지 않는다. 공개 여부는 이름으로 추측하지 않는다. 기존 설정은 그대로 읽으며 모든 쿼리를 보호 대상으로 취급한다.

```json
{
  "query": {"visibility": "PRIVATE", "creatorId": "42", "token": "synthetic-example-only"},
  "public_query_keys": ["visibility", "creatorId"]
}
```

이는 `apis[]` 항목의 부분 예시다. visibility와 creatorId는 보존하고 token 원문은 결과의 요청 경로·쿼리 문맥에 저장하지 않는다. 공개 조건 `creatorId=42` 때문에 응답의 정상적인 소유자 42까지 마스킹하지 않는다. 기존 인증 자격 마스킹은 공개 선언보다 우선한다. 공개 선언은 운영자의 데이터 분류이므로 잘못 선언한 미지의 비밀값까지 자동 식별하지는 않는다.

민경님 추가 리뷰에 따라 runtime `configured/6`부터 보호 쿼리 가림을 **응답에서 추출한 값**에 한정했다. 보호 값과 완전히 같은 scalar/목록 항목은 해당 근거 전체를 `redacted`로 남기고 값을 버린다. URL 형태의 응답 값은 `?` 뒤 쿼리 구간의 원문과 URL 디코딩 결과에 보호 값이 포함되면 해당 근거를 버린다. 그 외 일반 문자열에서 부분 문자열을 치환하지 않는다. 독립적으로 설정된 대상 주소·문서 번호·계정·매핑과 실행/승인 참조에는 기존 인증 자격 가림만 적용한다. 따라서 `page=1` 때문에 `127.0.0.1`이나 ID/소유자 `10`이 훼손되지 않는다. 응답 전문·자유 서술 텍스트의 임의 변환/인코딩을 찾아 제거하는 일반 비밀 탐지 기능은 아니다. `facts`에는 필요한 구조화된 값만 선택한다.

보호 값과 응답 값이 **정확히 같은 경우**는 원문을 보존해도 되는지 자동 판단할 수 없다. 예를 들어 보호 `visibility=PRIVATE`의 응답 `PRIVATE`, 보호 `page=1`의 응답 소유자 `1`은 계속 가려진다. 이런 값을 필수 근거로 요구하면 보류한다. 운영 미리보기는 모든 보호 조건에 이 영향을 알리고, 1~3자 값에는 겹침 경고를 추가한다. 공개 가능한 조건임을 확인한 경우에만 `public_query_keys`에 지정하며 경고가 공개 분류나 실행 거절을 자동 수행하지는 않는다.

보호 조건에는 서버 비밀키를 사용하는 HMAC-SHA256 비교값을 기록한다. 단순 SHA-256이나 복호화할 수 있는 암호문이 아니다. 메시지는 고정 도메인 문자열, key ID, 대상 origin/revision, API key/path, **전송 순서를 유지한 전체 쿼리**, 공개 항목 목록을 묶은 UTF-8 JSON이다. 원문을 모르는 기록 열람자가 짧은 값의 단순 해시를 계산해 대조하는 방식을 피한다. 키 또는 서버 접근 권한을 가진 사람에 대한 보호, 스캔 전체의 전자서명, 대상의 올바른 인가 정책 증명은 제공하지 않는다. 표준 라이브러리 [hmac](https://docs.python.org/3/library/hmac.html)을 사용하고 문맥 비교는 `compare_digest`로 수행한다.

## 운영 키 설정과 수명

서버 관리자만 다음 두 환경변수를 설정한다. 사용자 제출 JSON/인증 환경변수 참조로 이 키를 읽거나 덮어쓸 수 없다.

- `AP_EYE_QUERY_EVIDENCE_KEYS`: key ID → 32바이트 키의 64자리 hex 문자열인 JSON 객체. 최대 16개. 예시 형태는 `{"rotation_1":"<64 hex digits>"}`이며 이 예시 문자열 자체는 유효한 키가 아니다.
- `AP_EYE_QUERY_EVIDENCE_ACTIVE`: 새 기록에 쓸 key ID. 위 객체에 있어야 한다.

키는 배포 환경의 비밀 저장소에서 난수 32바이트로 생성·보관하고 DB/소스/테스트 산출물과 분리한다. 재시작할 때 같은 환경변수를 주입하면 비교가 유지된다. 앱은 시작 시 키를 읽고, CLI는 실행 시 읽는다. 설정이 잘못됐으면 비밀값을 출력하지 않고 시작/실행을 거절한다. 설정 자체가 없으면 검사는 가능하지만 보호 조건의 비교값은 `unavailable`로 표시한다. 미리보기의 `query_reuse_ready=false`도 이를 알린다. 공개 조건만 있거나 쿼리가 없으면 키가 필요 없다.

교체 시 새 ID/새 키를 추가하고 active ID를 바꾼다. 과거 키는 필요한 보존 기간 동안 유지하며 **같은 ID의 키 내용을 교체하지 않는다**. 과거 비교는 기록의 key ID를 명시적으로 선택한다. 키가 유실되거나 폐기되어 그 ID를 찾을 수 없으면 `query_comparison_key_unavailable`로 보류한다. 폐기한 키로 만든 비교값을 새 키로 조용히 재해석하지 않는다. 이번 작업에서 실제 운영 비밀키를 생성·배포하거나 기존 키를 교체하지 않았다. 시험은 명시적인 합성 키만 쓴다.

## 소비자 사용법

```python
from ap_eye.evidence import capture_context
from ap_eye.query_evidence import QueryKeys

expected = capture_context(
    independently_approved_historical_config,
    redact=approved_boundary.redact,
    query_keys=QueryKeys.from_environment(),
    query_key_id=saved_key_id,
)
decision = assess_reuse(saved_scan, expected_context=expected, ...)
```

호출자는 채택 정책이 적용될 **독립적으로 확인한 과거 조건**에서 expected 문맥을 만든다. 저장된 문맥을 복사해서 통과시킨 뒤 정책 범위를 검증했다고 주장하면 안 된다. 이 API는 신뢰하는 내부 소비자용이며 외부 사용자가 임의 expected 문맥을 제출해 승인을 받는 서비스가 아니다.

- 같은 쿼리·공개 구분·대상·API·원래 키면 값 노출 없이 호환성 확인이 가능하다.
- 공개 값, 보호 값, 순서, 대상, API 또는 공개 구분이 다르면 보류한다.
- HMAC은 값의 **동일성 비교**만 제공한다. 보호 원문 복원이나 새 정책의 임의 조건식 평가를 대신하지 않는다. 기록하지 않은 새 사실이 필요하면 추가 근거가 필요하다.
- 같은 조건이어도 역할·신원·필드 요건·관측 범위를 별도로 검사한다. 계정 정보는 계속 unverified이고 호환성 성공은 BOLA/정상 판정이 아니다.

## 승인 시각과 운영 계획

운영 API는 명시적 승인 요청 수락 시각을 `scan_target(approved_at=...)`에 전달한다. ops 출처는 이 시각과 실행자를 반드시 제공해야 한다. 시작 이후 또는 잘못된 시각은 첫 GET 전에 거절한다. 직접 호출/CLI는 실행 경계에서 승인 인자를 수락한 시각을 사용한다. 브라우저에서 클릭한 시각을 추정하지 않는다.

쿼리 계획은 최대 10분·100건의 서버 메모리에만 보관하며 DB에는 작성자와 불투명 계획 ID/표지만 남긴다. frozen 설정을 그대로 실행하므로 승인 후 입력 변경이 요청을 바꾸지 않는다. DB에서 작성자·유효기간을 확인하고 계획을 한 번만 소비한 뒤 요청을 시작한다. 현재 DB 연결은 autocommit이므로 소비는 요청 전에 확정된다. 다른 운영자·만료·중복 실행은 요청하지 않는다. 종료 시 타이머를 취소하고 메모리를 비운다. 현재 단일 uvicorn worker를 전제로 하며 여러 프로세스로 확대할 때는 별도 공유 보관 설계가 필요하다.

메모리의 민감한 설정은 만료 타이머가 제거한다. DB의 값 없는 참조는 **다음 유효한 미리보기 요청 시**, 생성한 지 10분 이상 지난 `scan_plan` 중 `query_plan_in_memory=true`이고 `config`가 없는 행만 정리한다. 재시작 전의 오래된 참조에도 같은 기준을 적용한다. 요청이 없으면 값 없는 참조는 다음 미리보기까지 남을 수 있다. 아직 유효한 참조, 이전 형식의 설정 원본, 완료된 검사와 감사 이력은 이 정리 대상이 아니다.

서버 재시작으로 **실행 전 미리보기**가 사라졌으면 다시 만들고 승인한다. 이미 저장된 **검사 결과**의 HMAC 비교는 같은 키가 유지되면 재시작 뒤에도 가능하다. 두 가지를 혼동하지 않는다. 이전 형식의 DB 쿼리 계획은 새 미리보기를 요구하며 원본을 자동 삭제하지 않는다. 원래 대상 서버·프록시가 URL을 기록하는 문제까지 이 저장 계약이 해결하지는 않는다.

## 버전과 검증

현재 evidence 3 / context 4 / mapping 2 / extractor `json-pointer/3` / runtime `configured/6`다. v1 Worker 번들은 새 모듈 없이도 기존 근거 함수를 import할 수 있다. 저장된 v2, context 2/runtime 3, context 3/runtime 4, context 4/runtime 5는 당시 형식으로 읽으며 없는 비교값이나 가려진 값을 복원하지 않는다. runtime 4의 값 없는 쿼리 기록은 계속 보류된다.

추가 리뷰 반영 회귀: 제품 149개, 운영 기본/통합 18개, #138 고정 커밋 소비자 16개, 미리보기 경고 렌더링 1개 스크립트 통과. 기존 범위에 짧은 보호 값과 ID/주소 겹침, 정확히 같은 값과 목록 항목 가림, URL 인코딩 반사, 공개 분류 전후, runtime 5 fixture 유지, 실제 `page=1` GET/재사용, 만료 참조의 선택적 정리, 경고 표시·HTML 이스케이프를 추가했다. 합성/loopback 시험이며 실제 모델 호출·독립 탐지율 검증은 아니다. 기존 실험/fixture/로그는 덮어쓰지 않는다.

근거: [149개 회귀 로그](runs/review-kkaturi14/regression.txt), [18개 운영 로그](runs/review-kkaturi14/ops.txt), [소비자 16개 로그](runs/consumer-review-kkaturi14/tests.txt), [미리보기 검증](runs/review-kkaturi14/ui.txt), [제품 사례 및 소스 해시](runs/review-kkaturi14/results.json), [짧은 보호 쿼리 fixture](runs/review-kkaturi14/short-query-fixture.json). 실행 방법은 [산출물 설명](runs/review-kkaturi14/README.md)을 따른다. [이전 리뷰 산출물](runs/review-final/README.md)은 당시 이력으로 유지한다.
