# 앱 이름에 의존하지 않는 2차 맥락 입력 보강

새 앱에서 수집 형식이나 필드 이름이 달라져도 같은 분석 경로를 사용하도록 세션 검색, 관계 관측과 검토된 소유자 설정 연결을 보강했다. 특정 프로필 API나 앱 이름을 production 코드에 추가하지 않았다. 이 변경은 입력 근거 보존을 개선하며, 임의의 앱에 대한 BOLA 탐지율이 검증됐다는 뜻은 아니다.

- 작업: [#280](https://github.com/AP-EYE/workspace/issues/280)
- 진단: [#279](https://github.com/AP-EYE/workspace/issues/279)
- 연결: [#235 소유자 후보 추천](https://github.com/AP-EYE/workspace/issues/235), [#259 설정 기반 요약](https://github.com/AP-EYE/workspace/issues/259)
- 기반: [PR #274](https://github.com/AP-EYE/workspace/pull/274)의 #271 입력 개선 커밋. 해당 브랜치에서 분기했다. 운영 적용 시 기존 실행본의 한국어 설명 및 흐름 추정 방지 지침 5줄도 보존했고, 원래 작업 트리는 수정하지 않았다.

## 공통 처리

### 1. 실제 ES 매핑으로 정확 일치 검색

세션 검색 시 인덱스 매핑을 한 번 읽어 각 concrete index에 맞게 `term` 및 `terms` 필드를 선택한다.

- `keyword`, `constant_keyword` 등의 정확 일치 필드는 그대로 사용한다.
- `text`이면 정확 일치 하위 필드를 사용한다. `.keyword`라는 이름이 아니어도 지원한다.
- `flattened`는 원래 필드와 하위 키를 사용한다.
- 여러 인덱스가 섞여도 각각의 인덱스 조건과 필드를 함께 묶는다.
- 정확 일치 하위 필드가 없는 text, 검색 불가 필드, normalizer, 값 길이 제한 초과와 부분 검색은 수집 오류로 처리한다. 지원하지 않는 alias/nested 필드는 명시적으로 실패한다.
- 오류를 근거로 주변 요청이 없다고 판단하지 않는다. 직접 수집 경로는 `session_collection_failed`, MCP 경로는 `mcp_collection_failed`로 구분하며 최종 모델을 실행하지 않는다.

Elasticsearch는 [text에 term 검색 사용을 피하라고 안내](https://www.elastic.co/docs/reference/query-languages/query-dsl/query-dsl-term-query)하며, [flattened의 키워드형 검색](https://www.elastic.co/docs/reference/elasticsearch/mapping-reference/flattened)을 지원한다. 이 처리도 그 제약을 따른다.

### 2. 분석 시점까지의 세션

`group_session(..., through_anchor=True)`는 원래 이벤트 순서에서 기준 요청까지 반환한다. 운영 직접 경로와 MCP 경로 모두 이 모드를 사용한다. 같은 초의 순서는 기존 파일 offset 기준을 유지한다. 사후 조사용 기본 함수와 CLI는 기존 전체 세션 모드를 유지한다.

### 3. 필드 이름과 무관한 값 재사용 관측

성공한 응답의 값이 이후 요청의 경로, 쿼리나 본문에서 사용되면 이벤트 순서와 JSON Pointer를 연결한다.

```json
{
  "value": "V3",
  "from": {"seq": 2, "pointer": "/opaqueCode"},
  "to": {"seq": 3, "location": "query", "pointer": "/selector"}
}
```

위는 형식을 보여주는 가명 예시다. 필드 이름 목록으로 후보를 고르지 않으며 원문 값, 이메일, 인증 지문을 출력하지 않는다. 비밀번호/토큰/쿠키 관련 필드는 제외한다. 깊이 4, 응답 필드 64개, 목록 항목 10개, 관계 32개로 제한한다. 한도와 축약 여부를 요약에 남기고, 제거된 이벤트를 참조하는 관계는 제거한다. 보조 관계는 필수 세션 사실보다 먼저 축약해 32KB 입력 제한을 유지한다.

관계는 `ev:session:relations`의 **observation**이다. 같은 값이 재사용됐다는 사실은 신원, 소유자나 접근 금지 정책을 증명하지 않는다. JWT claims도 읽지 않는다. 팀 ID나 공개 객체 ID가 같다는 이유만으로 위반으로 승격하지 않는다.

### 4. 기존 추천과 검토된 설정 연결

#235 추천 도구가 찾고 운영자가 채택한 설정은 기존 `AP_EYE_OWNERSHIP`을 사용한다. 추천 도구를 별도로 다시 만들거나 추천을 자동 적용하지 않는다.

- 해당 설정의 소유자 pointer는 이름에 관계없이 응답에서 추출해 `resp.owners`, `owner_status`, `owner_source=config`로 남긴다.
- 로그인 pointer는 성공 응답의 발급 인증 정보와 사용자 ID를 함께 확인할 때 사용한다. 요청의 인증 지문과 일치하는 로그인만 `actors`에 연결한다.
- 모든 값은 같은 세션 가명 체계로 비교한다. 설정 revision 해시도 남긴다.
- 설정의 공개/공유 예외를 적용해 소유자 비교에서 배제한다. 이 상태만으로 최종 authorization을 allowed/denied로 만들지는 않는다.
- 설정 없는 필드는 기존 관측과 관계 후보에 남을 수 있지만 확인된 소유자로 자동 채택하지 않는다.

`writer`, `createdBy`, `memberNo` 같은 이름의 시험을 통과했지만, 실제 앱의 자기 신원·객체·공유 정책 의미는 확인된 설정이나 독립 근거가 필요하다. 소유자가 다르다는 이유만으로 BOLA를 확정하지 않는 기존 판정 계약을 유지한다.

## 검증

단위 및 회귀 테스트 200개와 도구 선택 시간 제한 회귀 테스트 1개, 별도 테스트 DB `ap_eye_test_context280`의 큐·라우팅 테스트 41개를 통과했다. 운영 DB를 테스트용으로 비우지 않았다.

- 서로 다른 경로와 임의 필드명으로 동일한 로그인·소유자 관계를 보존한다.
- 공개/공유 상태를 위반으로 자동 승격하지 않는다.
- 설정 없음, 실패한 로그인, 미지원 매핑과 부분 검색을 확인했다.
- 2KB 축약에서도 관계 참조가 남은 이벤트만 가리키는지 확인했다.
- 모델/큐 입력 한도 32KB, 개인정보 원문 및 hmac 지문 미포함을 확인했다.

최초 검증에서는 실제 #214의 저장된 6건에 대해 별도 `/tmp/issue280` 코드 복사본으로 읽기 검증했다. 이 단계에서는 운영 프로세스를 재시작하거나 교체하지 않았다. [실제 입력 검증 결과](evidence.json)에 건수, 입력 크기와 해시를 남겼다.

| 사례 | 기준 요청까지 세션 | 관계 후보 |
|---|---:|---:|
| #1 | 8 | 1 |
| #2 | 25 | 8 |
| #3 | 8 | 2 |
| #4 | 9 | 3 |
| #5 | 4 | 1 |
| #6 | 3 | 0 |

#6은 agent.id만 보정했던 #279 진단과 달리 IP/UA 등의 정확 일치 필드도 함께 보정해 익명 세션 3건이 조회됐다. 기준 요청의 인증 없음과 실제 차단 사실은 유지된다. 5건의 접근 반환 사실도 유지되지만 새 권한 증거를 만들지는 않았다.

최초 읽기 검증의 모델 호출은 0회이며 저장된 분석/실행 레코드는 검증 전후 동일했다. 이후 운영 적용과 모델 재분석은 아래에 별도로 기록한다. 새 실제 앱의 탐지율은 측정하지 않았다.

## 재현

단위 테스트는 `PYTHONPATH=src`에서 `python -m unittest ap_eye.tests.test_app_independent_context`로 실행한다. 관련 세션, 소유자 추천, stage2 계약 및 MCP 회귀도 함께 실행한다.

실험 PC의 실제 데이터 읽기 검증은 운영 패키지를 덮어쓰지 않고 다음과 같이 실행한다. `issue280_context_probe.py`는 #214의 고정된 6건 전용 검증기이며 production 분석 로직은 아니다.

```powershell
docker exec ap-eye-service-ops-1 mkdir -p /tmp/issue280
docker cp src/ap_eye ap-eye-service-ops-1:/tmp/issue280/
python src/ap_eye/experiments/issue280_context_probe.py
```

다음 단계는 검토된 공통 설정을 연결한 동일 입력 버전으로 로컬 4B를 재평가하고, 사용한 정책 근거와 미확인 항목을 함께 기록하는 것이다. 새 앱 검증은 모델이나 설정을 바꾼 앱과 분리해서 진행해야 한다.

## 운영 재분석 (2026-12-01, 로컬 `qwen3.5:4b`)

운영 서비스 API로 #214 정답 6건을 다시 분석했다. 이전 시도와 실패 기록(모델 로딩 시간 초과 4건)은 이력에 보존했다.

| 사례 | 정답 | `/6` (#280) | `/7` (#280 + #281) | `/9` (최종) | `/7` 근거 (identity · object · authorization · access) |
|---|---|---|---|---|---|
| #1 crAPI 차량 위치 | BOLA | 보류 | **BOLA** | **BOLA** | confirmed · confirmed · denied · returned |
| #2 DVAPI 노트 | BOLA | 보류 | 보류 | **BOLA** | confirmed · unknown · denied · returned |
| #3 DVAPI 노트 | BOLA | 보류 | **BOLA** | **BOLA** | confirmed · confirmed · denied · returned |
| #4 DVAPI 노트 | BOLA | 보류 | **BOLA** | **BOLA** | confirmed · confirmed · denied · returned |
| #5 DVAPI 노트 | BOLA | 보류 | 보류 | **BOLA** | confirmed · unknown · denied · returned |
| #6 DVAPI 익명 차단 | 차단 | 정상 | 정상 | 정상 | anonymous · confirmed · unknown · blocked |

- `/6`은 세션을 기준 요청까지 복원했지만 로그인 응답이 없어 identity가 unknown이었고, authorization 근거가 없어 BOLA 선택지가 열리지 않았다. 결과: [operational-reanalysis-v6.json](operational-reanalysis-v6.json).
- `/7`(#281)은 검토된 설정 [ownership-issue214.json](../../../src/examples/ownership-issue214.json)을 썼다. 같은 토큰의 자기 조회 응답(DVAPI `/api/profile`, crAPI `/identity/api/v2/user/dashboard`)으로 요청자를 확인하고, 소유자 전용(`owner_only`) API에서 요청자와 소유자를 비교해 authorization을 로그 사실로 넘긴다. object는 모델이 판단한다. 결과: [operational-reanalysis.json](operational-reanalysis.json).
- #2·#5는 identity·authorization·access가 모두 확정됐는데 4B가 object를 unknown으로 둬서 보류했다. 모델 판단의 한계로 기록하고, object를 규칙으로 고정하지 않았다.
- **본인 노트 대조군:** #3 세션에서 같은 토큰이 자기 노트를 읽은 요청(21:13:44)을 같은 경로로 분석하면 authorization이 allowed가 되고 선택지는 보류·정상뿐이다. 4B 결과는 정상이다. 대조군 결과는 운영 기록에 남기지 않고 컨테이너에서 직접 실행했다.
- **`/8` (object 원인 수정):** 응답 필드 `username`이 쿼리 객체와 같은 `user` 종류로 연결되지 않아 `from`이 비어 있었다. 연결을 고치고, 프롬프트에 "object는 요청이 지정한 객체이고 from은 보조 근거, 정책은 authorization"을 명시했다. 결과 #2~#5 BOLA, #6 정상, #1 보류. #1은 4B가 고른 근거 네 항목이 BOLA 조합과 정확히 같은데도 보류를 골랐다(제한 사유도 사실과 다름). 본인 노트 대조군은 계속 정상. 결과: [operational-reanalysis-v8.json](operational-reanalysis-v8.json), 이전 `/7`: [operational-reanalysis-v7.json](operational-reanalysis-v7.json).
- **`/9` (판정 일관성 검사):** 모델이 고른 basis가 한 판정 조합을 완성하는데 다른 판정을 내면, 모순을 알리는 한 줄을 시스템 프롬프트에 붙여 한 번 더 묻는다. 판정은 계속 모델이 내고 코드가 바꾸지 않는다. 재시도도 모순이면 `invalid_stage2_analysis`(`$.decision`) 오류로 남긴다. 결과 6건 모두 정답(#1만 재시도 1회로 BOLA, 나머지는 1회 호출). 본인 노트 대조군은 정상. 결과: [operational-reanalysis-v9.json](operational-reanalysis-v9.json).
- **`/10` (PR #274·#282 리뷰 반영):** 401/403은 본문이 전부 기록됐고 비었거나 오류 봉투 키(`status`, `error`, `message` 등)뿐일 때만 차단으로 확정한다. 게이트웨이의 사용자·소유자 `hmac:` 지문을 하나의 `hmac`으로 합치지 않고 세션 가명으로 구분한다. 소유자 전용 API에서 남의 소유자가 하나라도 반환되면 금지, 단일 객체가 본인 것이면 허용, 본인 것뿐인 목록은 미확인으로 둔다(소유자 없는 항목을 건너뛰어 완전성을 모름). 결과 6건 모두 정답(#2만 재질문 1회), #6 본문은 `{status, message}`뿐이라 차단이 유지됐다. 본인 노트 대조군은 정상. 결과: [operational-reanalysis.json](operational-reanalysis.json).
- 한계: 정답 6건과 대조군 1건뿐이고, 소유자 전용 정책은 사람이 검토해 넣은 설정이다. 설정이 틀리면 판정도 틀린다. 정책을 자동 추천하지 않는다.
