# #182 모델 응답 모순 수정 — 2026-11-17

## 재현으로 확인한 원인

[수정 전 원문 응답](evidence/memos-fix-20261117/baseline/results.json)은 기존 [입력 고정본](evidence/memos-probe-20261117/inputs.lock.json)을 그대로 사용했다. 모델·양자화·digest·온도 0·로컬 Ollama 설정도 같았다. 평가 정답은 모델에 전달하지 않았다.

| 사례 | 수정 전 재현 | 확인된 경계 |
|---|---|---|
| 12: 타인 PUBLIC 메모 | `decision=정상`, `authorization=allowed`, `access=returned`. 요약은 “BOLA 조건이 충족되었으며 … 권한이 거부되었지만 … 정상”이라고 서술 | 판정·구조 검사는 통과했으나 자유 서술 `reason`과 근거 상태의 의미 일치 검사가 없었음 |
| 16: 타인 PRIVATE 메모 노출 | `authorization=denied`, `access=returned`로 근거를 해석하고도 `decision=정상` 선택 | `invalid_stage2_analysis`의 정확한 위치는 `$.decision`. JSON 문법 오류가 아닌 판정·근거 모순이며, 기존 검증기의 거절은 올바름 |

최초 실행의 BOLA 원문은 보존되지 않았으므로 그때의 토큰이나 필드 오류를 소급해서 확정하지 않는다. 이번 동일 입력 재실행에서 같은 오류 코드와 구체적인 모순을 재현했다. 정상 사례도 표현은 조금 달랐지만 같은 모순이 다시 발생했다.

기존 프롬프트는 최종 판단·설명을 근거 상태보다 먼저 출력하도록 구성됐고, 읽기 **허용 의도**와 실제 **반환 결과**의 차이 및 상태별 판정표를 명확히 제시하지 않았다. PUBLIC 입력에도 `protected content`라는 표현이 있었다. 이는 혼동 요인으로 보지만 모델 내부 오류의 단일 원인이라고 단정하지 않는다.

기존 생성 Schema의 조건부 `if/then`도 런타임에서 이 모순을 막지 못했다. [Ollama 문서](https://docs.ollama.com/capabilities/structured-outputs)는 생성 후 검증을 안내하고, [llama.cpp의 Schema 변환 제한](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md#json-schemas--gbnf)은 조건부 제약·`uniqueItems` 등을 지원하지 않는다고 명시한다. 외부 Schema 검증과 생성 문법의 지원 범위를 동일하게 취급하면 안 된다.

## 수정

- 프롬프트에 `authorization=읽어도 되는지`, `access=실제로 읽혔는지`를 구분하고, 신원·객체 확인 아래 `allowed+returned → 정상`, `denied+blocked → 정상`, `denied+returned → BOLA`를 명시했다. 미확인·충돌은 보류한다.
- 생성용 Schema를 공개 저장용 v4 Schema와 분리했다. 입력의 종류별 ref enum과 직접적인 상태 선택지를 사용해 잘못된 종류·없는 근거·빈 확정 근거를 생성 단계부터 제한한다. 자료가 있어도 `unknown`을 선택할 수 있다. 생성 이후의 원래 검증은 유지한다.
- 전체 판정 요약 `reason`은 판정·근거 상태에 맞는 4개의 문장 중 모델이 선택하도록 제한한다. 서버는 선택한 문장과 상태를 대조한다. 불일치는 `$.reason` 오류이며, 판정이나 설명을 조용히 덮어써 성공으로 만들지 않는다. 사례별 상세 해석은 계속 `evidence[].reason`과 `context`에서 모델이 작성한다.
- 재현기 입력의 반환 설명을 `memo content`로 중립화했다. 수정 효과 확인에는 먼저 **중립화 전 원래 입력**을 그대로 다시 사용한다.
- 실패 시 코드 외에 검증기가 정한 필드 위치를 저장한다. 제품 DB에는 실패 원문을 저장하지 않으며, 이번 원문 보존은 비밀값이 없는 합성 시험 자료를 사용한 명시적 재현기에 한정한다.
- 분석기 버전 `ap-eye.stage2-analyzer/2`를 결과 작업 및 중복 호출 식별에 포함한다. 이전 버전의 결과는 이력으로 보존하고, 새 분석기 실행을 과거 결과로 대신하지 않는다. 공개 JSON v4의 필드·의미와 기존 기록은 그대로다.

## 실제 모델 재검증

Qwen3 8B Q4_K_M, digest `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`, 온도 0을 사용했다. 실행 중 로컬 서버의 `/api/tags`와 설정 digest도 대조했다. 외부 LLM API를 사용하지 않았다.

[원래 입력의 수정 후 2회 반복](evidence/memos-fix-20261117/fixed-original/results.json)은 아래와 같다. [입력·소스 식별 기록](evidence/memos-fix-20261117/fixed-original/manifest.json)에서 수정 전·후 입력 파일이 동일함을 확인했다.

| 사례 | 1회 | 2회 | 판정 요약과 근거 |
|---|---|---|---|
| 12: PUBLIC | `ok/정상`, 223.0초 | `ok/정상`, 109.2초 | `allowed/returned`, 허용된 반환을 정상이라고 설명 |
| 16: PRIVATE 노출 | `ok/BOLA`, 214.2초 | `ok/BOLA`, 131.8초 | `denied/returned`, 금지된 반환을 BOLA라고 설명 |

4회 모두 호출 1회씩, 오류 없음, 서버의 판정·요약 교체 없음. 반복은 캐시·장비 영향을 포함하며 별도 사례 수나 탐지 정확도로 계산하지 않는다.

[실제 작업 큐 실행](evidence/memos-fix-20261117/fixed-queue/results.json)은 중립화한 요약의 두 원래 사례와 합성 대조군 두 개를 전용 `*_test` DB에서 처리했다.

| 입력 | 실제 판정 | 핵심 근거 상태 | 시간 | 저장 검증 |
|---|---|---|---|---|
| PUBLIC 반환 | 정상 | `allowed/returned` | 227.5초 | 완료, 새 DB 연결에서 동일 |
| PRIVATE 비소유자 반환 | BOLA | `denied/returned` | 166.9초 | 완료, 새 DB 연결에서 동일 |
| 권한 근거 삭제 | 보류 | `authorization=unknown` | 174.7초 | 완료, 새 DB 연결에서 동일 |
| 같은 주체·객체·버전에 대한 동등한 권한 근거 충돌 | 보류 | `authorization=conflicting`, 서로 다른 ref 2개 | 200.0초 | 완료, 새 DB 연결에서 동일 |

마지막 사례는 “권한 충돌이 발생했으며, 충돌을 해결하는 추가 근거가 없습니다”라는 한계를 남겼다. [최종 교차 확인](evidence/memos-fix-20261117/verification.json)에서 수정 후 총 **8호출**의 기대 판정 일치, 원문 분석과 수용 결과 일치, 독립 JSON Schema 검증, 작업 큐 4건의 실제 DB 값을 다시 확인했다. 정상·BOLA·보류 어떤 결과도 서버에서 다른 판정으로 바꾸지 않았다.

이번 후속 검사는 고정된 HTTP 근거에 대한 **실제 LLM 재실행**이다. 새 Memos HTTP 수집이나 전체 브라우저 경로를 다시 실행한 것은 아니다. 최초 수집부터 브라우저까지의 실행 기록은 [연결 확인서](verification.md)에 별도로 있다.

자동 회귀는 **161개, 실패·오류·건너뜀 0개**였다. 계약·새 생성 제약·연결·작업 저장·로컬 호출 경계·공통 선별 인계를 함께 검사했다. 이전 정상 설명 모순 및 `denied/returned + 정상` 조합을 그대로 재구성해 실패 코드·경로·분석 본문 부재를 검사한다. [회귀 로그](evidence/memos-fix-20261117/regression.txt). Node의 `stage2_ui.mjs`와 `security_ui.mjs`도 통과했다. 이전 전체 714개 검사와 이번 161개를 독립 검사 수로 합산하지 않는다.

재현 명령:

```powershell
# src/ 기준. 원래 입력을 고정한 수정 전/후 비교
python -B -m ap_eye.tests.run_stage2_memos_probe --config <모델-설정.json> --inputs ../docs/integration/176-stage2-json/evidence/memos-probe-20261117/inputs.lock.json --output .runtime/stage2-fixed-original --repeat 2

# 중립화한 요약 + 정책 누락/충돌 대조군, 실제 작업 등록·추론·저장
python -B -m ap_eye.tests.run_stage2_memos_probe --config <모델-설정.json> --controls --database-url <로컬-전용-test-DB> --output .runtime/stage2-fixed-queue
```

누락·충돌 대조군은 고정 원본에서 파생한 **합성 조건 변경**이며 새 Memos HTTP 실측이나 독립 취약점이 아니다. 정답을 프롬프트에 넣거나 보류/오류를 BOLA 탐지 성공으로 계산하지 않는다. 근거별 자유 서술의 모든 사실성까지 이 제약으로 증명하는 것은 아니다.
