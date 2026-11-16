# #176 월요일 중간 점검: JSON v1과 정답 검토 기준

**2026-11-16, #176 담당 양유상: 아래 JSON v1과 [정답 검토 기준 v1](review-criteria.md)을 이번 주 연결·평가의 기준으로 확정한다.** 필드명·자료형·상태·근거 참조 규칙은 이 문서와 `model/contract.py`를 따른다. 이는 #176 담당 산출물의 확정이며 PR 병합 승인이나 #172 연결 구현 완료를 의미하지 않는다.

[슬랙 중간 점검 공지](https://ap-eye.slack.com/archives/C0C5620LW0H/p1794582616692769)의 “#176 JSON 형식 확정”과 [이슈 일정](https://github.com/AP-EYE/workspace/issues/176)의 “정답 검토 기준과 JSON 형식 확정”에 해당한다. 이번 제출은 **기준 문서·JSON Schema·예시·검증 함수·테스트**다. 실제 사례의 독립 정답 검토, 모델 호출 연결, 저장 API·대시보드 전환과 한 사례의 전체 흐름 확인은 #176에 남는다.

| 바로 사용할 자료 | 용도 |
|---|---|
| [정답 검토 기준 v1](review-criteria.md) | 정상·보류·BOLA를 나눌 근거, 검토 순서, 오류 기록 |
| [analysis.schema.json](analysis.schema.json) / [analysis.example.json](analysis.example.json) | LLM이 생성할 본문과 정책 없는 예시 |
| [result.schema.json](result.schema.json) / [results.example.json](results.example.json) | 서버·대시보드 결과와 세 판단·실패·생략의 6개 예시 |
| [contract.py](../../../src/ap_eye/model/contract.py) | 파싱·검증·결과 조립 함수 |

6개 결과 예시의 수치·시각은 형식 설명용이며 실제 실행 기록이 아니다. 각 예시의 `result`만 대시보드에 전달할 JSON이다. 바깥의 `name`, `evidence_refs`, `context_refs`는 예시 이름과 검증용 입력 목록이다.

기준: [#176](https://github.com/AP-EYE/workspace/issues/176), [11/13 피드백](../../../review/2026-11-13-금요일-아키텍처-피드백.md), develop `36453d34731c612b30fef46fdbe985553bbb1791`, [#180의 임시 handoff](https://github.com/AP-EYE/workspace/blob/f19751f0e983aa1275af676283771bb1133f22e4/src/ap_eye/screening/handoff.py).

## 1. 두 종류의 JSON과 작성 주체

| 구분 | 작성 주체 | 역할 |
|---|---|---|
| `ap-eye.stage2-analysis/1` | LLM, 검증 후 수용 | 판단 종류·신뢰도·근거 목록·참고 맥락 |
| `ap-eye.stage2-result/1` | 서버 연결부 | 위 분석을 감싸고 분석 ID·실행 상태·모델 정보·시각 기록 |

모델이 분석 ID나 성공 상태, 사용 모델을 임의로 작성하지 못하도록 나눴다. 모델이 내는 본문에 `status`, `analysis_id`, `model`, `verdict` 같은 추가 키가 있으면 거부한다. JSON 키 이름은 영어로 고정하고, 설명 문장은 한국어 등 문자열로 받는다.

## 2. LLM이 반환할 본문

[검증 가능한 예시 JSON](analysis.example.json)은 정책 없는 의심 사례다. 수치는 계약 시험용 예시이며 성능 근거가 아니다. [배포용 JSON Schema](analysis.schema.json)는 `stage2_analysis_schema()`에서 내보낸 사본이며 테스트가 코드와의 일치를 확인한다.

| 필드 | 자료형·허용값 | 의미 |
|---|---|---|
| `schema_version` | `"ap-eye.stage2-analysis/1"` | 다른 버전은 거부 |
| `decision` | `normal`, `suspect`, `insufficient` | 각각 이상 징후를 확인하지 못함, 검토할 의심 징후, 정보 부족 |
| `confidence` | 0~1 유한 숫자 또는 `null` | 모델이 자기 분석에 부여한 값. 미확인이면 `null`; 검증된 정답 확률이 아님 |
| `evidence` | 최대 16개 객체 배열 | 각 항목은 `ref`와 `reason`만 포함 |
| `evidence[].ref` | 최대 128자 참조 ID | 이번 입력에 서버가 제공한 관측 근거의 ID |
| `evidence[].reason` | 공백뿐이지 않은 1~2,000자 | 이 관측 근거가 판단과 어떻게 연결되는지 |
| `context.refs` | 최대 16개 고유 참조 ID | 제공된 정책·Swagger·ARTEX 등 선택적 맥락의 참조. 없으면 `[]` |
| `context.limitations` | 최대 16개 문자열 | 빠진 정보·해석 한계. 각 1~2,000자 |
| `context.suggested_checks` | 최대 16개 문자열 | 사람이 추가 확인할 사항. 각 1~2,000자 |

모든 키가 필수다. 목록이 없으면 `[]`, 모르는 신뢰도는 `null`로 명시하며 검증기가 누락값을 자동 보충하지 않는다. 참조 ID는 영문·숫자로 시작하고 이후 영문·숫자·`_ . : -`만 허용한다. 본문·URL·인증값 대신 서버가 부여한 불투명 ID를 사용한다.

`normal`과 `suspect`에는 관측 근거가 최소 1개 필요하다. `insufficient`는 근거가 0개여도 되지만 `limitations`에 이유가 최소 1개 있어야 한다. 정책·Swagger·ARTEX의 존재는 성공 조건이 아니다.

### 판단 의미

평가 정답·권한 판정의 **정상 / 보류 / BOLA**와 LLM의 **normal / suspect / insufficient**는 별개다. `normal`은 입력된 관측에서 이상 징후를 확인하지 못했다는 분석 의견이다. 합법적인 접근이라는 뜻이 아니며, `suspect`도 BOLA 확정이 아니다. `confidence` 역시 1차 이상 점수나 권한 판정 신뢰도로 재사용하지 않는다.

최종 권한 판정은 기존 `verdict/read_bola.py` 등의 독립 근거 기반 경로에서 수행하고 `separate_fields()`의 `verdict` 슬롯에 둔다. 정책 없는 이상 탐지와 근거 부족의 보류가 함께 존재할 수 있다. 이번 계약은 기존 판정기를 호출하거나 고치지 않는다.

## 3. 서버가 저장·전달할 결과

`make_stage2_result()`가 다음 키를 고정해서 만든다.

대시보드와 연결부는 [result.schema.json](result.schema.json)을 사용한다. 이 스키마에는 분석 본문도 포함되어 있고, 실행 상태별 본문·오류 코드 조합까지 검사한다.

| 필드 | 자료형·규칙 |
|---|---|
| `schema_version` | `"ap-eye.stage2-result/1"` |
| `analysis_id` | 문자열(1~256자), JSON 안전 범위 정수 또는 `null`. 모델 밖에서 지정 |
| `status` | `ok`, `unavailable`, `error`, `skipped` |
| `analysis` | 위 본문. `ok`일 때만 객체이며 다른 상태에서는 `null` |
| `error_code` | `ok`면 `null`, 다른 상태에는 대응하는 고정 코드 필수 |
| `model`, `model_version` | 서버가 확인한 문자열(1~256자). 미확인은 `unknown` |
| `transfer_policy` | 기존 전송 범위 `summary` 또는 미확인 `null` |
| `created_at` | 서버가 만든 UTC 시각 `YYYY-MM-DDTHH:MM:SSZ` |
| `meaning` | `LLM 상세 분석 의견이며 정상·보류·BOLA 권한 판정이 아님` |

운영 연결 단계에서는 저장된 분석 ID와 입력 버전을 대조해야 한다. 현재 `analysis_id`만으로 바뀌기 전후 입력이 같다고 보증하지 않으며, 이번 계약 함수는 DB나 입력 이력을 조회하지 않는다. `context.refs`는 추가 근거를 가리킬 수 있는 형식이다. 원본 정책·본문 등을 LLM에 전송하도록 허용하는 설정이 아니다.

기존 `ERROR_CODES`는 바꾸지 않고 `STAGE2_ERROR_CODES`가 기존 코드를 포함한다. `error`에만 다음 코드를 추가한다.

| 코드 | 의미 |
|---|---|
| `invalid_stage2_json` | JSON 문법·중복 키·NaN/Infinity·잘못된 인코딩·과도한 중첩 오류 |
| `invalid_stage2_analysis` | 필수 필드·자료형·값·버전·관계 규칙 위반 |
| `unknown_stage2_reference` | 이번 입력에 제공하지 않은 근거 또는 맥락 참조 |
| `stage2_response_too_large` | 원문 UTF-8 65,536바이트 초과 |

`unavailable`은 모델 실행 불가, `error`는 실행 또는 응답 오류, `skipped`는 호출 생략이다. 모델이 실행돼 정보 부족이라고 답한 `status=ok, decision=insufficient`와 구분한다. 호출자가 잘못 전달한 참조 목록은 `invalid_stage2_analysis`이므로, 후속 연결부에서 모델 응답 오류와 입력 준비 오류를 실행 기록으로 구분해야 한다.

## 4. 검증 함수 사용

`src/`에서 다음 코드를 사용할 수 있다. 네트워크·모델·DB 호출은 없다.

```python
from pathlib import Path
from ap_eye.model.contract import parse_stage2_analysis, make_stage2_result

# 서버가 이번 모델 입력에 실제로 제공한 근거 목록에서 만든다.
# 모델이 출력한 참조를 읽어 이 목록을 만들면 안 된다.
known_evidence = {"ev:many_objects"}
raw = Path("../docs/integration/176-stage2-json/analysis.example.json").read_text(encoding="utf-8")
analysis = parse_stage2_analysis(raw, evidence_refs=known_evidence, context_refs=())
result = make_stage2_result(
    "ok", analysis_id="eval-176-example", analysis=analysis,
    evidence_refs=known_evidence, transfer_policy="summary",
)
assert result["analysis"]["decision"] == "suspect"
```

- `stage2_analysis_schema()`: 외부 도구에도 전달할 수 있는 JSON Schema 사본을 반환한다.
- `stage2_result_schema()`: 서버·대시보드 결과 전체의 JSON Schema 사본을 반환한다.
- `validate_stage2_analysis(value, *, evidence_refs, context_refs=())`: 파싱된 객체의 구조·참조를 검사하고 독립 복사본을 반환한다.
- `parse_stage2_analysis(text, *, evidence_refs, context_refs=())`: 응답 크기·JSON 구문을 확인한 뒤 위 검증을 수행한다. Markdown 코드 블록을 벗기거나 잘린 JSON을 임의 복구하지 않는다.
- `make_stage2_result(...)`: 서버 메타데이터와 검증된 본문을 조립한다. 오류·생략 결과에 정상처럼 보이는 분석을 함께 넣으면 거부한다.

검증 실패는 `Stage2ContractError(ValueError)`로 알리며 `.code`와 `.path`만 제공한다. 오류 문구에 모델 본문이나 알 수 없는 필드 이름을 복사하지 않는다. 서버 결과 조립 함수의 잘못된 인수도 `ValueError`로 거부한다. 실제 연결부에서 이를 상태 코드로 변환하는 작업은 다음 단계다.

JSON Schema는 구조를 검사한다. **참조가 이번 입력에 실제로 존재하는지**, 중복 JSON 키, UTF-8 인코딩·원문 크기는 Python 검증 함수로 추가 확인한다. 참조가 존재해도 모델의 설명이 사실이라는 보장은 없으므로 독립 정답·근거 검토는 계속 필요하다. 자유 서술의 사실성·민감 정보 제거·화면 이스케이프를 이 검증기가 대신하지 않는다.

`created_at`의 실제 달력 날짜까지 확인하려면 사용하는 JSON Schema 도구에서 `date-time` 형식 검사를 활성화해야 한다. 정규식은 UTC 표기 모양을 검사하고, 서버 조립 함수는 실제 UTC 시각을 생성한다.

## 5. 기존 코드·#172와의 연결

기존 `analyze_anomaly()`, `render_prompt()`, `make_result()`는 설명문용 계약으로 유지한다. 이번 변경은 기존 API·화면이 새 JSON을 사용하도록 전환하지 않는다. 새 함수는 `ap_eye.model.contract`에서 명시적으로 가져온다.

#180의 `screening-handoff-v0`는 아직 임시 연결이며 이번 PR에서 코드를 바꾸지 않는다. #176 v1로 연결할 때 적용할 필드 대응은 다음과 같이 고정한다. 바깥 `screening-handoff-v0`의 버전 관리는 #172에서 하고, 그 안의 2차 결과가 이번 `ap-eye.stage2-result/1`이다.

| #180 필드 | #176 대응 |
|---|---|
| `first_stage`, `first_stage_state` | 1차 원본 결과를 유지. 2차 `decision`으로 덮어쓰지 않음 |
| `analysis_id` | 서버가 결과 envelope에 전달 |
| `ai_explanation` | 2차 처리 결과가 있으면 `ap-eye.stage2-result/1`. 1차에서 호출 대상으로 고르지 않았으면 기존처럼 `null` |
| `judgment` | 권한 판정 슬롯 유지. 모델 `decision`에서 자동 생성하지 않음 |
| `model_calls` | 호출 측에서 실제 호출 수를 기록 |

근거 참조 ID는 입력을 만드는 쪽이 생성해야 한다. 같은 입력에 대해 규칙·ML·SemIf가 같은 참조 목록을 사용하고, 평가 정답은 입력에 넣지 않는다. `context.refs=[]`가 기본이며 선택적 맥락을 제공할 때만 관련 참조를 허용한다.

### 호출 여부와 화면 표시

| 상태 | #172 → #176 연결 규칙 | 화면 의미 |
|---|---|---|
| 1차 `ok/normal` | 2차 호출하지 않고 `ai_explanation=null` | 1차 이상 징후 없음, 2차 미실행 |
| 1차 `ok/suspect` 또는 `ok/insufficient` | 안전한 수치 요약이 있으면 2차로 전달 | 의심·정보 부족 후보를 유지 |
| 위 후보이나 전달 가능한 관측 수치 없음 | `skipped/skipped_no_signals`, `analysis=null`, 실제 모델 호출 0회 | 분석 자료 부족; 정상으로 바꾸지 않음 |
| 1차 `unavailable/error/invalid` | 1차 상태 보존, `ai_explanation=null` | 1차 실행 실패 또는 잘못된 입력; 정상으로 바꾸지 않음 |
| 2차 `ok` | `analysis.decision/confidence/evidence/context` 표시 | `normal`은 “이상 징후 미확인”, `suspect`는 “의심”, `insufficient`는 “정보 부족” |
| 2차 `unavailable/error/skipped` | `analysis=null`, `error_code`로 사유 표시 | 실행 불가 / 오류 / 생략; `decision=normal`을 만들어 넣지 않음 |

`model_calls`는 실제 `generate` 호출 횟수다. 오류 상태만 보고 호출 횟수를 추정하지 않는다. 기존 평문 `explanation` 응답은 v1로 표시하지 않으며, 전환 전까지 기존 화면 경로를 사용한다. v1을 받는 화면은 버전을 확인하고 자유 서술 문자열을 HTML로 실행하지 않고 텍스트로 표시한다.

### 근거 참조를 만드는 규칙

1. 연결부가 `build_summary()`를 통과한 규칙 이름·유한 수치만 사용한다. 관측값이 없는 규칙은 모델에 보내지 않는다. 각 규칙에 입력 범위 안에서 `ev:<rule>`을 부여한다(예: `ev:many_objects`).
2. 모델 프롬프트와 검증기의 `evidence_refs`에 **동일한 목록**을 제공한다. `ev:` 참조는 해당 `analysis_id`와 입력 버전 안에서 해석하고, 서버에는 원본 관측으로 돌아갈 연결을 남긴다. 참조 ID 자체는 관측 사실이나 권한 위반을 입증하지 않는다.
3. 공통 관측 근거는 비교할 규칙·ML·SemIf에서 같은 ID로 유지한다. 특정 분석기만 만든 신호는 그 출처를 보존하고 다른 분석기의 관측인 것처럼 재사용하지 않는다. LLM에는 평가 정답·정답 이유를 전달하지 않는다.
4. 선택 맥락은 `ctx:<kind>:<id>`를 권장한다. 전달하지 않은 맥락은 참조 목록에도 넣지 않는다. 현재 숫자 요약 경로에서는 `context_refs=()` / `context.refs=[]`가 기본이다. 정책·Swagger·ARTEX 내용의 실제 전달은 별도 연결부가 허용 범위를 정한 뒤 추가한다.

### v1 변경 규칙

모든 필드가 필수이고 추가 키를 거부하므로 필드 추가·삭제·이름 변경, enum 변경, 필드 의미 변경은 새 버전으로 올린다. `/1`을 그대로 두고 의미를 바꾸지 않는다. 설명 문구와 오타만 고치는 경우는 같은 버전을 유지한다. #172 담당자가 이 형식을 기준으로 연결할 수 있도록 Schema와 예시를 같이 제공하며, 인터페이스 조정이 필요하면 #176에서 변경 사유와 새 버전을 기록한다.

## 6. 확인 방법

레포 `src/`에서 표준 라이브러리만으로 계약과 기존 모델·판정 회귀 테스트를 실행한다. 로컬 전송 경계 테스트는 가짜 루프백 HTTP 서버를 사용하며 실제 모델을 호출하지 않는다.

```powershell
python -B -m unittest -v ap_eye.tests.test_stage2_contract ap_eye.tests.test_model_connector ap_eye.tests.test_model_local_boundary ap_eye.tests.test_verdict
```

새 계약 검증 범위는 정책 없음, 세 판단, 근거 누락·잘못된 참조, 잘못된 자료형·범위, 중복 키·잘린 JSON·NaN, 응답 크기, 실행 상태와 본문 일관성, 기존 설명문 형식·권한 판정 분리다. 실제 LLM의 JSON 준수율·탐지 성능·화면까지의 연결 완료를 뜻하지 않는다.

### 2026-11-16 로컬 확인

| 확인 | 결과 |
|---|---|
| 변경 전 기존 모델·전송 경계·권한 판정 테스트 | 66개 통과 |
| 최초 계약 구현 후 위 명령 | 신규 34개 + 기존 66개 = 100개 통과, 실패·건너뜀 0개 |
| 월요일 제출본의 위 명령 | 신규 36개 + 기존 66개 = 102개 통과, 실패·건너뜀 0개 |
| JSON Schema 검사 | 기존 별도 환경의 `jsonschema`로 Draft 2020-12 유효성 확인. 구조 사례 47개에서 Python 검증과 일치 |
| 월요일 제출본의 결과 Schema | 본문·결과 스키마 2개 유효. 예시·전체 오류 코드의 정상 조합 24개 수용, 잘못된 조합·메타데이터 40개 거부. 기존 별도 환경에 `date-time` 검사기가 없어 stdlib `datetime.fromisoformat`을 등록해 검사 |
| 기존 화면 검사 | `node platform_demo/test_ops_inputs.mjs`, `node ap_eye/tests/security_ui.mjs` 통과 |
| 기존 모델 결과 → 실제 `opsExplain()` | `ok/unavailable/error/skipped` 표시, 문자열 이스케이프, viewer 버튼 숨김 확인 |
| 변경 정합성 | `git diff --check` 통과 |
| 기존 함수 보존 | develop 대비 기존 계약 함수 11개의 AST 동일 |

제품 의존성 추가 없이 Python 3.12.10으로 실행했다. 실제 모델·PostgreSQL 연결이나 브라우저 전체 흐름 시험은 이번 계약 변경의 검증에 포함하지 않았다.
