# 요청별 피처 계약과 추출 (#232, 곽민경 담당분)

**상태: 계약과 추출 코드(`request-features/2`, 2026-11-27 응답 소유자 `owner_is_other` 추가). ML 학습·평가와 창 방식과의 비교는 #232의 다른 항목(h34hg0)에서 한다.**

## 1. 왜 요청별인가

지금 1차 선별은 요청자 × API × 5분 **창** 단위로 피처를 만든다(`screening-features`, `docs/research/2026-11-15-api-request-features/`). #232는 창 방식의 한계를 이렇게 짚었다.

- 남의 객체를 **한 번만** 조회하면 요청 간격 피처가 결측이라 판단 불가가 된다. 인가 위반은 횟수와 상관없다.
- 창 경계에 걸친 행동은 두 창으로 쪼개지고, 창이 끝나야 점수가 나온다.
- 한 창에 정상·공격 요청이 섞이면 점수의 원인 요청을 알 수 없다.

그래서 **요청 1건마다** 피처 한 줄을 만든다. 창 피처를 대체하지 않고 나란히 둔다. 어느 쪽을 쓸지는 #232 비교 결과로 정한다.

## 2. 계약

### 규칙

| 규칙 | 내용 |
|---|---|
| 과거만 쓴다 | 그 요청과, **같은 요청자·같은 API의 직전 300초 안의 앞선 요청**만 쓴다. 뒤에 온 요청은 쓰지 않는다(누수 방지). 같은 초의 요청은 로그 순서로 앞뒤를 정한다 |
| 가용 시점 | 요청이 도착하면 알 수 있는 값(`request`)과 응답이 끝나야 알 수 있는 값(`response`)을 나눠 표시한다 |
| 결측 | 키는 항상 넣는다. 구할 수 없으면 -1과 이유(`missing`)를 남긴다. `null`은 쓰지 않는다(교수님 11/16) |
| 개인정보 | 객체 번호·IP·UA·토큰 원문을 남기지 않는다. 요청자와 객체는 `collector_events`의 가명(HMAC)만 쓴다 |
| 소유권 | 상태코드로 소유권이나 정상 여부를 추정하지 않는다. 403·404는 "거부됐다", "없었다"는 사실만 센다 |
| 요청 연결 | 각 줄에 게이트웨이가 붙인 `request_id`를 남겨 점수를 원인 요청에 연결한다 |
| 묶음 분할 | 평가할 요청보다 **600초**(`REQUEST_WARMUP_SECONDS`) 앞부터 묶음이 있으면 어떻게 잘라도 같은 값이다. 이력은 300초를 보지만 `sequential`이 600초를 필요로 한다(#191 리뷰). **`owner_is_other`는 예외다.** 요청자를 사용자로 잇는 로그인 응답이 묶음 안에 있어야 해서, 로그인이 더 앞이면 잘린 묶음에서는 -1(`requester_not_linked`)이다. 운영 자동 수집은 로그인 짝을 읽기 사이에 이어받는다(#244) |
| 익명 요청 | 요청자를 묶을 수 없어 이력 피처는 -1(`anonymous`)이다. 응답 피처는 계산한다 |

### 피처 (`src/ap_eye/screening/request_features.py`)

| 피처 | 가용 시점 | 정의 | 결측(-1) |
|---|---|---|---|
| `recent_requests` | 요청 | 직전 300초, 같은 요청자·API의 앞선 요청 수 | 익명 |
| `recent_distinct_objects` | 요청 | 그 요청들의 서로 다른 객체 수 | 익명 |
| `recent_denied` | 요청 | 그 요청들 중 401·403 수 | 익명 |
| `recent_not_found` | 요청 | 그 요청들 중 404 수 | 익명 |
| `seconds_since_previous` | 요청 | 바로 앞 요청과의 간격(초) | 앞 요청 없음, 익명 |
| `object_seen_before` | 요청 | 이 객체를 그 요청들에서 본 적 있으면 1, 아니면 0 | 객체 ID 없음, 익명 |
| `sequential` | 요청 | 순차 탐색 표시(#189 `record_sequential`) 1·0 | 판단 불가(첫 숫자 요청, UUID 등) |
| `ua_automation` | 요청 | UA 종류가 자동화(`tool`·`scanner`·`none`)면 1, 아니면 0(#188) | 종류를 모름 |
| `response_denied` | 응답 | 이 응답이 401·403이면 1 | 없음 |
| `response_not_found` | 응답 | 이 응답이 404면 1 | 없음 |
| `response_bytes` | 응답 | 2xx 응답 크기. 2xx가 아니면 0(받은 데이터 없음, #174와 같은 규칙) | 2xx인데 크기를 모름 |
| `response_objects` | 응답 | 2xx JSON 응답의 객체 수. 2xx가 아니면 0 | 2xx인데 본문이 안 남음 |
| `owner_is_other` | 응답 | 2xx 응답의 소유자가 로그인으로 확인한 요청자가 아니면 1, 요청자 것이면 0(#233, `collector_events`의 값을 그대로 쓴다) | 소유자 설정 없음(`not_configured`), 2xx 아님(`no_success`), 본문 없음(`no_body`), 소유자 값 없음(`no_owner`), 공개 객체(`public`), 익명(`anonymous`), 로그인을 아직 못 봄(`requester_not_linked`), 소유자 키가 없는 입력(`not_computed`) |

### 출력 한 줄

```json
{"feature_version": "request-features/2", "request_id": "3f9a…", "timestamp": "2026-11-23T00:00:10Z",
 "api_id": "GET /api/memos/{id}", "actor": "(가명)",
 "values": {"recent_requests": 0, "object_seen_before": 0, "sequential": -1, "...": 0},
 "missing": {"seconds_since_previous": "no_recent_request", "sequential": "no_sequential_flag"}}
```

`validate_row`가 키 전부, -1 아니면 0 이상, -1이면 이유, `null` 없음을 확인한다.

## 3. 바꾼 것

- `collector_events`(공통 함수)가 `request_id`를 넘긴다. 로그에 없으면 `""`이다. 게이트웨이가 붙인 무작위 값이라 사용자 정보가 아니다.
- 새 모듈 `screening/request_features.py`(`request_rows`, `validate_row`). 창 피처(`features.window`)와 창 피처 버전은 바꾸지 않았다.
- `request-features/2`(2026-11-27): 응답 소유자 `owner_is_other`를 응답 피처로 더했다. 소유자 설정(`ownership`)을 `collector_events`에 주면 계산된다. 상태코드로 소유를 추정하지 않는다.

## 4. 확인 (`src/ap_eye/tests/test_request_features.py`, 14개)

| 확인 | 결과 |
|---|---|
| 남의 객체 단건 조회 | 창은 간격 피처가 -1이지만, 요청 줄은 이력 0·처음 보는 객체·객체 1개로 **채워진 줄**이 나온다(간격과 순차만 -1) |
| 누수 | 뒤에 요청을 더해도 앞 요청의 줄이 바뀌지 않는다. 자기 응답(403)은 이력에 들어가지 않는다 |
| 300초 이력 | 400초 뒤 요청은 이력 0 |
| 요청 연결 | 줄마다 자기 `request_id`, 자기 응답 상태 |
| 순차·UA | 공통 함수의 순차 표시와 UA 종류를 그대로 쓴다 |
| 익명·모르는 값 | -1과 이유(`anonymous`, `origin_kind_unknown`) |
| 오류 응답 | 응답 크기·객체 수 0 |
| 원문·`null` 없음 | 번호·토큰 지문·IP·UA 지문이 출력에 없고 `null`이 없다 |
| 묶음 분할 | 600초 앞부터면 전체 로그와 같은 줄 |
| 응답 소유자 (VulnShop 모양) | 로그인 뒤 내 정보 0, 남의 정보 1. **이력 없이 단건 조회만으로 1**이 나온다 |
| 소유자 모름 | 로그인 전 `requester_not_linked`, 403 `no_success`, 익명 `anonymous`, 소유자 키 없는 입력 `not_computed` |
| 소유자 원문 없음 | 토큰 지문·이메일이 출력에 없다 |

모두 합성 데이터라 **탐지 성능 검증은 아니다.**

## 5. 한계와 다음

- ~~단건 BOLA는 아직 못 가른다~~ → `request-features/2`에서 응답 소유자(`owner_is_other`)를 넣었다(#233). 로그인 응답에 토큰과 사용자 ID가 있는 앱(VulnShop)에서 남의 객체 단건 조회가 1이 된다. 쿠키 세션 앱(Memos)은 요청자를 잇지 못해 -1이고, 공유·공개 객체 예외는 요청 줄만으로는 판단하지 않는다(창 쪽 소유자 규칙이 기준 창으로 본다).
- 이력은 같은 API 안에서만 센다. 다른 API에서 한 행동은 이 줄에 들어가지 않는다.
- 300초보다 오래된 이력은 없다. 느린 탐색은 이 줄만으로 잡기 어렵다.
- 응답 피처는 응답이 끝나야 계산된다. "요청 도착 즉시 차단"용이면 요청 피처만 쓸 수 있다.
- 운영 경로(`ops/`)에는 아직 연결하지 않았다.

## 6. #232에서 이 문서가 맡는 범위

| #232 항목 | 이 작업 |
|---|---|
| 요청별 피처 계약 정의 | ✅ 2절 |
| 요청별 피처를 요청 ID에 연결 | ✅ 추출과 `request_id` 연결까지. 점수 추론 경로는 h34hg0 |
| 창 ML 한계 재현, 정답 데이터, 세 방식 비교, 도입 결정 | h34hg0 |
