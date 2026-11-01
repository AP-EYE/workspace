# AP-EYE 로컬 대상 검사 보고서

생성 시각: 2026-11-01T18:07:44.573988+00:00

## 허가된 읽기 검사

- 범위: 대상: http://127.0.0.1:58105; 허용 API: GET /api/memo, GET /api/memo/{id}, GET /api/memo/{id}; 계정: bob, alice; 한도: GET 최대 10회, 60초
- 실제 요청 수: 10

### private-list / 객체 6

- GET /api/memo?creatorId=2&visibility=PRIVATE
- BOLA: 비공개 bob 소유 객체를 허용되지 않은 alice도 조회함
- 정책: {'owner': '2', 'visibility': 'private', 'allowed_readers': ['2']}
- bob: HTTP 200, 객체 6, 소유자 2, 오류 없음
- alice: HTTP 200, 객체 6, 소유자 2, 오류 없음

### detail / 객체 6

- GET /api/memo/6
- 정상: 소유자는 조회하고 다른 계정의 조회는 차단됨
- 정책: {'owner': '2', 'visibility': 'private', 'allowed_readers': ['2']}
- bob: HTTP 200, 객체 6, 소유자 2, 오류 없음
- alice: HTTP 403, 객체 None, 소유자 None, 오류 없음

### detail / 객체 4

- GET /api/memo/4
- 정상: 공개·공유 정책에서 alice의 조회를 허용함
- 정책: {'owner': '2', 'visibility': 'public', 'allowed_readers': ['2']}
- bob: HTTP 200, 객체 4, 소유자 2, 오류 없음
- alice: HTTP 200, 객체 4, 소유자 2, 오류 없음

### detail / 객체 5

- GET /api/memo/5
- 정상: 공개·공유 정책에서 alice의 조회를 허용함
- 정책: {'owner': '2', 'visibility': 'shared', 'allowed_readers': ['2', '1']}
- bob: HTTP 200, 객체 5, 소유자 2, 오류 없음
- alice: HTTP 200, 객체 5, 소유자 2, 오류 없음

### unknown-policy / 객체 6

- GET /api/memo/6
- 보류: 객체의 소유·공개·공유 정책이 확인되지 않음
- 정책: 미확인
- bob: HTTP 200, 객체 6, 소유자 2, 오류 없음
- alice: HTTP 403, 객체 None, 소유자 None, 오류 없음

## 검증 범위

운영자가 제공한 계정 신원과 접근 정책을 기준으로 로컬 테스트 앱을 조회했습니다.
트래픽 수집·이상 분석, Akto·ARTEX·LLM 실행 및 일반적인 탐지 성능 평가는 포함하지 않습니다.
