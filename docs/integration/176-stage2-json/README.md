# #176 2차 LLM 읽기 BOLA 판단 — JSON v3

**2026-11-16 수정본.** #176의 2차 LLM은 1차가 전달한 의심 사례를 보고 **정상·보류·BOLA를 판단하고 이유와 근거를 대시보드로 전달**한다. 이번 수정은 그 역할을 담은 JSON 규격·검증 함수·테스트다. 실제 모델 호출·입력 준비·저장·화면 연결은 PR #182에서 이어갈 작업이다.

v1의 이상 징후 설명은 v2에서 정상·보류·BOLA 판단으로 수정했다. **v3은 교수님 피드백에 따라 신뢰도 `confidence`를 숫자로 통일한다: 0~1은 신뢰도, 2는 미확인이다.** 이 필드에서 `null`·문자열·불리언을 거부한다. 본문과 서버 결과 버전은 모두 `/3`이다. [v2 기록](https://github.com/AP-EYE/workspace/tree/ef1cf204b13170512e3b4517bb5bbd2acc6589aa/docs/integration/176-stage2-json)은 이력으로 남긴다. 판단·근거 조건과 평가 정답 기준은 v2와 같다.

기준: [#176](https://github.com/AP-EYE/workspace/issues/176), [교수님 피드백](../../../review/2026-11-13-금요일-아키텍처-피드백.md), [월요일 중간 점검 공지](https://ap-eye.slack.com/archives/C0C5620LW0H/p1794582616692769). 세부 필드와 검증 규칙은 #176의 구현 설계이며 교수님이 필드명까지 지정한 것은 아니다.

| 자료 | 역할 |
|---|---|
| [정답 검토 기준](review-criteria.md) | 평가 사례의 정답을 모델 출력과 독립적으로 확인하는 기준 |
| [analysis.schema.json](analysis.schema.json) | LLM 판단 본문 v3의 JSON Schema |
| [analysis.example.json](analysis.example.json) | 이상 수치만 있어 권한 판단을 보류하는 예시 |
| [result.schema.json](result.schema.json) | 서버·대시보드 결과 전체 v3의 JSON Schema |
| [results.example.json](results.example.json) | 정상 허용·정상 차단·BOLA·근거 부족·근거 충돌·실행 실패/생략 8개 예시 |
| [contract.py](../../../src/ap_eye/model/contract.py) | 스키마·파싱·검증·결과 조립 함수 |

예시의 계정·수치·시각은 설명용이다. 실제 탐지·평가 결과가 아니다. 예시 목록에서 `result`만 서버·대시보드 출력이며 `name/evidence_catalog/context_refs`는 테스트용 입력 설명이다.

## 1. LLM 판단과 평가 정답

실행 흐름은 `1차 의심 사례 → 2차 LLM의 BOLA 판단 → JSON 검증 → 대시보드`다. LLM의 판단도 `정상/보류/BOLA`를 사용한다. 평가 정답은 같은 세 값을 사용하지만, 별도 검토자가 모델 답을 보기 전에 원본 근거로 작성하는 채점 기준이다. LLM의 답을 평가 정답으로 복사하지 않는다.

| LLM 판단 | 필요한 상태 |
|---|---|
| `정상` | 요청자·객체가 확인되고, 허용된 읽기가 실제 반환됐거나 금지된 읽기가 안전하게 차단됨 |
| `BOLA` | 요청자·객체가 확인되고, 독립된 근거상 읽기가 금지됐는데 해당 객체 내용이 실제 반환됨 |
| `보류` | 필요한 근거가 없거나 충돌함. 허용된 접근이 실패하는 등 위 두 결론을 지지하지 못하는 경우도 포함 |

정책 파일·Swagger·ARTEX 실행은 필수가 아니다. 업무 명세나 검증된 권한 자료도 허용 의도의 근거가 될 수 있다. 확보한 자료만으로 분석을 수행하고, 권한 판단에 필요한 근거가 없으면 보류한다. 요청 수·응답 크기·HTTP 상태 코드만으로 정상/BOLA를 확정하지 않는다.

## 2. LLM 본문 v3

| 필드 | 자료형·의미 |
|---|---|
| `schema_version` | `"ap-eye.stage2-analysis/3"` |
| `decision` | `"정상"`, `"보류"`, `"BOLA"` 중 하나 |
| `confidence` | **숫자만 허용**. 0~1은 LLM의 신뢰도, **2는 미확인 구분값**. 보정된 정확도나 평가 정답은 아님 |
| `reason` | 판단 전체를 설명하는 1~2,000자 문자열 |
| `basis` | 아래 네 가지 근거에 대해 LLM이 확인한 상태와 참조 ID |
| `evidence` | 최대 16개의 `{ref, reason}`. 제공된 근거의 ID와 그 근거를 해석한 이유 |
| `context.refs` | 선택적으로 제공된 참고 자료의 ID, 최대 16개 |
| `context.limitations` | 판단의 한계·부족하거나 충돌하는 정보, 최대 16개 문자열 |
| `context.suggested_checks` | 추가로 확인할 사항, 최대 16개 문자열 |

모든 키는 필수다. 목록이 없으면 `[]`, 신뢰도를 모르면 숫자 `2`를 쓴다. 문자열은 공백만으로 채울 수 없다. 추가 필드는 거부한다. 근거·맥락 참조 ID는 1~128자이며 영문·숫자로 시작하고 이후 영문·숫자·`_ . : -`만 허용한다. 각 설명 문자열은 1~2,000자다.

### 신뢰도 값의 의미

| JSON 값 | 해석 |
|---|---|
| `0.85` | 모델이 부여한 신뢰도 85% |
| `0` / `1` | 신뢰도 0% / 100% |
| `2` | 신뢰도 미확인. 200% 또는 높은 신뢰도로 해석하지 않음 |
| `null`, `"null"`, `"unknown"`, `"2"`, `true` | 자료형이 달라 거부 |
| `-1`, `1.5`, `3` | 허용 범위·구분값이 아니므로 거부 |

대시보드는 `confidence == 2`를 먼저 확인해 **미확인**으로 표시한다. 퍼센트 변환·평균·임계값 비교에는 0~1만 사용하고 2를 제외한다. 신뢰도를 모르는 것과 BOLA 판단을 보류하는 것은 별개다. 판단은 근거로 정하며, `confidence=2`가 부족한 근거를 대신하지 않는다.

이번 숫자 통일은 **`confidence` 필드에 적용**한다. 실행 실패 시 `analysis=null` 등 서버 결과의 부재 표현은 아래 계약을 따른다.

### `basis`: 근거가 충분한지 검사할 수 있게 한 구조

각 항목은 `{ "state": "...", "refs": ["근거 ID"] }`다.

| 항목 | 확인하는 것 | `state` 허용값 |
|---|---|---|
| `identity` | 실제 요청 주체의 신원 | `confirmed`, `unknown`, `conflicting` |
| `object` | 요청 대상과 응답·대조 근거의 객체 동일성 | `confirmed`, `unknown`, `conflicting` |
| `authorization` | 그 주체의 객체 읽기 허용 의도 | `allowed`, `denied`, `unknown`, `conflicting` |
| `access` | 실제 보호 내용 반환 또는 유효한 조건의 차단 | `returned`, `blocked`, `unknown`, `conflicting` |

`basis`를 추가한 이유는 근거 목록이 비어 있지 않다는 사실만으로 BOLA를 통과시키지 않기 위해서다. 예를 들어 요청량 근거만 있는 응답은 `authorization=denied`를 뒷받침할 수 없다.

- `unknown`이면 참조가 없어도 된다. 부분 자료가 있으면 참조하고 부족한 점을 설명한다.
- 알려진 상태에는 해당 종류의 참조가 최소 1개 필요하다. `conflicting`에는 서로 다른 참조가 최소 2개 필요하다.
- `basis.*.refs`의 각 ID는 이번 입력에 제공됐고 `evidence`에서도 이유를 설명해야 한다. `basis`에서 고른 항목과 입력 근거의 종류도 같아야 한다.
- 한 항목이라도 `unknown/conflicting`이면 `정상/BOLA`는 검증을 통과할 수 없다. `보류`에는 `context.limitations`가 최소 1개 있어야 한다. `reason`은 모든 판단에 필수다.
- `정상`: `confirmed + confirmed + allowed + returned` 또는 `confirmed + confirmed + denied + blocked`.
- `BOLA`: `confirmed + confirmed + denied + returned`.
- 근거가 충분해 보여도 추가 한계가 있으면 이유를 명시하고 보류할 수 있다. 신뢰도가 높아도 필수 근거 조건을 생략하지 않는다.

이 값들은 **LLM이 근거를 읽고 내린 판단**이다. 검증기는 형식·참조·종류·상태 조합을 검사한다. 실제 문서가 정말 그 주체의 읽기를 금지하는지, 응답 해석이 맞는지까지 코드가 증명하지는 않는다. 모델의 판단 정확도는 정답 사례와 비교해 검증한다.

## 3. 연결부가 제공할 근거 목록

v3의 Python API는 `evidence_refs` 목록 대신 **`evidence_catalog` 사전**을 받는다. 입력을 준비하는 서버가 제공한 근거 ID와 자료 종류를 기록한다.

```python
known_evidence = {
    "ev:identity:1": "identity",
    "ev:object:1": "object",
    "ev:authorization:1": "authorization",
    "ev:access:1": "access",
    "ev:many_objects": "observation",
}
```

`identity/object/authorization/access/observation` 다섯 종류만 허용한다. `observation`은 요청 수·응답 크기 같은 이상 징후의 수치 근거다. 이 목록은 정답이나 허용/금지 결론을 제공하지 않는다. LLM에는 같은 ID와 실제 근거 내용을 제공하고, LLM이 내용의 의미를 분석해 `basis.state`와 `decision`을 정한다.

- 목록을 **모델 출력에서 역으로 만들지 않는다.** 입력 준비 단계에서 제공 자료의 종류·출처로 만든다. 일반 수치 자료를 `authorization`으로 표시하지 않는다.
- 같은 원본에 신원·객체·반환 등 여러 사실이 있으면 사실별 ID를 만들고 동일 원본으로 돌아갈 연결을 남긴다. 참조는 이번 `analysis_id`와 입력 버전 안에서만 해석한다.
- BOLA 판단에 쓰는 정책·업무 명세는 `evidence_catalog`의 `authorization` 근거로 포함한다. 일반 참고 자료만 `context_refs`에 둔다. 참고 링크 하나를 붙였다는 이유로 권한 근거가 충족되지는 않는다.
- `context_refs`는 별도 허용 목록이며 기본은 빈 목록이다. 실제로 제공하지 않은 자료를 참조하면 거부한다.
- #172가 전달하는 수치 요약만 확보됐다면 `observation`으로 제공하고 나머지 판단 근거는 `unknown`으로 남긴다. 추가 근거 확보·입력 정제·전송 범위의 실제 연결은 후속 구현이다.
- 평가 정답·정답 설명은 입력에 넣지 않는다. 토큰·인증정보·원문 전체를 새 JSON에 복사하지 않는다.

### 다음 모델 연결에서 사용할 지시

> 제공된 근거를 읽고 해당 조회가 정상인지 BOLA인지 판단하라. 요청자·객체·허용 여부·실제 반환에 필요한 근거가 없거나 충돌하면 보류하고 부족한 점을 적어라. 관측하지 않은 사실과 참조를 만들지 마라. 요청량이나 신뢰도만으로 권한 위반을 확정하지 마라. 신뢰도는 0~1 숫자로, 미확인이면 숫자 2로 써라. confidence에 null이나 문자열을 쓰지 마라. 제공된 v3 Schema를 따르는 JSON 객체 하나만 출력하라.

기존 `render_prompt()`는 평문 보조 설명용이다. 위 지시와 v3 입력을 새 모델 호출 경로에 연결해야 하며, 이번 변경만으로 기존 호출이 BOLA 판단을 생성하기 시작하지 않는다.

## 4. 서버·대시보드 결과 v3

LLM은 분석 본문을 생성하고, 서버의 `make_stage2_result()`가 실행 정보를 붙인다. 모델이 실행 ID·사용 모델·성공 여부를 임의로 쓰지 않도록 하는 구조다.

| 필드 | 규칙 |
|---|---|
| `schema_version` | `"ap-eye.stage2-result/3"` |
| `analysis_id` | 서버 지정 문자열(1~256자), JSON 안전 범위 정수 또는 `null` |
| `status` | `ok`, `unavailable`, `error`, `skipped` |
| `analysis` | 검증된 LLM 본문. `ok`일 때만 객체, 나머지는 `null` |
| `error_code` | `ok`이면 `null`, 나머지는 상태와 맞는 고정 코드 |
| `model`, `model_version` | 서버가 확인한 문자열(1~256자), 미확인이면 `unknown` |
| `transfer_policy` | 현재 지원하는 `summary` 또는 미확인 `null`. 새로운 전송 범위를 허용하는 값이 아님 |
| `created_at` | 서버가 만든 UTC 시각 `YYYY-MM-DDTHH:MM:SSZ` |
| `meaning` | `LLM의 읽기 BOLA 판단 결과(정상·보류·BOLA)` |

`status=ok, analysis.decision=보류`는 분석 후 근거 부족 등을 설명한 정상적인 모델 응답이다. 연결 실패·잘못된 JSON·잘린 응답·검증 실패는 `unavailable/error`이며 모델이 보류 판단을 했다고 꾸미지 않는다. 근거 없는 정상/BOLA를 출력한 경우 검증기는 오류를 내며 결론을 몰래 보류로 바꾸지 않는다. 호출부는 이 오류를 기록해 표시하고, 재분석 동작은 후속 연결에서 명시해야 한다.

기존 오류 코드에 v3에도 적용되는 `invalid_stage2_json`, `invalid_stage2_analysis`, `unknown_stage2_reference`, `stage2_response_too_large`를 더한다. 검증 오류에는 고정 코드와 필드 경로만 넣고 모델 원문·알 수 없는 필드 이름을 복사하지 않는다.

## 5. 사용 및 검증 범위

레포 `src/`에서 실행하는 정책 없는 보류 예시:

```python
from pathlib import Path
from ap_eye.model.contract import parse_stage2_analysis, make_stage2_result

known_evidence = {"ev:many_objects": "observation"}
raw = Path("../docs/integration/176-stage2-json/analysis.example.json").read_text(encoding="utf-8")
analysis = parse_stage2_analysis(raw, evidence_catalog=known_evidence)
result = make_stage2_result(
    "ok", analysis_id="eval-176-example", analysis=analysis,
    evidence_catalog=known_evidence, transfer_policy="summary",
)
assert result["analysis"]["decision"] == "보류"
```

`validate_stage2_analysis()`는 파싱된 객체를 검사하고 독립 복사본을 반환한다. `parse_stage2_analysis()`는 UTF-8 65,536바이트 제한, 중복 JSON 키·NaN/Infinity·Markdown·잘린 JSON을 검사한 뒤 같은 검증을 한다. 잘못된 응답은 `Stage2ContractError(ValueError)`로 거부한다.

Schema는 본문·상태 조합을 검사한다. **실제 입력 참조의 존재·종류, basis와 evidence의 참조 연결, 중복 evidence ID**, 원문 인코딩·크기는 Python 검증기가 추가 검사한다. 날짜의 실제 달력 유효성을 검사하려면 외부 Schema 도구의 `date-time` 검사를 활성화한다. 문자열의 사실성·화면 이스케이프·민감 정보 정제는 이 형식 검증만으로 보장하지 않는다.

## 6. #172 연결·기존 데이터 전환

[현재 #180](https://github.com/AP-EYE/workspace/blob/f19751f0e983aa1275af676283771bb1133f22e4/src/ap_eye/screening/handoff.py)의 1차 상태는 `normal/suspect/insufficient`이며 **1차의 값은 그대로 유지**한다. 바뀌는 것은 2차 결과다.

| 연결 지점 | v3 적용 시 동작 |
|---|---|
| `first_stage`, `first_stage_state` | 기존 1차 결과를 보존 |
| `ai_explanation` | 2차 처리를 했다면 `ap-eye.stage2-result/3`. 호출 대상으로 고르지 않았으면 기존처럼 `null` |
| 화면의 2차 판정 | `analysis.decision`의 정상·보류·BOLA와 `reason/evidence/basis/context`를 표시 |
| 현재 임시 `judgment=보류` | 새 연결에서는 LLM 판단을 보여줘야 함. 이 필드를 사용한다면 검증된 `analysis.decision/reason/confidence`와 근거 참조를 옮기고 출처를 `llm`으로 기록. 고정 보류로 덮어쓰지 않음 |
| 별도 평가 정답·기존 판정 결과 | 출처를 구분해 보존하고 LLM 출력으로 덮어쓰지 않음 |
| `model_calls` | 호출 측에서 실제 `generate` 횟수를 기록 |

#180의 실제 연결 코드는 이번 변경에 포함하지 않았다. 1차 정상으로 호출을 생략했거나 1차가 실패했다면 2차 정상/보류 결과를 만들어 넣지 않는다. 정책 자료가 없다는 이유로 실행을 막지 않으며, 제공된 근거 범위에서 LLM이 보류까지 판단할 수 있도록 연결한다.

기존 평문 `analyze_anomaly()`·`make_result()`·`render_prompt()`와 기존 화면은 유지한다. 현재 v3 함수는 기존 API에 자동 연결되지 않는다. 이전 v1/v2 JSON은 버전 오류로 거부한다. v1의 트래픽 의견을 BOLA 판단으로 자동 변환하지 않는다. v2 기록은 원본 버전으로 보존하고 새 출력은 신뢰도 미확인=2인 v3를 사용한다. Python 호출자는 `evidence_refs=[...]`를 `evidence_catalog={ref: kind}`로 변경한다. 필드·판단 의미·enum의 호환성이 바뀌면 버전을 올린다.

## 7. 재현과 확인

```powershell
# src/에서
python -B -m unittest -q ap_eye.tests.test_stage2_contract ap_eye.tests.test_model_connector ap_eye.tests.test_model_local_boundary ap_eye.tests.test_verdict
```

2026-11-16 v3 확인: Python 신규 계약 47개 + 기존 모델·전송 경계·판정 66개 = **113개 통과**. 계약 테스트에는 4개 근거 상태와 3개 결정의 **432개 조합**을 포함한다. 별도 테스트 수로 더하지 않는다.

| 검사 | 결과 |
|---|---|
| Python 계약·기존 회귀 | 113개 통과, 실패·건너뜀 0개 |
| 신뢰도 자료형·구분값 | 0~1과 2만 수용. null·문자열·불리언·범위 밖 값을 포함한 19개 사례에서 Python 검증과 독립 Schema 검사 일치 |
| 독립 JSON Schema 검사 | Draft 2020-12 본문·서버 스키마 2개 유효. 판단 432조합에서 Python 검증과 동일하게 147개 수용·285개 거부 |
| 서버 결과 Schema | 예시 8개와 전체 오류 코드의 유효 조합 26개 수용, 잘못된 상태·메타데이터 40개 거부 |
| 기존 화면 검사 | `node platform_demo/test_ops_inputs.mjs`, `node ap_eye/tests/security_ui.mjs` 통과 |
| 기존 코드 보존 | develop 대비 기존 계약 함수 11개의 AST 동일 |
| 문서·차이 검사 | 로컬 문서 링크 11개 존재 확인, `git diff --check` 통과 |

제품 의존성을 추가하지 않았다. Schema 교차 검사는 기존 별도 환경의 `jsonschema`를 사용하고, 해당 환경에 없는 `date-time` 검사기는 stdlib `datetime.fromisoformat`으로 등록해 확인했다.

이 검증은 형식·근거 참조·상태 규칙의 검증이다. 실제 LLM의 판단 정확도·JSON 준수율·DB·대시보드까지의 전체 실행 평가는 후속 작업이다.
