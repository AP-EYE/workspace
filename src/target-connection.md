# 로컬 API 대상 연결 (#54)

대상 URL·계정·객체·응답 해석·접근 정책을 JSON 설정으로 받아 실제 로컬 앱을 검사한다. 내장 데모도 같은 `ScanBoundary`와 판정을 사용한다. 실행 전 설정 전체를 검증하고, 실제 HTTP 요청 직전에도 허용 범위와 한도를 확인한다.

## 실행

Python 의존성은 [실행과 테스트](README.md#실행과-테스트)를 따른다. `src/`에서 실행한다.

```powershell
# 먼저 본인이 소유한 로컬 테스트 앱과 테스트 계정 2개를 준비한다.
# 인증값은 저장소나 설정 파일에 적지 않고 현재 프로세스의 환경변수로 전달한다.
$env:AP_EYE_MEMOS_BOB_COOKIE = '<bob 계정의 Cookie 헤더 값>'
$env:AP_EYE_MEMOS_ALICE_COOKIE = '<alice 계정의 Cookie 헤더 값>'
python -m ap_eye.scan --config examples/memos-local.json --output .runtime/memos-scan --approve
```

[`examples/memos-local.json`](examples/memos-local.json)은 아래 재현 테스트가 만드는 Memos 0.9.0의 계정 ID 1·2, 메모 ID 4·5·6을 예로 든다. 다른 앱이나 데이터에 쓰려면 URL, 객체, 계정 신원, 정책을 실제 환경에 맞게 바꿔야 한다. `--approve`는 해당 설정의 GET 범위를 운영자가 확인했다는 뜻이다. 없으면 HTTP 요청 전에 `SCAN_GUARD_DENY`로 종료한다. 경고나 이상 점수가 검사를 자동 시작하지 않는다.

결과는 출력 폴더의 `report.json`, `report.md`에 기록된다. 같은 명령에 `--serve --port 52174`를 붙이면 완료된 결과를 기존 대시보드에서 볼 수 있다. 이 화면은 읽기 전용이고, 열기·새로고침·실행 API 호출로 대상 검사가 다시 일어나지 않는다. 트래픽 입력이 없는 검사이므로 이상 징후는 **미측정**으로 표시한다.

## 설정 계약 (version 1)

알 수 없는 필드, 잘못된 자료형, 중복 계정·API 키·객체 ID는 실행 전에 거부한다. 설정을 읽을 때는 `ap_eye.targets.load_config(Path(...))` 또는 `parse_config(dict)`를 사용한다.

| 필드 | 의미 |
|---|---|
| `version`, `name` | 버전 `1`, 대상 이름 |
| `base_url` | HTTP(S) 원점. 숫자 loopback 주소 또는 `localhost`만 허용. 경로·인증값·쿼리·fragment 제외 |
| `max_requests` | 전체 요청 한도, 1~10,000. 객체마다 소유자 1회 + 각 읽는 계정 1회이며, 계획이 한도를 넘으면 시작하지 않음 |
| `timeout_seconds` | 소켓 대기 한도, 기본 3초, 1~60 |
| `max_duration_seconds` | 검사 전체 시간 한도, 기본 60초, 1~3,600. 진행 중 소켓도 한도에서 중단 |
| `max_response_bytes` | 응답 본문 크기 한도, 기본 1 MiB, 128 bytes~10 MiB |
| `accounts[]` | 서로 다른 인증된 테스트 계정 2~20개 |
| `accounts[].name` | 설정·보고서에서 부르는 계정 별칭 |
| `accounts[].principal` | 실제 API가 소유자로 반환하는 사용자 ID. 문자열 또는 정수 |
| `accounts[].auth` | `type`과 `env`만 허용. 비밀값 대신 환경변수 이름을 적음 |
| `apis[].key` | 검사 설정 식별자. 같은 경로에 다른 쿼리·정책을 시험할 때도 서로 다른 키 사용 |
| `apis[].method`, `path` | 메서드는 `GET`만. `/`로 시작하는 경로에 객체 자리 `{id}` 또는 `{recordId}` 등 한 개까지 허용 |
| `apis[].query` | 선택 사항. 고정 문자열 쿼리 매개변수. 목록 API 필터 등에 사용 |
| `apis[].response` | `items`, `id`, `owner`의 JSON Pointer. 아래 해석 규칙 참고 |
| `apis[].objects[]` | 검사할 `id`, `owner_account`, `reader_accounts` 목록. 선언된 계정만 지정 가능 |
| `objects[].policy` | 선택 사항. `owner`, `visibility`, `allowed_readers`. 없거나 근거가 맞지 않으면 보류 |

`auth.type`은 `bearer` (`Authorization: Bearer ...`), `token` (`Authorization: Token ...`, 예: wger), `cookie` (`Cookie: ...`)를 지원한다. 쿠키는 `name=value; other=value` 형식의 요청 헤더 값이다. 로그인·갱신·계정 신원 조회를 자동화하지 않는다. **인증값이 선언된 principal에 해당하는지는 운영자가 확인한다.** 401은 인증 실패일 수 있어 정상 판정의 근거로 쓰지 않는다.

## 응답과 정책 해석

Memos 예시는 `{"data": {"id": 6, "creatorId": 2, ...}}` 또는 `{"data": [...]}` 형태다. `items: "/data"`, `id: "/id"`, `owner: "/creatorId"`로 지정한다. 실제 Memos 0.9.0 필드는 `creatorId`다. 루트 객체·배열이면 `items`를 생략하거나 `""`로 둔다. 각 객체 안에서 ID와 소유자를 읽으며, JSON Pointer의 `~0`, `~1` 이스케이프를 지원한다. 실행 가능한 JSONPath 표현식은 받지 않는다.

목록에서는 요청한 객체 ID와 일치하는 항목이 정확히 하나 있어야 한다. 다른 페이지에 있을 수도 있으므로 **목록에 없다는 사실만으로 정상이라고 하지 않는다.** 페이지를 자동 순회하거나 다른 객체를 추가 검사하지 않는다. 객체가 없거나 중복되거나 소유자를 못 읽으면 보류한다. 응답 전문은 보관하지 않고 객체 ID·소유자·HTTP 상태·해석 오류만 근거에 남긴다.

접근 정책은 응답과 별개로 운영자가 설정한다. 이번 구현은 정답 라벨을 런타임에 읽지 않는다.

```json
{"owner": "2", "visibility": "shared", "allowed_readers": ["2", "1"]}
```

`owner`와 `allowed_readers`는 계정 별칭이 아니라 principal ID다. 소유자도 허용 목록에 포함한다. `visibility`는 `private`, `shared`, `public` 중 하나다. 위 예시는 사용자 2의 객체를 사용자 1도 읽을 수 있다는 뜻이다. Memos의 `PROTECTED` 예시는 로그인한 두 테스트 사용자에게 읽기를 허용하는 공유 정책으로 명시한다.

| 근거 | 판정 |
|---|---|
| 소유자 응답의 객체·소유자가 정책과 일치하고, 비공개·공유 객체가 허용되지 않은 다른 계정에도 200으로 노출 | BOLA |
| 소유자 응답이 일치하고, 다른 계정은 403 또는 404로 차단 | 정상 (읽기 BOLA 근거 없음) |
| 소유자와 다른 계정의 응답 객체가 일치하며 공개·공유 정책이 그 조회를 허용 | 정상 |
| 정책 미확인·불일치, 소유자 요청 실패, 401, 잘못된 응답·ID·소유자, 전송 오류 | 보류 |

## 실행 경계와 연결 지점

- `ScanBoundary.read(api_key, object_id, account)`만 HTTP를 보낸다. 호출자가 임의 URL·헤더를 넘기는 인터페이스는 없다. 범위 밖 메서드·객체·계정·API 및 초과 요청은 전송 전에 `SCAN_GUARD_DENY`로 중단한다.
- `localhost`는 `127.0.0.1`로 고정한다. DNS 재조회, 프록시 환경변수, 리다이렉트, 쿠키 저장소, 자동 재시도를 사용하지 않는다. HTTPS 인증서 검증은 끄지 않는다.
- HTTP 실패도 요청 횟수에 포함한다. 리다이렉트·비 JSON·큰 응답은 보류 근거로 남긴다. 전체 시간/횟수 한도를 소진하면 더 보내지 않고 실행을 중단한다. 중단된 실행의 부분 보고서는 저장하지 않는다.
- 인증 헤더와 응답 전문을 보고서에 저장하지 않는다. 응답의 소유자 필드 등이 인증값을 반사해도 결과에서 마스킹한다.
- `ap_eye.scan.scan_target(config, approved=True, environ=...)`가 공통 검사 진입점이다. `findings`에는 API ID·설정 키·실제 경로·객체·정책·판정·두 계정의 근거가 들어 있다. #80은 이 결과를 운영 화면에 연결할 수 있다.
- API ID는 기존 `METHOD 경로` 형식을 유지한다. 호스트를 포함한 인벤토리 병합은 #71, 트래픽 수집은 #69~#73, 분석기 연결은 #76의 범위다. 이 기능의 API 목록은 **설정된 목록**이며 트래픽 관측 결과가 아니다.
- 내장 데모의 `LocalTarget` 생성과 데모 인증값은 `platform_demo`에만 남긴다. 플랫폼이 데모를 import하지 않는다.

## 실제 Memos 재현 테스트

Docker가 실행 중인 환경에서 `src/` 기준으로 실행한다.

```powershell
python -m ap_eye.tests.run_memos_integration --output .runtime/memos54
```

스크립트는 별도의 임시 `neosmemo/memos:0.9.0` 컨테이너와 계정·메모를 만든다. 초기 데이터 준비에만 POST를 쓰고, 제품의 검사 CLI에는 이미 발급된 쿠키를 환경변수로 전달한다. CLI가 보내는 요청은 설정된 GET 10회다. 테스트 종료 시 자신이 만든 컨테이너만 제거한다. 기존 앱·DB·볼륨을 사용하지 않는다.

검사 완료 후 기존 [`cases.jsonl`](../docs/dataset/validation-2026-10-06/cases.jsonl)의 `Memos-011`, `009`, `007`, `008` 네 정답과 결과를 대조한다. 정책을 의도적으로 뺀 다섯 번째 사례는 보류 대조군이다. 출력의 `validation.json`에는 이미지 ID/digest, 정답 경로, 대조 결과, 요청 횟수를 남긴다. 테스트 쿠키와 비밀번호는 저장하지 않는다.

[2026-10-30 실제 검증 결과](../docs/target-connection/2026-10-30-memos/README.md): 정답 4/4 일치, 정책 누락 보류 1건, GET 10회. 이 결과는 연결·판정 재현 증거이며, 36건·96건 전체 평가나 탐지 성능 개선의 증거가 아니다. wger 실제 실행은 이번 검증에 포함하지 않았다.

기존 데모·경계·대시보드·DB 회귀 테스트는 `src/platform_demo`의 `npm test`로 실행한다. PostgreSQL이 없으면 DB 테스트가 건너뜀으로 표시되므로 전체 검증 때는 별도 테스트 DB를 준비한다.
