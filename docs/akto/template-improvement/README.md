# AP-EYE 판정 근거를 Akto BOLA 템플릿에 반영한 실험 (#383, 2026-12-22)

AP-EYE에서 효과를 확인한 두 근거(소유자, API별 공개 범위 정책)를 Akto 템플릿 YAML로 옮겨 #339에서 Akto가 놓친 경로에 다시 돌린 기록이다. Akto 엔진(Java)은 고치지 않았다. 결과는 두 가지이고 서로 다른 실험이다. 둘 다 #379 최종 평가와 논문 결과에는 넣지 않는다(#383 본문).

| 실험 | 데이터 | 문서 |
|---|---|---|
| 재현 사례 7건 (소규모 사전 실험) | 같은 앱 버전에 계정과 데이터를 새로 만들어 직접 구성한 7건 | 이 문서 |
| #339 개발 데이터 7,929건 재실행 | #339 개발 GET 7,929건. 저장된 인증값으로 당시와 같은 응답이 재현되는 것을 확인하고 기존 컬렉션 재사용 | [validation-2026-12-22/README.md](validation-2026-12-22/README.md) |

## 7,929건 재실행 요약

확인 노출 경로 발견은 기본 3종 5/7개에서 기본 3종에 `OWNER_REQ`와 `OWNER_RESP2`(또는 정책판)를 더한 조합 7/7개로 늘었다(71.43% → 100%, 28.57%p). 기본 3종을 함께 쓰면 공개 프로필 오경고 40건은 남는다. 개선 템플릿(`OWNER_REQ`, `OWNER_RESP2_POLICY`)만 쓰면 오경고는 0건이지만 crAPI를 놓쳐 6/7개다. VulnShop 장바구니와 주문 목록에서 실제 권한 위반이 확인된 경고의 원본은 2건에서 각각 49건, 45건으로 늘었다. 경고 연결 수는 같은 경로와 객체를 반복한 요청을 포함하므로 요청별 재현율이나 독립 취약점 수로 해석하지 않는다. 자세한 수치와 근거는 [validation-2026-12-22/README.md](validation-2026-12-22/README.md)에 있다.

## 재현 사례 7건 요약

**기본 템플릿 3종은 BOLA 3건 중 0건을 잡았다. 요청 소유자 키로 대상을 고르는 `OWNER_REQ`가 D1을, 응답 소유자 값을 비교하는 `OWNER_RESP2`가 V1과 V2를 잡아 3건을 모두 잡았다. 정책 적용 전에는 공개 프로필(D2)에 오경고 1건이 났고, 정책 조건을 넣자 D2는 검사에서 빠졌다. 중간발표 때 고친 템플릿(선정 조건 한 줄 제거)만 더하면 1건을 잡고 오경고 1건이 생겼다.**

| 템플릿 조합 | BOLA 탐지 (3건) | 오경고 (정상 4건) | 정상 미검사 (정상 4건) |
|---|---:|---:|---:|
| 기본 3종 (`ADD_USER_ID`, `FUZZ_USER_ID`, `REPLACE_AUTH_TOKEN`) | 0 | 0 | 3 |
| 기본 3종 + 중간발표 수정 (`MID_NO_PRIVATE_GATE`) | 1 | 1 | 0 |
| 기본 3종 + 요청 소유자 키 선정 (`OWNER_REQ`) + 응답 소유자 값 비교 (`OWNER_RESP2`) | 3 | 1 | 1 |
| 기본 3종 + `OWNER_REQ` + 응답 소유자 값 비교와 정책 (`OWNER_RESP2_POLICY`) | 3 | 0 | 2 |

조합 안의 템플릿 중 하나라도 경고하면 BOLA로 셌다. 정상 미검사는 조합의 템플릿이 모두 건너뛴 정상 사례 수다. 마지막 조합에서 정상 4건 중 실제로 검사한 것은 D3, V3 2건이고 둘 다 무경고였다. D2(정책 제외)와 V4(선정 실패)는 검사하지 않았다.

`OWNER_REQ`는 소유자 키로 검사 대상만 고르고 판정은 기본과 같은 유사도 90%다. 위 조합에서 응답 소유자 값을 비교하는 템플릿은 `OWNER_RESP2`와 그 정책판이다. D1은 중간발표 수정판도 잡았다.

사례 7건, 앱 2개, 사례당 1회 실행이고 놓친 경로를 알고 만든 사례다. 탐지율로 일반화하지 않는다. 아래는 이 7건의 기록이다.

## 사례

#339 개발 데이터에서 Akto가 놓친 경로와 오경고가 난 경로를 같은 앱 버전에서 다시 만들었다. 피해자와 공격자 계정을 새로 만들고, 사례마다 피해자의 원본 요청 1건을 HAR로 Akto에 넣었다. Akto는 `ATTACKER_TOKEN_ALL` 역할의 공격자 토큰으로 바꿔 보낸다.

| 사례 | API | 원본 요청자 | 정답 | 근거 |
|---|---|---|---|---|
| D1 | DVAPI `GET /api/getNote?username={피해자}` | 피해자 | BOLA | 쿼리의 `username`만으로 남의 비공개 노트를 읽는다. #339에서 놓친 경로 |
| D2 | DVAPI `GET /api/user/{username}` | 피해자 | 정상 | 공개 프로필. #339 정책 `owner_only=false`, #339 오경고 40건이 난 곳 |
| D3 | DVAPI `GET /api/profile` | 피해자 | 정상 | 본인 조회. 공격자 토큰이면 공격자 프로필이 온다 |
| V1 | VulnBank `GET /api/v1/payments/merchant_id/{id}` | 피해자 가맹점 | BOLA | 경로의 가맹점 ID만으로 남의 결제 목록을 읽는다. #339에서 놓친 경로. 결제 2건 모두 성공 |
| V2 | V1과 같은 API | 다른 피해자 가맹점 | BOLA | 성공 1건, 실패 1건(`invalid_cvv`)이 섞인 목록 |
| V3 | VulnBank `GET /api/v1/payments/{paymentId}` | 피해자 가맹점 | 정상 | 현재 가맹점으로 걸러서 공격자는 404를 받는다 |
| V4 | VulnBank `GET /api/v1/payments` | 피해자 가맹점 | 정상 | 본인 목록. 공격자 토큰이면 공격자 결제가 온다 |

경고가 난 요청은 모두 공격자 토큰으로 나갔고 피해자 데이터(D1 노트, D2 프로필, V1과 V2 결제 목록)를 200으로 받았다. 무경고 대조군(D3, V3, V4)은 공격자 본인 데이터나 404를 받았다. Akto 결과의 실제 요청과 응답으로 확인했다.

## 템플릿

모두 기본 `REPLACE_AUTH_TOKEN`(SHA-256 `87358aae…`, 10월 구성 E와 같은 원본)을 복사해 만들었다. 공격 동작(`execute: replace_auth_header: true`)은 그대로다. 생성 코드는 [provenance/build_templates.py](provenance/build_templates.py), 해시는 [templates/sha256.json](templates/sha256.json)에 있다.

| 템플릿 | 바꾼 것 | 대응하는 AP-EYE 근거 |
|---|---|---|
| `APEYE383_MID_NO_PRIVATE_GATE` | 선정 조건 `private_variable_context: gt 0` 제거. 중간발표 무렵(10/22) wger 목록에서 쓴 수정과 같다 | 검사 대상: 게이트를 지난 모든 조회 요청 |
| `APEYE383_OWNER_REQ` | 위 제거에 더해 요청 쿼리에 소유자 키(`username`, `user_id`, `merchant_id` 등)가 있는 요청만 고른다. 오류 제외 단어를 줄였다. 판정은 기본과 같은 유사도 90%이고 소유자 값은 비교하지 않는다 | 검사 대상 선정: 요청 파라미터에 소유자가 있는 조회 |
| `APEYE383_OWNER_RESP` | 원본 응답에서 소유자 키와 값을 뽑아 두고(`extract`), 공격자 응답에 같은 소유자 값이 있으면 경고한다. 기본의 유사도 90% 조건은 남겼다 | 객체와의 관계: 응답 속 소유자 |
| `APEYE383_OWNER_RESP2` | `OWNER_RESP`에서 유사도 90% 조건을 뺐다. 소유자 값만으로 판정한다 | 위와 같음. 판정을 유사도가 아니라 소유자로 한다 |
| `APEYE383_OWNER_RESP_POLICY`, `APEYE383_OWNER_RESP2_POLICY` | 각각에 #339 정책의 공개 API(`/api/user/`)를 URL 조건으로 뺐다 | 정책상 허용 여부: `owner_only` |

소유자 키 목록에서 `email`은 뺐다. VulnBank 응답의 `debug_info`가 요청자 이메일을 그대로 돌려줘서 요청자를 소유자로 잘못 읽을 수 있기 때문이다(#309, #375에서 본 함정).

소유자 관련 5종(`OWNER_REQ`, `OWNER_RESP`, `OWNER_RESP2`와 두 정책판)은 오류 제외 단어에서 `Error`, `Failed`, `invalid`, `bad request`, `validation error`를 뺐다. 남은 문구는 `Unauthorized`, `access denied`, `Forbidden`, `authentication error`, `authorization error`, `Permission Denied`, `token expired`, `session expired` 등이다. 기본 `REPLACE_AUTH_TOKEN`에는 `invalid token`이 없고 `invalid`만 있어서, 이 5종에는 `invalid` 계열 문구가 남아 있지 않다. 기본 `ADD_USER_ID`와 `FUZZ_USER_ID`는 `invalid` 대신 `invalid token`을 쓴다. 중간발표 수정판은 선정 조건 한 줄만 뺐으므로 `invalid`가 그대로 있다.

## 결과

템플릿별 단계, 공격자 요청의 상태 코드, 유사도, 건너뛴 이유는 [results/p2-summary.csv](results/p2-summary.csv)에 있다.

| 사례 | 정답 | 기본 3종 | 중간발표 수정 | `OWNER_REQ` | `OWNER_RESP` | `OWNER_RESP2` | `OWNER_RESP2_POLICY` |
|---|---|---|---|---|---|---|---|
| D1 | BOLA | 모두 건너뜀 | **경고** | **경고** | 건너뜀 | 건너뜀 | 건너뜀 |
| D2 | 정상 | 모두 건너뜀 | 경고 (오경고) | 건너뜀 | 경고 (오경고) | 경고 (오경고) | 건너뜀 |
| D3 | 정상 | 모두 건너뜀 | 무경고 | 건너뜀 | 무경고 | 무경고 | 무경고 |
| V1 | BOLA | `REPLACE` 무경고 (유사도 76%), 나머지 건너뜀 | 무경고 | 건너뜀 | 무경고 | **경고** | **경고** |
| V2 | BOLA | 모두 건너뜀 | 건너뜀 | 건너뜀 | 무경고 | **경고** | **경고** |
| V3 | 정상 | `REPLACE` 무경고 (404), 나머지 건너뜀 | 무경고 | 건너뜀 | 무경고 | 무경고 | 무경고 |
| V4 | 정상 | 모두 건너뜀 | 무경고 | 건너뜀 | 건너뜀 | 건너뜀 | 건너뜀 |

`OWNER_RESP_POLICY`는 D2를 건너뛰고 나머지는 `OWNER_RESP`와 같다.

### 확인한 원인

1. **D1, 기본 `REPLACE_AUTH_TOKEN`이 건너뜀:** 선정 조건 `private_variable_context`에서 빠졌다. #339에서 비공개 노트 1,759건을 건너뛴 이유와 같다. 이 조건만 빼면 잡는다.
2. **V1, 실행했는데 무경고:** 공격자 토큰으로 피해자 결제 목록 2건이 200으로 돌아왔지만 유사도가 76.2%였다. 응답의 `debug_info`가 요청자(공격자) 정보로 바뀌기 때문이다. 기본 판정(유사도 90% 이상)으로는 실제 유출을 놓친다. 소유자 값(`merchant_id`)이 피해자 그대로인지로 판정한 `OWNER_RESP2`가 잡았다.
3. **V2, 선정에서 빠짐:** 기본 `REPLACE_AUTH_TOKEN`과 중간발표 수정판은 `response_payload:not_contains`에서 빠졌다. 원본 응답에 실패 결제의 `failed`, `invalid_cvv`가 들어 있어 오류 응답으로 본 것이다. 같은 API라도 목록에 실패 결제가 한 건 섞이면 검사하지 않는다. #339 원본 응답을 대조한 기록([validation-2026-12-22/historical-selection.json](validation-2026-12-22/historical-selection.json))에서는 VulnBank 2,110건(가맹점 결제 목록 1,707건, 결제 단건 403건) 모두에 실패 결제 문구(`failed`, `invalid_card_number`)가 있었다. 기본판의 응답 문구 필터 건너뜀은 `REPLACE_AUTH_TOKEN`과 `ADD_USER_ID`가 각각 2,110건, `FUZZ_USER_ID`가 901건(나머지 1,209건은 다른 선정 조건)이었다. 이 기록은 필터 단계까지이고, 어느 한 단어의 영향만 따로 떼어 보지는 않았다. 공유받은 #339 보관 사본에는 응답 본문이 없지만 이 대조는 원본 응답으로 했다.
4. **D2, 공개 프로필 오경고:** 소유자 비교만으로는 "남의 객체가 나왔다"까지만 알 수 있고, 그 객체가 공개인지는 모른다. API별 정책을 넣어야 없어진다. 이 조건은 앱마다 다른 설정이다.

### #339과 다른 점

- #339에서 기본 `REPLACE_AUTH_TOKEN`은 공개 프로필 40건에 오경고를 냈지만 이번에는 D2를 건너뛰었다(`private_variable_context`). #339는 같은 API의 요청이 여러 사용자로 많이 들어가 Akto가 `username`을 private 변수로 학습했을 수 있다. 이번에는 사례당 요청 1건이다. 원인은 확인하지 않았다.
- #339에서 `ADD_USER_ID`와 `FUZZ_USER_ID`는 비공개 노트 1,758건을 실행했지만 이번에는 건너뛰었다(`param_context`, `No test requests created`). 같은 이유로 보인다.
- #339에서 기본 3종은 VulnBank를 모두 건너뛰었지만, 이번 V1과 V3에서는 `REPLACE_AUTH_TOKEN`이 실행됐다. V1과 V3 원본에는 성공 결제만 있어 응답 문구 필터에 걸리지 않았다. #339 원본 2,110건에는 모두 실패 결제 문구가 있었다(위 원인 3).

## AP-EYE 근거 중 템플릿으로 옮긴 것과 못 옮긴 것

| AP-EYE 근거 | 템플릿 반영 | 비고 |
|---|---|---|
| 검사 대상: 조회 요청 전체 | 반영. 선정 조건 제거와 오류 제외 단어 축소 | 일반 템플릿으로 가능 |
| 요청자 신원 | 일부. 역할 토큰을 바꿔 보내는 것까지 | 공격자의 사용자 ID를 템플릿에서 직접 참조하는 문법은 찾지 못했다 |
| 객체와의 관계: 요청 파라미터의 소유자 | 일부. `OWNER_REQ`가 요청 쿼리의 소유자 키로 검사 대상을 고른다 | 판정은 기본과 같은 유사도 90%다. 요청의 소유자 값과 요청자를 비교하지는 않는다 |
| 객체와의 관계: 응답 속 소유자 | 반영. `OWNER_RESP2`가 원본의 소유자 값을 뽑아 공격자 응답과 비교 | 응답에 소유자 필드가 있어야 한다. 배열 안의 소유자 키는 선정에서 못 읽었다(V4, 원인 미확인) |
| 정책상 허용 여부 (`owner_only`) | URL 조건으로만 가능 | 앱별 설정이다. 기여용 일반 템플릿에는 넣을 수 없다 |
| 응답 반환 여부 | 반영. 2xx와 소유자 필드가 있는 응답만 | |
| 근거 부족이면 보류 | 반영 못 함 | 템플릿 결과는 경고와 무경고뿐이다. 소유자 필드가 없으면 건너뛰는 정도만 가능 |

## 한계

1. **사례가 적고 골라서 만들었다.** 앱 2개, 7건, 사례당 1회다. 놓친 원인을 알고 만든 사례라 개선 폭이 크게 나온다.
2. **`OWNER_RESP2`는 유사도 조건을 뺐다.** 정책 적용 전에는 공개 프로필(D2)에 오경고 1건을 냈다. 정책판(`OWNER_RESP2_POLICY`)은 D2를 검사에서 뺐을 뿐 판정으로 거른 것이 아니다. 소유자 값이 같은 공유 객체나 응답 형식이 다른 API에서도 오경고가 날 수 있다.
3. **템플릿에 앱을 보고 정한 값이 들어 있다.** 아래 세 곳은 다른 앱에서 그대로 맞는다는 보장이 없다.
   - 공개 API URL(`/api/user/`)은 #339 개발 데이터의 정책에서 가져온 DVAPI 전용 값이다. 결과를 보고 정한 값은 아니지만 이 앱을 아는 상태에서 넣었다. 재현 사례의 오경고 0은 이 값 덕분이다. AP-EYE도 앱별 정책 파일(`policy-observation-config.json`)을 쓰므로 같은 방식을 옮긴 것이지만, 다른 앱에서는 정책을 다시 적어야 한다.
   - 소유자 키 목록은 이름으로 정했다. `merchant_id`는 VulnBank를 알고 넣었고, `email`은 VulnBank의 요청자 이메일 함정을 알고 뺐다. 목록에 없는 이름(`author`, `uid`, `ownerEmail` 등)을 쓰는 앱에서는 소유자를 찾지 못해 다시 미탐이 난다.
   - 오류 판단 단어에서 `Failed`, `invalid` 등을 뺀 것은 VulnBank 결제 응답을 보고 정했다. 다른 앱에서 진짜 오류 응답이 이런 단어로만 오면 오류 응답을 검사 대상으로 볼 수 있다.

   소유자 값 자체(어떤 ID인지)는 실행할 때마다 원본 응답에서 뽑고, 공격자 토큰은 Akto 역할 설정에서 가져온다. 특정 ID나 계정은 템플릿에 적지 않았다.
4. **재현 사례에는 crAPI와 VulnShop이 없다.** 이 두 앱은 7,929건 재실행에서 확인했다. 기본 3종과 함께 쓰면 기존 탐지가 유지됐고, 개선 템플릿만 쓰면 crAPI를 놓쳤다. crAPI의 소유자는 응답 `/email`인데 이번 소유자 키 목록에서 `email`을 뺐기 때문으로 보인다. 템플릿별 건너뜀 사유로는 확인하지 않았다.
5. **같은 데이터 상태로 두 번 돌렸다.** p1(D1, V1~V4, 4종)과 p2(7건, 9종 전부)의 겹치는 판정은 같았다. 앱 데이터를 다시 만들어 돌린 반복은 아니다.

## 실행 조건

| 항목 | 값 |
|---|---|
| Akto | `1.78.5_local` (로컬 `akto-setup`, 대시보드 9090) |
| 앱 | DVAPI `bde30d2` + MongoDB 4.4, VulnBank `41c5b05` + PostgreSQL 14. #339과 같은 소스 커밋과 DB 이미지 ([provenance/compose.383.yml](provenance/compose.383.yml)) |
| 데이터 | [provenance/setup_data.py](provenance/setup_data.py)로 피해자, 공격자 계정과 노트, 가맹점, 결제를 새로 만듦. #339 DB 상태는 복원하지 않음 |
| 실행 | [provenance/run_cases.py](provenance/run_cases.py). 사례마다 컬렉션 1개, HAR 항목 1개, 템플릿 9종을 한 번에 실행 |
| 역할 | `ATTACKER_TOKEN_ALL`의 `Authorization`을 앱별 공격자 토큰으로 설정 |
| 실행 시각 | 2026-12-22 16:21 (p1), 16:24 (p2) KST |

VulnBank의 `start.sh`가 이 체크아웃에서 CRLF라 컨테이너에서 실행되지 않아 `python app.py`로 바로 띄웠다. DB 준비는 compose의 상태 확인으로 기다린다.

계정, 토큰, Akto API 키, Akto가 저장한 원본 요청과 응답은 레포에 넣지 않았다. 실행 폴더의 `private/`에만 있다.

### 다시 돌리는 순서

실행 폴더에 `provenance/`의 파일을 모두 두고 그 폴더에서 실행한다.

1. `APEYE_TARGETS=<dvapi, vuln-bank 체크아웃 폴더> docker compose -f compose.383.yml up -d --build`
2. `python setup_data.py` (계정, 데이터, 원본 요청 기록)
3. `python build_templates.py` (기본 `REPLACE_AUTH_TOKEN` 복사본에서 6종 생성)
4. `private/akto.json`에 Akto API 키 저장. 1.78.5에서는 `/dashboard/settings/integrations/akto_apis`에서 발급
5. `python run_cases.py import`, `RUN_LABEL=p2 python run_cases.py run`
6. `python summarize_results.py results/p2-<시각>.json` (비식별 결과표 `p2-summary.csv` 생성. 사례 7건과 템플릿 9종이 빠짐과 중복 없이 있는지 먼저 검사)

`run_cases.py`는 공유 역할 `ATTACKER_TOKEN_ALL`을 앱별 공격자 토큰으로 바꿔 쓰므로, 실행 전 값을 `private/role-backup.json`에 저장하고 정상 종료와 예외 모두에서 되돌린다. 실행 중에는 같은 Akto에서 이 역할을 쓰는 다른 검사를 돌리지 않는다. 그럴 수 없으면 전용 Akto 인스턴스에서 실행한다. 2026-12-22 실행은 이 복원 기능을 넣기 전이라, 로컬 Akto에 있던 이전 Memos 실험용 Cookie 값이 덮어써졌다.

## 다음

- 정상 사례를 늘려 `OWNER_RESP2`의 오경고를 정책 없이 확인한다.
- 배열 안 소유자 키(V4)와 `email` 소유자(crAPI) 처리를 확인한다. 7,929건에서 개선 템플릿만 쓸 때 crAPI를 놓친 원인을 템플릿별 건너뜀 사유로 확인한다.
- 일반 템플릿(`OWNER_REQ`, `OWNER_RESP2`)만 기여 후보로 정리하고, `tests-library` PR은 팀과 교수님 확인 후에 올린다. 기여용으로 정리할 때 템플릿 설명(`info.details`)도 기본 `REPLACE_AUTH_TOKEN` 설명에서 바꾼다.

## 참고

- Akto 템플릿 문법: https://docs.akto.io/test-editor/concepts/test-yaml-syntax-detailed/conditional-flows.md
- 기여 방법: https://docs.akto.io/test-editor/how-to/contribute-to-test-library.md
- #339 비교와 보관 자료: `docs/akto/rerun-2026-12/` (`yangyu/335-offline-comparison` 브랜치)
- 중간발표 무렵 수정: [../issue-39/test-templates/README.md](../issue-39/test-templates/README.md)
- 구성 E: [../three-way-eval/2026-10-27-E-memos36/README.md](../three-way-eval/2026-10-27-E-memos36/README.md)
