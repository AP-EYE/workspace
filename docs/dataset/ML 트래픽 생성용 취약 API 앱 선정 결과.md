# ML 트래픽 생성용 취약 API 앱 선정 결과

#175 ML 1차 선별 모델 학습 데이터를 만들기 위해, 공개 데이터셋(44개+ 전수조사) 대신 **의도적으로 취약하게 만든 교육용 API 앱을 직접 띄워 트래픽을 생성**하는 쪽으로 방향을 바꿨다. 공개 데이터는 "실제 actor 식별자 + 응답 바디"를 동시에 가진 자료가 구조적으로 거의 없어서 전부 탈락했기 때문이다.

이번 작업은 **어떤 앱을 쓸지 고르는 것**이다. 설명만 읽고 고르지 않고, 앱을 직접 Docker로 띄우고 실제 curl로 인증·BOLA를 재현해서 확인했다.

## 고르는 기준 (G1/G2/G3)

후보 전체에 로그인 기능이 있다는 이유로는 합격시키지 않았다. **같은 문서화된 취약 엔드포인트**에서 아래 세 조건을 모두 실측으로 입증해야 통과다.

- **G1 공개 명세**: OpenAPI/Swagger/Postman 등 공개 명세가 저장소에 있고, 선택한 엔드포인트가 명세와 실제 라우트에 일치해야 한다.
- **G2 취약점 문서**: README·challenge·writeup 등이 해당 경로·재현흐름·기대 인가관계를 구체적으로 적어야 한다. 단순 OWASP Top10 카테고리 나열만 있는 건 불충분하다.
- **G3 인증 및 수집**: 해당 경로가 무인증·잘못된 인증은 거부하고, 정상 인증은 검증된 사용자(principal)로 매핑돼야 한다. 그 상태에서 인증된 사용자 A가 다른 사용자 B의 객체에 접근했을 때 JSON으로 구조화된 응답 필드가 실제로 돌아와야 한다(본문 없는 204 응답은 불충족).

## 무엇을 쓰기로 했나

| 앱 | 검증한 엔드포인트 | G1 | G2 | G3 |
|---|---|---|---|---|
| **OWASP/crAPI** | `GET /identity/api/v2/vehicle/{carId}/location` (Challenge 1, BOLA) | PASS | PASS | PASS |
| **Commando-X/vuln-bank** | `GET /api/v1/payments/merchant_id/{id}` (BOLA) | PASS | PASS | PASS |
| **payatu/DVAPI** | `GET /api/getNote?username=` (BOLA) | PASS | PASS | PASS |
| **sr33jih/vulnshop** † | `GET /api/users/:id` (BOLA) | PASS | PASS | PASS |

† G1/G2/G3는 이 저장소 자체로 PASS지만, Slack에서 PM이 말한 "VulnShop"과 동일 저장소인지는 **보류**(동명 저장소 8~10개 존재, PM 확인 필요) — 아래 "최종 정리" 참고.

## 직접 확인한 결과

### OWASP/crAPI

차량 위치·커뮤니티·인증이 서비스로 분리된 다중 마이크로서비스 앱이다. 공식 챌린지 1번(BOLA)을 재현했다.

- 사용자 A, B를 회원가입·로그인시키고 각자 차량을 등록했다.
- 토큰 없음/잘못된 토큰으로 호출하면 401(`Invalid Token`)이 났다.
- A 토큰으로 A의 차량 위치를 조회하면 A의 정보가 정상적으로 나왔다.
- **A 토큰으로 B의 차량 ID를 조회하면 200으로 B의 위치·이름·이메일이 그대로 반환됐다.** B가 커뮤니티 게시글을 쓰면 글 작성자 정보에서 B의 차량 ID가 유출되는 경로도 함께 확인했다.
- 서비스 간 request-id 연계는 없어서, 호출 하나가 identity 서비스 안에서 끝나는 구조라는 것까지 확인했다(서비스 분리 로그 조인이 필요한 시나리오는 아니다).

### Commando-X/vuln-bank

**주의:** #175 핸드오프 문서에 처음 적혀 있던 두 경로(`GET /transactions/{account_number}`, `GET /check_balance/{account_number}`)는 코드에 인증 데코레이터가 전혀 없어 **무인증으로 FAIL** 처리했다. 소스 전체를 다시 훑어 대체 경로를 찾았다.

- 대체 경로는 `GET /api/v1/payments/merchant_id/{id}`다. `X-Merchant-Api-Key`로 인증하고, 쿼리한 merchant_id가 인증된 호출자와 일치하는지는 검사하지 않는다.
  - **공개 명세(G1)**: `static/openapi.json:1539`에 `/api/v1/payments/merchant_id/{merchant_id}` 경로가 그대로 있다.
  - **취약점 문서(G2)**: `README.md:118`("Object-level authorization gaps in merchant payment lookup")과 `README.md:453`("Request another merchant's payment history through `/api/v1/payments/merchant_id/<merchant_id>`")가 이 경로를 구체적으로 지목한다.
- 가맹점 A, B를 가입시키고 각자 API 키를 받았다. 무인증·잘못된 키는 401이었다.
  - **G3 재확인(J4EH00N 리뷰)**: 아래 SQL 인젝션 우회와 별개로, SQLi가 아닌 평범한 틀린 키(`wrong_key_not_sqli_12345`)로도 다시 호출해 401(`Missing or invalid merchant credentials`)을 재현했다. 코드(`merchant_payments.py`의 `get_merchant_from_request`)도 키가 DB에 없으면 그냥 `None`을 반환해 401로 떨어지는 경로라서, SQLi 우회는 "틀린 인증이 거부되지 않는다"는 뜻이 아니라 **특정 페이로드로 인증 자체를 통과하는 별도 결함**이다. G3("무인증·잘못된 인증은 거부")는 그대로 PASS로 본다.
- **A의 키로 A 자신의 merchant_id를 조회하면 결제 내역이 비어 있었고, B의 merchant_id를 조회하면 B의 결제 내역이 그대로 나왔다**(카드번호 전체, 승인코드, 결제상태 포함).
- 응답의 `debug_info.looked_up_by_merchant`는 호출자(A)의 정보이고, 최상위 `merchant_id`가 조회 대상(B)이라서 둘을 비교하면 BOLA가 바로 드러난다.
- 덤으로 API 키 필드에 SQL 문자열 보간이 있어 `' OR '1'='1` 같은 값으로 인증 자체를 우회할 수 있다는 것도 확인했다(`merchant_payments.py`의 `get_merchant_from_request`가 `api_key`를 그대로 SQL에 문자열 보간함, 이번 선정 근거는 아니고 별도 보안 결함으로 기록만 남긴다).

### payatu/DVAPI

- 사용자 A, B를 가입·로그인시키고 각자 note를 게시했다.
- `GET /api/getNote?username=`는 토큰만 검증하고, 토큰 안의 사용자와 쿼리의 `username`을 비교하지 않는다.
- 무토큰은 401(`Authentication failed. No token supplied`)이었다.
- **잘못된 토큰 재확인(J4EH00N 리뷰)**: 서명이 틀린 JWT(`invalid signature`)와 구조 자체가 깨진 토큰 둘 다 401로 거부됐다. 단, 이 경로가 토큰 검증 예외를 그대로 응답 본문에 흘려서 스택 트레이스와 별도 flag(`flag{St4cK_tR4c3_eRR0R}`)까지 노출된다 — 이번 선정 근거와는 무관한 별도 정보노출 결함으로 기록만 남긴다.
- A 토큰으로 `username=A`를 조회하면 A의 note가, **`username=B`를 조회하면 B의 `SECRET-NOTE-OF-B`가 그대로 반환됐다.** `username=admin`으로 조회하면 flag까지 나왔다.
- `Solution/dvapi-solution.md`에 이 흐름(로그인 → username을 타인/admin으로 변경 → 타인 note 획득)이 그대로 문서화돼 있다.

### sr33jih/vulnshop

- Slack에서 PM(심재훈)이 언급한 "VulnShop"과 정확히 같은 저장소인지는 **확인하지 못했다**(동일 이름을 쓰는 GitHub 저장소가 8~10개 있다). 이번에 고른 건 그 중 G1/G2/G3를 실제로 통과시킨 독립 후보다.
- 사용자 alice(id 5), bob(id 6)을 가입·로그인시켰다.
- `GET /api/users/:id`는 토큰만 확인하고 조회 대상 id가 로그인한 사용자와 같은지 검사하지 않는다.
- 무인증은 401(`Access token required`)이었다.
- **잘못된 토큰 재확인(J4EH00N 리뷰)**: 서명·구조가 깨진 토큰으로 호출하면 403(`Invalid token`)으로 거부됐다(무인증의 401과는 상태코드가 다르지만 둘 다 거부).
- **alice 토큰으로 `/api/users/6`을 조회하면 bob의 전체 레코드가 그대로 나왔다**(비밀번호 bcrypt 해시, 신용카드 번호, 이메일, 역할, 전화번호, 주소 포함).
- `VULNERABILITIES.md` §1(BOLA/IDOR)에 이 경로와 예시 요청(`GET /api/users/2`)이 적혀 있다.

## 이번에 쓰지 않는 후보

아래는 #175 핸드오프에서 처음 선정했던 후보 3개와, 추가로 조사한 후보들이다. 전부 실제 Docker로 띄우거나 코드를 추적해서 탈락 사유를 확인했다.

| 후보 | 탈락 사유 |
|---|---|
| Checkmarx/capital | G1 FAIL — 저장소에 OpenAPI/Postman 파일이 없고 외부 CTF 사이트 링크뿐. G2 FAIL — README가 "OWASP Top10 10문제"라고만 하고 경로별 구체 설명이 없다. |
| aligorithm/zero-health | G3(IDOR)는 실제로 재현됐지만 G1 FAIL — 실제 생성된 swagger spec에 `/api/lab-results`가 없다(해당 라우트에 `@swagger` 주석이 없음). G2도 challenges.md가 힌트 수준이라 FAIL. |
| NeuraLegion/brokencrystals | 적격 엔드포인트가 없다. 무인증 enumeration은 제외 대상, `DELETE .../photo`는 204라 본문이 없어 G3 불충족, `/users/me`는 README 설명이 한 줄뿐이라 G2 부족. |
| erev0s/VAmPI | G1·G3는 PASS지만 G2가 상대적으로 약하다(README에 BOLA 표는 있지만 단계별 재현 절차가 없고, 실제 위치는 코드 주석에만 있음). |
| theowni/Damn-Vulnerable-RESTaurant-API-Game | G1·G3는 PASS지만 G2가 가장 약하다(README에 취약점 설명이 전혀 없고, 테스트 코드 docstring 한 줄이 유일한 문서). |
| roottusk/vapi | G1·G3는 PASS지만 G2가 조건부다(README에 설명이 없고 ReDoc 한 줄 + 코드 추론으로만 흐름을 알 수 있음). |
| viksant/vulnerable-web-app ("VulnShop" 대안 후보) | G1·G2는 통과하지만 G3가 조건부다. 실제로 재현된 건 **무인증 IDOR**이고, 인증된 사용자 간 교차접근(A→B)은 찾지 못했다. |
| Juice Shop / DVGA / NodeGoat / railsgoat / pygoat / DVNA / Pixi / VVMA / mutillidae / jorritfolmer/vulnerable-api 등 | 조사 범위에서는 G1(공개 명세와 선택 경로의 일치) 또는 G2(구체적 재현 설명)를 확인하지 못했다. 전부 실행·clone까지 가지는 않았고, 문서·명세 조사 단계에서 보류했다. |

## 최종 정리

- **선정 4개:** OWASP/crAPI, Commando-X/vuln-bank, payatu/DVAPI, sr33jih/vulnshop
- 전부 BOLA(객체 접근 인가위반) 유형이고, 전부 실제 Docker 기동 + curl 재현으로 G1/G2/G3를 확인했다.
- vuln-bank는 핸드오프에 원래 적혀 있던 엔드포인트가 아니라 **대체 엔드포인트로 교체**했다는 점을 꼭 기억해야 한다. 원래 경로로 트래픽을 생성하면 인증 자체가 없어서 actor가 비는 데이터가 나온다.
- sr33jih/vulnshop은 Slack에서 말한 "VulnShop"과 동일 저장소인지 **PM 확인이 아직 필요**하다.
- 이번 작업은 앱 선정까지다. 가상 사용자 시나리오 실행, ES 적재, 피처/ML 학습 연결은 별도 작업이다.

## 근거 자료

조사·재현 스크립트, 사례별 curl 요청/응답 원문은 [`vuln-app-selection-2026-11-21/`](vuln-app-selection-2026-11-21/)에 있다.
