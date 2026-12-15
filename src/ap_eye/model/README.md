# 공통 모델 연결부 (#95)

#176의 [2차 LLM 읽기 BOLA 판단](../../../docs/integration/176-stage2-json/README.md)은 `stage2.py`에서 기본 로컬 모델을 호출하고, 근거 참조와 판단을 검증한다. 신뢰도는 0~1 또는 미확인 -1이다. 운영 화면은 1차 후보를 자동 분석하여 저장·표시하며 실패는 수동 재시도할 수 있다.

세션 흐름 분석(#215, #216)을 사용할 때는 `stage2.py`가 입력 버전 `ap-eye.stage2-input/2`에 32KB 이내 세션 요약(`collector/session_summary.py`)을 함께 담아 프롬프트가 "정찰 → 인증 → 객체 조회 → 응답" 순서와 `actors`·`from` 연결 관계를 근거로 판단하게 한다. 이때 세션에서 추출되는 카탈로그 참조는 `ev:session:flow`, `ev:session:identity`, `ev:session:object`, `ev:session:access`이며, 독립 정책 근거 없이 `authorization`을 추정하지 않는다. 검토된 읽기 정책은 `read_access=owner_only`(소유자 전용)와 `read_access=authenticated`(인증 사용자 조회 허용)를 구분한다. 키가 없거나 과거 `owner_only=false`인 설정은 미확인으로 유지한다. 검토된 소유자 경로의 마지막 매개변수는 숫자·UUID가 아닌 사용자명도 원문 없이 객체 가명으로 남긴다. ES에서 세션을 묶어 바로 실행·점검하려면 `python -m ap_eye.model.stage2_session <request_id> [--first-stage file.json] [--dry-run]`을 쓴다([세션 요약 형식](../../../docs/research/2026-11-25-세션-요약-형식.md)).

## 2차 판단에 Azure GPT-4.1 mini 선택

범주형 근거의 외부 전송이 허용된 환경에서 [Azure 예시 설정](../../examples/service-stage2-azure.json)을 선택한다. `model`에는 기존 Azure 배포 이름 `ap-eye-41mini`를 넣고, `endpoint`에는 Foundry의 Azure OpenAI 리소스 주소를 넣는다. API 키는 서비스 프로세스의 `AP_EYE_STAGE2_AZURE_API_KEY`로 전달한다.

- 실행 중인 서비스에서는 코드가 반영된 체크아웃에서 `AP_EYE_SERVICE_STAGE2_FILE=./examples/service-stage2-azure.json`을 설정하고 `python scripts/service.py reload-ops`로 백엔드 컨테이너를 갱신한다. Ollama로 돌아갈 때는 두 환경 변수를 해제하고 같은 명령을 실행한다.
- Python에서 평가할 때는 `AP_EYE_STAGE2_CONFIG`에 Azure 설정 파일의 절대 경로를 지정한다.
- 2차 모델 호출이 필요한 경우 신원·객체·인가·접근 결과의 범주값과 고정 근거 참조만 전송한다. 자유서술 근거와 상세 세션 흐름은 로컬에 둔다. 범주형 근거만으로 인가를 판단하기 어려운 사례는 보류가 될 수 있다.
- 결과에는 배포 이름과 `transfer_policy=categorical_summary`가 남는다. 로컬 로그 사실로 결론이 나면 모델 호출 없이 결과를 저장한다. Azure 호출은 [Responses API](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses)의 구조화 응답을 기존 판단 규격으로 다시 검증한다.

## 기존 평문 설명 경로

이상 징후가 뜬 트래픽 구간을 모델에게 **말로 설명**하게 한다. 아키텍처 5장(AI 보조 분석과 결과 관리)의 "공통 모델 연결부 → 2차 LLM 상세 분석"에 해당한다. **설명은 보조 자료이고 BOLA 판정이 아니다.** 판정은 `../verdict/read_bola.py`가 요청 근거로 따로 한다.

두 가지를 관례가 아니라 **코드로 강제**한다.

1. **데이터 범위.** 모델로는 허용 목록으로 다시 만든 **요약**만 나간다. 요청·응답 본문, 인증값·헤더, 원시 객체 ID는 요약에 넣지 않으므로 호출자가 더 많은 필드를 넘겨도 전송되지 않는다. 관측값·기준값은 **유한 숫자만** 남기고 나머지는 버린다.
2. **설명 ≠ 판정.** 결과에는 `explanation`(모델의 말)만 있고 `verdict` 키가 없다. 한 레코드에 같이 둘 때는 `separate_fields`로 다른 키에 담는다.

## 코드 구조

| 파일 | 역할 |
|---|---|
| `contract.py` | 전송 요약 구성(`build_summary`, 데이터 범위 강제), 프롬프트 렌더(`render_prompt`), 설명의 마크다운 제거(`clean_explanation`), 결과 형식(`make_result`), 설명·판정 분리(`separate_fields`). |
| `connector.py` | 설정 로드·검증(`load_config`), 백엔드 선택(`default_backend`), 이상 징후 분석(`analyze_anomaly`). 예외를 던지지 않고 `unavailable`/`error` 결과로 바꾼다. |
| `backends/ollama.py` | 로컬 Ollama HTTP API 호출(`OllamaBackend`, stdlib `urllib`). 연결 실패·시간 초과는 `ModelUnavailable`로 올린다. |
| `config.json` | 백엔드·모델·엔드포인트·타임아웃·전송 범위 설정. |

흐름: **이상 징후 → `build_summary`(범위 강제) → `render_prompt` → 백엔드 `generate` → 결과(`explanation`/`status`)**. 백엔드는 주입 가능해서 테스트는 모델 없이 돈다.

프롬프트는 요약 수치만 쓰되, 관측값과 기준값의 비교(높음·낮음, 몇 배)를 코드가 미리 계산하고 지표의 한글 뜻과 기본 규칙의 뜻을 같이 준다. 비율은 퍼센트로, 초 단위 지표는 "초"를 붙여 주고, 기준값이나 관측값이 0이거나 나눗셈이 넘치는 극단값이면 배율 없이 높음·낮음만 적는다. 소형 모델이 배율을 틀리게 계산하거나(1.0 대 30.0을 "절반") 요청 간격을 "응답 지연"으로 읽었기 때문이다(#142). 형식 예시 문장은 넣지 않는다(qwen2.5:3b가 그대로 베꼈다). 모델 답의 `**`·`#`·`` ` ``·목록 기호·줄 머리 번호는 `clean_explanation`이 지운다. 규칙을 바꾸면 `contract.py`의 `RULE_MEANINGS`도 같이 고친다. 실제 모델 설명은 `../tests/check_explanations.py`로 확인하고, 전후 비교는 [`../../../docs/model-local-setup.md`](../../../docs/model-local-setup.md)의 "설명 보완"에 있다.

## 왜 로컬 + Ollama (런타임 선택)

**로컬 우선**은 두 가지로 사실상 정해진 결정이다.

- 아키텍처 5장이 **로컬 모델 우선**을 명시한다.
- 연구 범위가 **데이터 외부 반출 불가**다. 외부 API는 요약값이라도 기기 밖으로 나가지만, 로컬은 아무것도 내보내지 않는다.

**런타임으로 Ollama**를 고른 근거는 "우리가 익숙해서"가 아니라 **서비스가 놓일 환경(데이터를 밖에 못 내보내는 온프렘 운영 현장)에서 실제로 쓰이는 도구**라는 점이다. 2026년 기준 Ollama는 개발자·프라이버시 중심 사용자가 로컬 LLM을 돌릴 때 기본으로 고르는 사실상 표준 런타임으로 꼽힌다. 대규모 프로덕션 서빙은 보통 vLLM으로 넘어가지만, 온프렘 프로토타입에는 Ollama가 맞다. 더해서 표준 HTTP API(`/api/chat`)라 **stdlib `urllib`만으로** 붙어 의존성이 없다. 근거·설치는 [`../../../docs/model-local-setup.md`](../../../docs/model-local-setup.md)에 출처와 함께 정리했다(2차 자료가 섞여 미검증 수치는 인용하지 않았다).

무료 외부 API(예: Gemini, Groq)는 `backends/`에 백엔드를 추가하고 `config.json`의 `backend`만 바꾸면 붙지만, **외부 전송은 데이터 외부 반출 제약을 먼저 확인**해야 한다.

## 모델 선택 (비교로 고름)

"있던 것"을 그대로 쓰지 않고, 한국어가 되고 CPU에서 돌 만한 소형 instruct 모델들을 **실제로 돌려 비교**해 기본값을 정한다(비교 스크립트: `../tests/compare_models.py`). 기준은 ① 준 수치에 충실한가 ② 한국어가 읽을 만한가 ③ 설명이 판정(정상/보류/BOLA)을 말하지 않는가, 그리고 CPU 지연이다. 비교 결과와 선택 근거는 [`../../../docs/model-local-setup.md`](../../../docs/model-local-setup.md)의 "모델 선택"에 적는다. **정식 성능 수치 주장이 아니라 기본값 1개를 고르기 위한 비교**이며, 임베딩 전용 모델(`bge-m3` 등)은 설명 생성에 쓰지 않는다.

## 설정 (`config.json`)

| 키 | 뜻 |
|---|---|
| `backend` | 지금은 `"ollama"`만 |
| `model` | Ollama 모델 이름 (`ollama list`로 확인) |
| `endpoint` | Ollama 주소. 기본 `http://localhost:11434` |
| `timeout_seconds` | 한 번 호출의 제한 시간. 넘으면 `unavailable` |
| `temperature`, `max_output_tokens` | 생성 옵션 |
| `decision_repetitions` | `1` 또는 `3`. `3`이면 정상·BOLA 첫 판정을 같은 입력으로 총 3회 확인하고 decision·basis·refs가 모두 같을 때만 채택. 모델 출력의 결정성을 보장하지 않으므로 불일치는 `held`로 남겨 재현율이 낮아질 수 있고, 뒤 호출의 오류·시간 초과도 앞선 의견을 버리고 실패로 기록한다. |
| `data_scope` | 전송 범위. 지금은 `"summary"`(요약만)만 허용 |

## 결과 읽기

| `status` | 뜻 | `explanation` |
|---|---|---|
| `ok` | 모델이 끝까지 응답함 | 설명 문자열 |
| `unavailable` | 모델 미연결·연결 실패·시간 초과·**설정 오류** | `null` |
| `error` | 입력 오류·빈 응답·**잘린(중간에 끊긴) 응답**·백엔드 예외 | `null` |
| `skipped` | 1차 분석이 **자료 부족**(`insufficient_*`)이거나 **이상이 아니라** 설명을 생략함 | `null` |

`status`가 `ok`가 아니어도 예외는 없다. 1차 분석과 능동 검사는 그대로 동작한다. 자료 부족(`skipped`)과 모델 못 씀(`unavailable`)을 **다른 상태로 구분**해, 자료 부족을 이상으로 오해하지 않는다. 이유는 문장이 아니라 고정 `error_code`로 남는다. 결과 필드 전체(`analysis_id`·`suggested_checks`·`model_version`·`created_at` 등)와 코드 목록은 [`src/README.md`](../../README.md)의 "모델 연결부"에 있다.

**안전장치 요약**
- **로컬 전용:** Ollama `endpoint`는 HTTP(S) 루프백 origin(`localhost`/`127.0.0.1`/`[::1]`)만 허용한다. 인증정보·경로 접두사·쿼리·fragment는 받지 않으며, `localhost`는 `127.0.0.1`로 고정한다. 설정 파일을 읽거나 설정을 직접 전달하는 경우와 실제 전송 직전에 같은 주소 검증을 적용한다. 환경·시스템 프록시를 사용하지 않고 HTTP 리다이렉트도 따르지 않는다.
- **전송 제한:** 모델에는 발동 규칙 이름(의심 사유)과 관측값·기준값만 보낸다. API 이름(`api_id`)·구간 길이·이상 여부 표시·요청자는 보내지 않는다. 규칙·지표 이름은 안전한 식별자만, 관측값·기준값은 유한 숫자만 통과한다. 결과에는 보낸 내용의 사본 대신 적용한 범위(`transfer_policy`)만 남긴다.
- **잘림 거부:** Ollama 응답이 토큰 한도로 잘리면(`done_reason="length"`) 성공으로 저장하지 않고 `error`로 남긴다.
- **설정 오류 내성:** 설정 파일이 없거나 항목이 빠져도 터지지 않고 `unavailable`로 내려간다.

## 실행과 테스트

```bash
cd src
python -m unittest ap_eye.tests.test_model_connector -v   # 네트워크 없이: 범위 강제, 실패 경로, 설명·판정 분리
python -m ap_eye.tests.run_model_integration              # 실제 로컬 Ollama 호출 (수동 확인, Ollama 실행 필요)
```

`test_model_connector`는 가짜 백엔드로 모델을 호출하지 않는다. `run_model_integration`은 단위 테스트가 아니라 실제 Ollama로 한 번 돌려보는 수동 스크립트다. Ollama가 꺼져 있으면 `unavailable`이 나오는데, 이것이 의도한 저하 동작이다.
