# #335 Akto 개발 데이터 실측 파일럿 (2026-12-12)

이 기록은 #289 development의 **VulnShop 확인 노출 GET 2건**으로 수행한 로컬 Akto 파일럿이다. 두 사례는 `/api/cart?user_id=…`와 `/api/orders?user_id=…`에 각각 하나씩 대응한다. **네 앱 11,461건의 요청별 Akto·AP-EYE 성능 비교가 아니다.** 실제 요청 값, 응답 본문, 테스트 계정 비밀번호·토큰을 이 폴더에 넣지 않았다.

## 입력과 설정

- #289 `manifest-v3.json` SHA-256: `647a254d5de0da262a34014aaa74e41ca4c25a30d7c28e6378cee60a8a4304e3`. 두 개발 사례 ID는 [`fuzz-name-variant-pilot.json`](artifacts/fuzz-name-variant-pilot.json)에 기록했다.
- 비공개 원본 로그의 `x-request-id`와 개발 정답의 `request_id`를 연결했다. 보존된 테스트 계정으로 새로 로그인해 원본 요청자의 인증을 재구성했고, 로컬 VulnShop 게이트웨이에서 두 원본의 200 상태를 다시 확인했다. 요청자와 두 대상 ID는 다르다. [전수 원문 해시 대조](replay-preflight.md)에서 `/api/orders` 사례의 응답 바이트는 원본과 같았지만 `/api/cart` 사례는 항목 수와 합계가 달랐다. 장바구니 파일럿 결과를 원본 요청의 탐지 성능으로 채점하지 않는다.
- 같은 HAR을 Akto 컬렉션의 두 API에 import해 수정 전·후에 사용했다. HAR SHA-256은 `22ac951b354bbd0a5e6c6d495b7ed8d51131ba540e9929da9997fd26cf392a2c`. HAR 원본은 `.research-tmp/issue335-live/`에만 있으며 인증 정보를 포함한다.
- Akto `1.78.5_local`. 실제 로드된 기본 YAML SHA-256: `ADD_USER_ID` `08f7e6abdee4817ce9015ea3507d88619fe76b1085e0b55ecfcb2495a9d53827`, `REPLACE_AUTH_TOKEN` `87358aae387b9f36d3e6556bb758dcdc0b41e8ab2123dd65cf7c1613b321d359`, `FUZZ_USER_ID` `bd85d981d6acbebf166f13fead3365085625a6a8eb5b8705985401c1649eb7a1`.
- Akto의 테스트 역할에는 두 대상과 요청자 모두와 다른 보존 계정을 설정했다. 저장된 실행 요청을 확인한 결과, 이 파일럿의 `FUZZ_USER_ID`와 `ADD_USER_ID`는 원본 요청자의 `Authorization`을 유지했다. 따라서 역할 설정만으로 인증 전환이 실행됐다고 간주하지 않는다.

## 기본 BOLA 템플릿 3종

Akto 실행 ID `6b1cf00d9ef2cf76f42f6503`. 아래 결과는 **API별 파일럿 판정**이다. 실행 요청의 `user_id`는 두 원본 대상 ID 사이에서 서로 바뀌었고, 두 응답 모두 200이었다. 자세한 상태와 실행 식별자는 [`stock-three-pilot.json`](artifacts/stock-three-pilot.json)에 기록했다.

| 템플릿 | `/api/cart` | `/api/orders` | 확인한 사유 |
| --- | --- | --- | --- |
| `FUZZ_USER_ID` | 실행·무경고 | 실행·무경고 | 응답 일치율 50%, 42.86%; YAML의 `<10%` 조건 미충족 |
| `ADD_USER_ID` | 실행·무경고 | 경고 1건 | 응답 일치율 50%, 42.86%; YAML의 `<50%` 경계에서 결과가 갈림 |
| `REPLACE_AUTH_TOKEN` | Skip | Skip | `api_selection_filters.private_variable_context` 조건 실패 |

`ADD_USER_ID`의 경고는 Akto가 변형해 보낸 API 요청에 대한 것이다. 이 경고를 원래 개발 사례의 요청별 TP로 자동 변환하지 않았다. 마찬가지로 `FUZZ_USER_ID` 무경고를 전체 개발 데이터의 FN으로 확대하지 않았다.

저장된 Akto `testing_run_result`의 실제 실행 4건은 `originalMessage.requestHeaders`에 HAR의 `X-AP-EYE-Case-ID`가 보존돼 두 파일럿 원본 사례 중 어느 것을 선택했는지 확인할 수 있었다. `REPLACE_AUTH_TOKEN` Skip 2건은 `originalMessage` 자체가 비어 있어 같은 방식으로 연결할 수 없다. 이 파일럿은 API마다 원본 사례가 하나뿐이라 컬렉션·경로로 Skip의 후보를 알 수 있지만, 여러 사례가 한 API에 들어가는 전수 실험에 그대로 일반화하지 않는다.

## 이름 하드코딩 가설

실제 로드된 `FUZZ_USER_ID`의 요청 본문·질의 키 선정 정규식 2곳과 `wordLists.random_ids` 정규식 1곳에 `email`, `merchant_id`, `paymentId`, `creatorId`를 추가한 복제 템플릿을 만들었다. 실행·검증 조건은 유지했다. [수정 YAML](artifacts/ISSUE335_FUZZ_OWNER_NAMES.yaml)의 파일 SHA-256은 `f209187693ed04f538206d4cf5e9133831d8d9c93057ae182d6c1f2d71b50b0d`, Akto가 재직렬화해 로드한 SHA-256은 `dcaf389eaec4d32a0534aaf31877510d54624d4920aad4fbe74c772a849755d4`다.

정적 검사에 사용한 저장소 YAML의 SHA-256은 `95fb0551520c1f9219bf2ed91f24378849f4833aa0142b14bc6d1f29e07f060c`로 Akto 로드본과 다르지만, 이름 판정에 쓰는 정규식 세 문자열은 로드본과 일치함을 확인했다.

같은 컬렉션·HAR에서 기본 실행 `6b1cef279ef2cf76f42f64e5`와 수정 실행 `6b1cef479ef2cf76f42f64f4`를 각각 완료했다. 두 경로 모두 수정 전·후에 요청이 생성되고 200 응답을 받았으며, `FUZZ_USER_ID` 경고는 **0→0건**이었다. 응답 일치율도 `/api/cart` 50%, `/api/orders` 42.86%로 같았다. [전후 실행 결과](artifacts/fuzz-name-pilot-outcomes.json)에 저장했다. 이 두 요청은 원래 `user_id`가 목록에 있어 이름 추가로 새로 선정되는 사례가 아니다.

원본 개발 11,461건을 원본 로그와 연결한 [정적 이름 게이트 검사](artifacts/fuzz-name-gate-audit.json)에서는 확정 GET 읽기 양성 893건 중 수정 전 이름 조건 일치가 crAPI 0/201, DVAPI 199/199, vuln-bank 0/204, VulnShop 47/289였다. 네 앱 모두 이름 추가로 **새로 일치한 양성·음성 요청은 0건**이었다. crAPI·vuln-bank의 채점 대상 GET에는 질의·본문 키가 없었고, 이 정규식은 경로를 검사하지 않는다. 이 검사는 이름 조건만 재현한다. Akto의 인증·응답·후보값·실제 판정은 11,461건에 대해 재현한 값이 아니다.

## 실행상의 주의점과 남은 범위

한 API의 HAR 샘플을 1건 또는 같은 API 샘플 2건만 넣은 예비 실행에서는 Akto 결과가 `No test requests created`였다. Akto 1.78.5의 컬렉션 실행 코드가 API마다 마지막 샘플 1건을 읽는 것을 확인했고, `FUZZ_USER_ID`가 다른 후보 ID를 얻도록 두 API를 같은 컬렉션에 넣자 실제 요청이 생성됐다. 이 예비 실행을 무탐·FN으로 세지 않았다.

이 파일럿은 양성 2건뿐이며 음성 대조군이 없다. 세 템플릿의 요청별 대응 근거, 네 앱 전체 Akto 수정 전·후 결과, AP-EYE 최종 판정, TP·FP·FN·정밀도·재현율은 아직 확보하지 못했다. [비교표](artifacts/comparison.csv)의 세 행은 `not_run`/`NA`를 유지한다. 논문의 완성된 비교 수치로 사용할 수 없다.

로컬 원본·인증 자료를 외부에 배포하지 않고 Akto 결과에는 해시와 실행 ID만 공개했다. 데이터 검증기와 채점기 테스트 결과는 [상위 README](README.md)에 기록했다.
