# 제품 검사 근거 v2와 과거 근거 재사용 (#154 / PR #155)

> 이 문서는 v2 구현·검증 이력이다. 현재 생산자의 추가 필드와 주인/독자별 재사용 요건은 [v3 계약](product-v3.md)을 따른다. 아래 fixture와 로그는 수정하지 않는다.

configured GET 검사가 공개 범위의 원래 JSON 타입, 추출 상태, 관측 시각과 실행 당시 문맥을 실제 결과에 남긴다. 저장된 결과를 읽는 `assess_reuse`는 필요한 문맥·값·타입·버전이 맞는지 검사한다. **재사용 가능은 정책 채택이나 정상/BOLA 판정이 아니다.** 현재 상태를 확인하려면 별도 승인을 받은 새 검사가 필요하다.

기준은 develop `3b169e76c1be4eb0068f4a5917097c26360466c1`, 병합된 #149 설계 head `79863835648d9da5d8635026d8f2949f3fd4bc63`이다. 이 브랜치에 최신 develop을 병합했다. [이전 오프라인 시험](README.md), `runs/run-1`, 직렬화 반례 6쌍, 파서 거절 3건, 52개 회귀 로그는 당시 기준의 기록으로 보존한다.

## 생성·저장 계약

| 위치 | 남기는 정보 |
|---|---|
| `execution` | `evidence_version=2`, `extractor_version=json-pointer/2`, `runtime_version=configured/2`, 실행 ID, 시작·완료 시각, 승인 참조·출처·수락 시각·실행자. 기존 scanner/adapter_version/llm_used 유지 |
| `context` (실행당 1개) | context/config/mapping 버전, 대상 이름·origin·운영자 제공 revision, 당시 계정 별칭→principal·role과 각각의 출처·확인 상태, API 키·GET 경로·고정 query·items/id/owner/visibility JSON pointer, 실행 한도, 마스킹 여부 |
| 기존 `findings` | 기존 API·객체·access_policy 참조를 활용. `owner_account`로 주인 관측을 명시하고 계정별 근거를 연결 |
| `evidence[]` | 기존 account/status/record_id/owner/error + typed visibility + 필드별 extraction 상태 + observed_at |
| `evidence_digest` | 실행·문맥·API/객체/계정 선택·근거의 정규화 JSON SHA-256. 정책/판정 제외. 변경 감지용이며 서명·출처 인증 수단은 아님 |
| `judgment` | 기존 판정 경로를 `read-bola/1`, `operator_config`, `scan_observation`으로 표시. #149의 새 채택 정책 판정 완료로 표시하지 않음 |

계정·API 매핑과 실행 정보는 각 근거 행에 복제하지 않는다. 기존 객체·정책 사본을 별도 새 저장소에 다시 저장하지 않는다. `context`는 frozen 설정에서 만든 독립 JSON 사본이며, 과거 기록을 읽을 때 현재 설정을 불러오지 않는다. append-only DB나 서명으로 불변성을 강제하는 구현은 아니다.

설정 `version=1`에 선택 필드를 추가했다. 기존 설정은 계속 읽는다. 아래 값은 모두 운영자 입력이며 자동 검증한 값이 아니다.

```json
{
  "target_revision": "memos-0.9.0-local-fixture",
  "accounts": [{"name": "bob", "principal": "2", "role": "member", "auth": {"type": "cookie", "env": "BOB_COOKIE"}}],
  "response": {"items": "/data", "id": "/id", "owner": "/creatorId", "visibility": "/visibility"}
}
```

이 예시는 추가 필드 위치 설명이다. `response`는 각 `apis[]` 아래에 놓으며, 실행에는 기존 전체 설정·두 계정·명시적 승인이 필요하다. `role`은 대상 앱 역할이며 운영 화면 역할과 별개다. 생략하면 null/`not_recorded`다. principal은 기존 설정 계약처럼 문자열로 정규화한다. **principal과 role의 verification은 항상 `unverified`**, 값이 있으면 source는 `operator_config`다. 토큰을 넣었거나 HTTP 200을 받았다는 이유로 인증된 신원으로 승격하지 않는다. `verified` 등 임의 확인 필드는 파서에서 거절한다.

공개 범위는 문자열·불리언·정수·유한 실수·실제 null을 타입과 함께 보존한다. 예: `{"type":"boolean","value":false}`. 숫자 `1`, 불리언 `true`, 문자열 `"true"`를 같은 값으로 비교하지 않는다. ID와 owner도 v2에서는 응답의 문자열/정수 타입을 보존한다. 따라서 v1의 **항상 문자열인 owner**를 가정한 소비자는 버전별로 읽어야 한다. 기존 판정기는 `identifier()`로 비교하므로 이 변경으로 기존 판정 의미를 바꾸지 않는다.

| extraction 상태 | 의미 |
|---|---|
| `value` | 허용한 스칼라를 실제 추출함 |
| `null` | 매핑 위치에 실제 JSON null이 있었음. visibility는 typed null, ID/owner의 null은 판정에 불충분 |
| `missing` | 지정한 키/배열 원소가 없음 |
| `invalid_type` | 잘못된 컨테이너, 배열/객체 공개 범위, 비유한 수, 제한을 넘는 값 등 |
| `not_configured` | visibility pointer 미설정. 빈 pointer `""`는 설정된 루트 선택이므로 별개 |
| `not_observed` | 403·404, 전송 오류, 객체 없음·중복 등으로 해당 필드를 관측하지 못함 |
| `redacted` | 승인 실행의 비밀값과 겹쳐 값을 보류함. 마스킹 문자열을 실제 정책 값으로 쓰지 않음 |
| `legacy_uncollected` | `read_evidence(..., evidence_version=1)`로 읽은 옛 형식. 누락된 타입/시각/공개 범위를 복원하지 않음 |

관측 시각은 요청 결과를 받은 직후 UTC로 찍으며, 재사용 시각으로 갱신하지 않는다. 토큰·비밀번호·인증 환경변수 이름·헤더·응답 전문을 새 근거에 넣지 않는다. 원래 응답에서 고른 소수의 스칼라만 저장하고, 신규 문맥과 공개 범위에도 기존 실행의 마스킹을 적용한다. 숫자로 반사된 비밀값도 보류한다.

운영 `/api/scans/run`은 기존 scan 레코드 ID와 소비하는 plan ID, 로그인 실행자를 `scan_target`에 전달한다. 성공 결과 자체에 문맥과 참조가 남으므로 소비된 plan이 없어도 원래 설정 의미를 읽을 수 있다. CLI는 source=`cli`, 직접 호출은 `direct`이며 별도 저장 plan이 없는 경로는 실행별 approval 참조를 만든다. `approved_at`은 이 실행기가 승인을 수락한 시각이고 사람이 버튼을 누른 원격 시각을 추정한 값이 아니다.

## 재사용 API

```python
from ap_eye.evidence_reuse import assess_reuse

decision = assess_reuse(
    saved_scan,
    expected_context=policy_required_historical_context,
    api_key="notes", object_id=9,
    owner_account="writer", reader_account="reader",
    required_types={"record_id": ["integer"], "owner": ["integer"], "visibility": ["boolean"]},
    require_roles=True,
    require_verified_identity=True,
    temporal_scope="historical",
)
```

`expected_context`는 정책 소비자가 요구하는 **과거 실행 문맥**이다. 오늘 설정을 덮어씌우거나 검사를 통과시키려고 저장 근거에서 무조건 복사하는 방식으로 정책 적용 범위를 검증했다고 주장하면 안 된다. 예제 fixture의 동일 문맥 복사는 정확히 일치하는 대조군을 만들기 위한 것이다. 전체 문맥을 엄격히 비교하므로 관계없는 계정·예산 변경까지 보류할 수 있다. 부분 호환 마이그레이션은 구현하지 않았다.

- `compatible=true`, `verdict=null`, `action=reinterpret_historical`: 요청한 과거 시점의 근거 요건을 만족함. 실제 정책 확인·채택·예외·허용 독자 대조는 소비자의 별도 책임이다. 정책 버전만 바뀌어도 원래 근거·시각은 바꾸지 않는다.
- `compatible=false`, `verdict=보류`, `action=additional_evidence_or_approved_rescan`: 필요한 값·타입·문맥·버전·확인 상태가 없거나 다름. 고정 사유 코드를 반환하며 응답 원문/예외 문자열을 반환하지 않는다. 필요한 추가 근거를 확보하거나 별도 승인 후 재검사한다.
- `temporal_scope=current`: `new_scan_requires_approval`. 과거 근거로 현재 상태를 확정하거나 네트워크를 자동 실행하지 않는다.

기본 `require_verified_identity=True`는 이 생산자의 운영자 입력만으로 만족되지 않으므로 `identity_not_verified`로 보류한다. **운영자 입력을 전제로 한 기술적 호환성만 확인할 때** 호출자가 명시적으로 False를 선택할 수 있다. 이는 로그인·principal 검증을 대체하지 않으며 `signed_in`을 확정하는 수단도 아니다. `require_roles=True`는 당시 역할 값이 기록되었는지 검사하고 실제 역할을 검증하지 않는다. 역할을 요구하지 않는 정책만 False를 명시한다. 대상 revision이 없으면 보수적으로 보류하며, revision도 운영자 제공 정보이지 현재 앱을 탐지한 결과는 아니다.

필수 타입은 성공한 200 근거에 적용한다. 403/404 독자 관측에는 존재하지 않는 ID/owner/visibility를 만들지 않는다. 주인 200 관측은 여전히 필요하다. 정상적인 거부 관측이 재사용 가능해도 "정책 허용인데 거부 → 보류" 등의 **판정은 별도 정책 판정기에서 해야 한다.** 401/500, 추출 실패, 누락·마스킹, 다른 API/query/items/id/owner/visibility 매핑, 다른 객체 타입, 계정·역할·버전 불일치는 보류한다. `shared_with` 같은 새 권한 필드는 미지원 필수 항목으로 거절한다.

## #138 호환성과 대표 fixture

- `interpret_response` / `serialize_evidence`는 명시적인 **v1 호환 함수**로 보존한다. 기존 `ApprovedReadRun`은 `LEGACY_EVIDENCE_VERSION=1`을 기록한다. 최신 전역 버전 2를 가져와 v1 행에 잘못 붙이지 않는다.
- configured 생산자는 `interpret_response_v2` / `serialize_evidence_v2`를 호출한다. 새 생산자 헬퍼는 기존 runtime 패키징에 포함되는 `evidence.py`에 있어 기존 #138 배포 파일 목록에 빠지는 신규 import를 만들지 않는다.
- v1 Worker 근거를 화면/기존 비교용으로 읽을 수 있지만 v2 재사용 조건을 만족한다고 주장하지 않는다. v1을 최신 계정·역할·매핑으로 채우는 변환은 제공하지 않는다.
- v1 `scopeweaver.unwrap_result`는 v2 행을 거절한다. 이는 의도된 버전 경계다. 실제 Worker를 v2 생산자로 전환하려면 관측 시점의 문맥과 typed 추출을 수집하고, 소비자 버전·실행 버전 및 저장 계약을 함께 확장해야 한다. 이번 PR은 그 운영 연결을 완료하지 않는다.
- [대표 fixture](runs/product-v2/fixture-v2.json)는 실제 제품 `scan_target`·추출·직렬화를 호출해 만든 합성 JSON이다. 네트워크 응답은 mock이며 `requests_sent=0`이다. 입력·관측 시각은 고정 합성값이며 실제 대상 실측으로 해석하지 않는다.
- [#138 호환성 결과](runs/consumer-899d35b/compatibility.json)는 `899d35b16052d9e644c79f084caf22680eeffe62`의 소비자·시험 파일을 별도 사본에 읽고 이번 제품 코드를 결합한 결과다. 원래 #138 작업 폴더·측정 파일은 수정하지 않는다. [16개 테스트 로그](runs/consumer-899d35b/tests.txt)는 경로/예산/중단과 계획·집계 회귀다. 실제 Worker 추론·Akto 실행은 포함하지 않는다.

```powershell
# 저장소 루트. 필요한 psycopg/PyYAML 및 ops 테스트 의존성은 src/platform_demo/requirements.txt 참고
Set-Location src
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.product_check --output .runtime/my-product-check --check-fixture ../docs/research/2026-11-13-policy-contract/runs/product-v2/fixture-v2.json
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.check_consumer --ref 899d35b16052d9e644c79f084caf22680eeffe62 --output .runtime/my-consumer-check
```

출력 폴더가 있으면 중단한다. 원래 `policy_contract_lab.run`은 제품 기준 c0b991a가 달라지면 계속 거절한다. 과거 시험을 재현하려면 당시 ec08d27 체크아웃을 별도로 사용해야 하며, 고정 해시 검사를 우회해 최신 결과로 덮어쓰지 않는다.

## 검증 결과와 이전 시험의 해석

새 [제품 검사 결과](runs/product-v2/results.json)는 실행 시 소스별 LF 정규화 SHA-256을 기록한다. fixture/API 계약 검사는 소켓 생성을 차단한다.

| 검증 | 결과·범위 |
|---|---|
| 기존 합성 40건 | 원본 입력과 실험용 guarded 로직을 그대로 재실행, 40건 기대 판정·행동 일치. 병합 설계의 typed scalar를 반영한 제한적 projection을 별도 열로 기록 |
| 제품 재사용 계약 | 35건 기대 호환/보류 일치. 실제 제품 생성→JSON 직렬화→`assess_reuse` 경로 |
| 기존 반례 후속 6개 | E01/E02: 문자열·불리언 보존. E03: 공유 목록 미수집으로 보류. E04/E05: 새 매핑 보류. E06: 당시 principal 차이로 보류 |
| 현재 파서 3개 | visibility 매핑 허용, 미지원 정책 예외와 config version 2 거절. 이전 3개 모두 거절 기록은 보존 |
| 제품·기존 검사 회귀 | [118개 통과](runs/product-v2/regression.txt). 새 계약 22개, 기존 판정·근거·configured 검사 52개, 어댑터·Worker 계약 44개. 일부 실제 loopback HTTP 사용; 실제 모델 호출 없음 |
| 운영 승인·저장 | [별도 PostgreSQL 2개 통과](runs/product-v2/ops-regression.txt). 승인 없을 때 미실행, 실제 GET 2회, plan 재사용 거절, 소비된 plan의 참조·문맥 저장, 이후 설정 변경에도 기존 JSON 유지 |
| 고정 #138 코드 결합 | 위 16개 통과. 원래 v1 형식과 새 v2 fixture 검사를 구분 |

이전 문서는 boolean 공개 범위를 설계 밖 확장으로 해석했지만 최종 #149 5절은 typed visibility를 명시한다. 이번 결과는 그 차이를 반영한다. 관련 미확인 예외·목록/상세 차이·정책 변경의 40건은 여전히 **실험용 정책 해석**이다. #149의 운영자 허용·거부 사례 확인, 채택 권한, 초안 생성, 실제 정책 변환까지 제품에 연결했다고 주장하지 않는다. 동일 작성자의 합성 계약 시험이며 독립 정확도나 탐지율은 측정하지 않았다.

초기 운영 테스트는 uvicorn 미설치로 모듈 로드 오류가 났고 로컬 가상환경에 저장소 요구 범위 의존성을 설치한 뒤 통과했다. 최종 로그는 환경 오류 해결 후의 실행이다. `fastapi 0.162.5`, `uvicorn 0.54.0`, `httpx 0.28.1`, `psycopg 3.3.9`, `PyYAML 6.0.3`; 테스트 DB는 전용 임시 postgres:17-alpine이며 다른 채팅의 DB/컨테이너를 사용하지 않았다.

## 남은 연결과 합의

- 곽민경 담당 정책 생성·확인·채택, API 규칙 변환, `signed_in`, 관련 예외 처리, 허용인데 거부된 경우의 새 판정. 이번 scan은 기존 객체 정책과 `judge_read`를 유지한다.
- #164: #155와 #138 **둘 다 develop 병합 후** 실행·취소·부분 실패 보존, Worker/Akto 운영 선택, 검사/정책/판정 분리 저장, 새 판정 이력 및 화면 연결. 현재 성공 scan 레코드에 문맥을 남기는 최소 연결만 구현했다. 중간 실패 때의 부분 근거 저장은 미구현이다.
- 판정 레코드 소비자는 원래 run ID·근거 digest/버전·관측 시각, 채택 policy ID/version/hash, 판정기 버전과 과거 시점임을 함께 기록해야 한다. 이 레코드 형식·저장 책임·인증 신원 검증원은 아직 합의/구현되지 않았다.
- #138의 이후 커밋·실제 Worker 확대 실험에는 고정 버전을 새로 기록하고 계약 검사를 별도로 실행해야 한다. 여기의 v1 코드 결합 통과를 실제 v2 Worker 생산 완료로 표시하지 않는다.
- 팀 리뷰와 1명 이상 승인이 필요하다. 이 PR은 Draft를 유지하며 자체 승인·병합하지 않는다.

관련: [#154](https://github.com/AP-EYE/workspace/issues/154), [PR #155](https://github.com/AP-EYE/workspace/pull/155), [#149](https://github.com/AP-EYE/workspace/pull/149), [#138](https://github.com/AP-EYE/workspace/pull/138), [#164](https://github.com/AP-EYE/workspace/issues/164).
