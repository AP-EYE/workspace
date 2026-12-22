# AP-EYE 판정 근거를 Akto BOLA 템플릿에 반영한 소규모 사전 실험 (#383, 2026-12-22)

AP-EYE에서 효과를 확인한 두 근거(응답 속 소유자 비교, API별 공개 범위 정책)를 Akto 템플릿 YAML로 옮겨 #339에서 Akto가 놓친 두 경로에 다시 돌린 기록이다. Akto 엔진(Java)은 고치지 않았다.

**기본 템플릿 3종은 직접 만든 BOLA 사례 3건 중 0건을 잡았다. 소유자 비교 템플릿을 더하자 3건을 모두 잡았고, 공개 프로필 오경고 1건은 엔드포인트 정책 조건을 더해 없앴다. 중간발표 때 고친 템플릿(선정 조건 한 줄 제거)만으로는 1건을 잡고 오경고 1건이 생겼다.**

| 템플릿 조합 | BOLA 탐지 (3건) | 오경고 (정상 4건) |
|---|---:|---:|
| 기본 3종 (`ADD_USER_ID`, `FUZZ_USER_ID`, `REPLACE_AUTH_TOKEN`) | 0 | 0 |
| 기본 3종 + 중간발표 수정 (`MID_NO_PRIVATE_GATE`) | 1 | 1 |
| 기본 3종 + 소유자 비교 (`OWNER_REQ`, `OWNER_RESP2`) | 3 | 1 |
| 기본 3종 + 소유자 비교 + 엔드포인트 정책 (`OWNER_REQ`, `OWNER_RESP2_POLICY`) | 3 | 0 |

조합 안의 템플릿 중 하나라도 경고하면 BOLA로 셌다. 사례 7건, 앱 2개, 사례당 1회 실행이고 놓친 경로를 알고 만든 사례다. 탐지율로 일반화하지 않는다. 논문 결과에는 넣지 않는다(#383 본문).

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
| `APEYE383_OWNER_REQ` | 위 제거에 더해 요청 쿼리에 소유자 키(`username`, `user_id`, `merchant_id` 등)가 있는 요청만 고른다. 오류 제외 단어를 인증 실패 문구로 좁혔다 | 객체와의 관계: 요청 파라미터의 소유자 |
| `APEYE383_OWNER_RESP` | 원본 응답에서 소유자 키와 값을 뽑아 두고(`extract`), 공격자 응답에 같은 소유자 값이 있으면 경고한다. 기본의 유사도 90% 조건은 남겼다 | 객체와의 관계: 응답 속 소유자 |
| `APEYE383_OWNER_RESP2` | `OWNER_RESP`에서 유사도 90% 조건을 뺐다. 소유자 값만으로 판정한다 | 위와 같음. 판정을 유사도가 아니라 소유자로 한다 |
| `APEYE383_OWNER_RESP_POLICY`, `APEYE383_OWNER_RESP2_POLICY` | 각각에 #339 정책의 공개 API(`/api/user/`)를 URL 조건으로 뺐다 | 정책상 허용 여부: `owner_only` |

소유자 키 목록에서 `email`은 뺐다. VulnBank 응답의 `debug_info`가 요청자 이메일을 그대로 돌려줘서 요청자를 소유자로 잘못 읽을 수 있기 때문이다(#309, #375에서 본 함정).

오류 제외 단어에서 뺀 것은 `Error`, `Failed`, `invalid`, `bad request`, `validation error`다. 인증 실패 문구(`Unauthorized`, `Forbidden`, `invalid token` 등)는 남겼다. `ADD_USER_ID`는 원래 `invalid` 대신 `invalid token`을 쓴다.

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
3. **V2, 선정에서 빠짐:** 기본 `REPLACE_AUTH_TOKEN`과 중간발표 수정판은 `response_payload:not_contains`에서 빠졌다. 원본 응답에 실패 결제의 `failed`, `invalid_cvv`가 들어 있어 오류 응답으로 본 것이다. 같은 API라도 목록에 실패 결제가 한 건 섞이면 검사하지 않는다. #339 VulnBank 2,110건이 모두 선정에서 빠진 이유로 유력하지만, #339 원본에 실패 결제가 얼마나 있었는지는 보관 자료에 본문이 없어 확인하지 못했다.
4. **D2, 공개 프로필 오경고:** 소유자 비교만으로는 "남의 객체가 나왔다"까지만 알 수 있고, 그 객체가 공개인지는 모른다. API별 정책을 넣어야 없어진다. 이 조건은 앱마다 다른 설정이다.

### #339과 다른 점

- #339에서 기본 `REPLACE_AUTH_TOKEN`은 공개 프로필 40건에 오경고를 냈지만 이번에는 D2를 건너뛰었다(`private_variable_context`). #339는 같은 API의 요청이 여러 사용자로 많이 들어가 Akto가 `username`을 private 변수로 학습했을 수 있다. 이번에는 사례당 요청 1건이다. 원인은 확인하지 않았다.
- #339에서 `ADD_USER_ID`와 `FUZZ_USER_ID`는 비공개 노트 1,758건을 실행했지만 이번에는 건너뛰었다(`param_context`, `No test requests created`). 같은 이유로 보인다.
- #339에서 기본 3종은 VulnBank를 모두 건너뛰었지만, 이번 V1과 V3에서는 `REPLACE_AUTH_TOKEN`이 실행됐다.

## AP-EYE 근거 중 템플릿으로 옮긴 것과 못 옮긴 것

| AP-EYE 근거 | 템플릿 반영 | 비고 |
|---|---|---|
| 검사 대상: 조회 요청 전체 | 반영. 선정 조건 제거와 오류 제외 단어 축소 | 일반 템플릿으로 가능 |
| 요청자 신원 | 일부. 역할 토큰을 바꿔 보내는 것까지 | 공격자의 사용자 ID를 템플릿에서 직접 참조하는 문법은 찾지 못했다 |
| 객체와의 관계 (소유자 비교) | 반영. 원본의 소유자 값을 뽑아 공격자 응답과 비교 | 응답에 소유자 필드가 있어야 한다. 배열 안의 소유자 키는 선정에서 못 읽었다(V4, 원인 미확인) |
| 정책상 허용 여부 (`owner_only`) | URL 조건으로만 가능 | 앱별 설정이다. 기여용 일반 템플릿에는 넣을 수 없다 |
| 응답 반환 여부 | 반영. 2xx와 소유자 필드가 있는 응답만 | |
| 근거 부족이면 보류 | 반영 못 함 | 템플릿 결과는 경고와 무경고뿐이다. 소유자 필드가 없으면 건너뛰는 정도만 가능 |

## 한계

1. **사례가 적고 골라서 만들었다.** 앱 2개, 7건, 사례당 1회다. 놓친 원인을 알고 만든 사례라 개선 폭이 크게 나온다.
2. **`OWNER_RESP2`는 유사도 조건을 뺐다.** 정상 4건에서는 오경고가 없었지만, 소유자 값이 같은 공유 객체나 응답 형식이 다른 API에서 오경고가 늘 수 있다. 정상 사례를 더 돌려야 한다.
3. **정책 조건은 #339 개발 데이터의 정책을 썼다.** 결과를 보고 정한 설정은 아니지만, 이 앱을 아는 상태에서 넣은 값이다.
4. **템플릿에 앱을 보고 정한 값이 들어 있다.** 아래 세 곳은 다른 앱에서 그대로 맞는다는 보장이 없다.
   - 공개 API URL(`/api/user/`)은 DVAPI에만 맞는 값이다. 오경고 0은 이 값 덕분이다. AP-EYE도 앱별 정책 파일(`policy-observation-config.json`)을 쓰므로 같은 방식을 옮긴 것이지만, 다른 앱에서는 정책을 다시 적어야 한다.
   - 소유자 키 목록은 이름으로 정했다. `merchant_id`는 VulnBank를 알고 넣었고, `email`은 VulnBank의 요청자 이메일 함정을 알고 뺐다. 목록에 없는 이름(`author`, `uid`, `ownerEmail` 등)을 쓰는 앱에서는 소유자를 찾지 못해 다시 미탐이 난다.
   - 오류 판단 단어에서 `Failed`, `invalid` 등을 뺀 것은 VulnBank 결제 응답을 보고 정했다. 다른 앱에서 진짜 오류 응답이 이런 단어로만 오면 오류 응답을 검사 대상으로 볼 수 있다.

   소유자 값 자체(어떤 ID인지)는 실행할 때마다 원본 응답에서 뽑고, 공격자 토큰은 Akto 역할 설정에서 가져온다. 특정 ID나 계정은 템플릿에 적지 않았다.
5. **crAPI와 VulnShop은 돌리지 않았다.** #339에서 기본 템플릿이 이미 잡은 곳이다. 새 템플릿이 기존 탐지를 유지하는지는 확인하지 않았다. 특히 crAPI의 소유자는 응답 `/email`이라 이번 소유자 키 목록으로는 고르지 못한다.
6. **같은 데이터 상태로 두 번 돌렸다.** p1(D1, V1~V4, 4종)과 p2(7건, 9종 전부)의 겹치는 판정은 같았다. 앱 데이터를 다시 만들어 돌린 반복은 아니다.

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

## 다음

- 정상 사례를 늘려 `OWNER_RESP2`의 오경고를 확인한다.
- VulnShop과 crAPI를 넣어 기존 탐지 유지와 VulnShop 장바구니, 주문 목록(#339에서 49건, 45건 중 2건씩 경고)의 변화를 본다.
- 배열 안 소유자 키(V4)와 `email` 소유자(crAPI) 처리를 확인한다.
- 일반 템플릿(`OWNER_REQ`, `OWNER_RESP2`)만 기여 후보로 정리하고, `tests-library` PR은 팀과 교수님 확인 후에 올린다.

## 참고

- Akto 템플릿 문법: https://docs.akto.io/test-editor/concepts/test-yaml-syntax-detailed/conditional-flows.md
- 기여 방법: https://docs.akto.io/test-editor/how-to/contribute-to-test-library.md
- #339 비교와 보관 자료: `docs/akto/rerun-2026-12/` (`yangyu/335-offline-comparison` 브랜치)
- 중간발표 무렵 수정: [../issue-39/test-templates/README.md](../issue-39/test-templates/README.md)
- 구성 E: [../three-way-eval/2026-10-27-E-memos36/README.md](../three-way-eval/2026-10-27-E-memos36/README.md)
