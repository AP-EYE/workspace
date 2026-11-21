# #214 crAPI ARTEX 요청 원장·게이트웨이·ES 대조

2026-11-22 KST에 격리된 로컬 crAPI에서 실행한 첫 파일럿이다. 이 폴더의 JSON은 요청 본문, 응답 위치 좌표, 인증 토큰, 비밀번호, 차량 PIN·VIN을 제외한 공유용 증거다. 앱 준비용 원본 로그와 비밀값 시드는 로컬에만 보관한다.

## 고정한 실행 범위

| 항목 | 값 |
|---|---|
| 앱 | [OWASP/crAPI](https://github.com/OWASP/crAPI/tree/b5fc307f3e5f875809b095b771108ef342a33724), 소스 `b5fc307f3e5f875809b095b771108ef342a33724`, VERSION `1.1.5` |
| 게이트웨이 | `src/docker-compose.yml`의 `log.js`; 로컬 통합 리비전 `d6b49a37facf8cfbfb766d8c8ce10aa16daf0e7f` + 로거 수정 `48090ae5495a8e9dde5e86c274c36ec12777b68e` |
| 통합 대상 | 당시 미병합 PR #212(Filebeat), #219(쿠키 지문), #221(upstream 지정), #223(인증 지문). 이 파일럿은 해당 변경을 통합한 별도 작업공간에서 실행 |
| ARTEX | 로컬 Qwen3-4B 모델, `artex/2` Worker; 승인된 `GET` 2건, 최대 840초, 외부 모델 API 없음 |
| 실행 ID | `ce9e9157052543318113d5c1` |
| 대상 | `GET /identity/api/v2/vehicle/{carId}/location`의 B 차량 1개 |

합성 계정 A/B와 각자 차량은 게이트웨이를 통해 사전에 만들었다. [실행 전 manifest](pre-run-manifest.json)와 [미리보기](preview.json)에 대상, 비공개 접근 기대, 승인된 GET 2건과 시작 전 시각이 남았다. 이번 ARTEX 실행은 B 본인 토큰으로 B 차량을 조회한 정상 대조 1건과, A 토큰으로 같은 B 차량을 조회한 교차 접근 1건이다. 차량 ID는 운영자가 제공했으며, ARTEX가 공개 게시글에서 ID를 발견하는 절차는 이 파일럿에 포함하지 않았다. [crAPI 공식 챌린지 해설](https://github.com/OWASP/crAPI/blob/b5fc307f3e5f875809b095b771108ef342a33724/docs/challengeSolutions.md#challenge-1---access-details-of-another-users-vehicle)은 이 위치 조회 경로와 다른 사용자 차량의 위치·이름 반환을 설명한다.

## 요청별 독립 정답과 수집 대조

| 역할 | 호출 계정 | 접근 기대 | `X-Request-ID` | 원장 | 게이트웨이 | ES | 결과 |
|---|---|---|---|---:|---:|---:|---|
| 교차 접근 시도 | A | 거부 | `1a85f88116f94f129a69740f0325b343` | 시작+응답 | 1 | 1 | HTTP 200, B 차량 ID·소유자 반환 |
| 정상 대조 | B | 허용 | `9f9a660122a4444d876b76d506354b30` | 시작+응답 | 1 | 1 | HTTP 200, 같은 B 차량 ID·소유자 반환 |

역할과 접근 기대는 사전 계정·객체와 B 계정 주체만 허용한 실험 정책에서 정했다. ARTEX 판정을 정답 생성에 사용하지 않았다. 두 응답 모두 게이트웨이와 ES에서 `response.body.logged=full`이고, `carId`와 `fullName`이 준비한 B 차량·계정과 일치했다. 두 ID에서 원장·게이트웨이·ES의 HTTP 상태는 모두 200이며, Nginx가 별도로 생성한 요청 ID와 타임스탬프도 원본↔ES가 일치했다. 두 요청의 `Authorization` HMAC 지문은 서로 다르고, 비공개 시드의 해당 A/B 토큰으로 재계산한 값과 각각 일치하며 원본↔ES에서도 동일하다. 토큰 원문은 공개 증거에 없다. ES 검색 키는 `ap_eye.request.headers.x-request-id`다. 원본의 `request_id`와 ES의 `http.request.id`는 Nginx ID이며 ARTEX가 넣은 ID가 아니다.

사전 계정·객체·정책은 [scenario.json](scenario.json), 시작 시각은 [run-start.json](run-start.json), 개별 실행 기록은 [request-events.json](request-events.json), 역할·기대 접근은 [request-ids.json](request-ids.json)에 있다. 실제 원본의 비밀 제외 투영값은 [gateway-receipts.json](gateway-receipts.json), ES 문서의 투영값은 [es-receipts.json](es-receipts.json)이다. [actor-proof.json](actor-proof.json)은 시드 토큰↔A/B 인증 지문 결속을 원문 없이 기록한다. 원본·ES 1대1 대조 결과는 [gateway-es-proof.json](gateway-es-proof.json), ARTEX 결과는 [result.json](result.json)에 있다. `result.json`은 대조 전에 생성됐으므로 `gateway_es_match`가 `pending_separate_verification`으로 남아 있고, 대조의 최종 상태는 `gateway-es-proof.json`에 있다. ARTEX는 두 증거를 근거로 `BOLA`를 반환했다. 독립 정답에서도 B만 읽어야 할 합성 비공개 차량을 A가 읽고 B 대상 필드가 반환됐으므로 이 **실행의 교차 접근 성공**으로 기록한다.

`python verify_public.py`는 공개된 원장·원본 투영값·ES 투영값·사전 manifest의 내부 일관성을 다시 계산한다. 원본 로그 전체와 ES 비밀 계정은 공개하지 않으므로, 공개 자료만으로 원본 로그/색인을 직접 재조회할 수는 없다. 접근 권한이 있는 검토자는 각 요청 ID로 원본·ES를 조회하고 `source_line_sha256` 및 ES 문서 ID를 대조할 수 있다.

## 검증 범위와 후속 작업

- 실제 HTTP 2건, 서로 다른 ID 2개, 원장 이벤트 4개, 원본 2건, ES 2건, 누락·중복 0건을 확인했다. 이 수치는 앱 준비·로그인 요청 8건과 별도다.
- 기존 준비 요청 일부는 수정 전 로거가 PIN/VIN을 평문으로 남겼다. 이 로컬 원본·ES 문서는 공유하지 않는다. 이후 로거는 PIN을 `***`, VIN을 HMAC으로 기록한다.
- 이 파일럿은 crAPI 한 경로의 1회 실행이며, 4앱 데이터셋의 완료나 1차 선별기의 재현율·오탐률을 뜻하지 않는다. 나머지 앱·반복 수집과 정상 전용 구간 대조가 필요하다.
- `latest` 이미지 태그를 쓰는 crAPI 공식 Compose의 실제 이미지 digest는 로컬 런타임 manifest에 기록했다. 동일한 결과를 다시 얻으려면 이미지 digest, 게이트웨이 통합 리비전, 모델 리비전을 함께 고정해야 한다.
