# 공통 모델 연결부 (#95)

이상 징후가 뜬 트래픽 구간을 모델에게 **말로 설명**하게 한다. 아키텍처 5장(AI 보조 분석과 결과 관리)의 "공통 모델 연결부 → 2차 LLM 상세 분석"에 해당한다. **설명은 보조 자료이고 BOLA 판정이 아니다.** 판정은 `../verdict/read_bola.py`가 요청 근거로 따로 한다.

두 가지를 관례가 아니라 **코드로 강제**한다.

1. **데이터 범위.** 모델로는 허용 목록으로 다시 만든 **요약**만 나간다. 요청·응답 본문, 인증값·헤더, 원시 객체 ID는 요약에 넣지 않으므로 호출자가 더 많은 필드를 넘겨도 전송되지 않는다. 관측값·기준값은 **유한 숫자만** 남기고 나머지는 버린다.
2. **설명 ≠ 판정.** 결과에는 `explanation`(모델의 말)만 있고 `verdict` 키가 없다. 한 레코드에 같이 둘 때는 `separate_fields`로 다른 키에 담는다.

## 코드 구조

| 파일 | 역할 |
|---|---|
| `contract.py` | 전송 요약 구성(`build_summary`, 데이터 범위 강제), 프롬프트 렌더(`render_prompt`), 결과 형식(`make_result`), 설명·판정 분리(`separate_fields`). |
| `connector.py` | 설정 로드·검증(`load_config`), 백엔드 선택(`default_backend`), 이상 징후 분석(`analyze_anomaly`). 예외를 던지지 않고 `unavailable`/`error` 결과로 바꾼다. |
| `backends/ollama.py` | 로컬 Ollama HTTP API 호출(`OllamaBackend`, stdlib `urllib`). 연결 실패·시간 초과는 `ModelUnavailable`로 올린다. |
| `config.json` | 백엔드·모델·엔드포인트·타임아웃·전송 범위 설정. |

흐름: **이상 징후 → `build_summary`(범위 강제) → `render_prompt` → 백엔드 `generate` → 결과(`explanation`/`status`)**. 백엔드는 주입 가능해서 테스트는 모델 없이 돈다.

## 모델 선택 (지금은 Ollama)

로컬 Ollama 1종으로 시작한다. 고른 이유:

- 아키텍처 5장이 **로컬 모델 우선**을 명시한다.
- 연구 범위가 **데이터 외부 반출 불가**다. 로컬 모델은 요약값도 기기 밖으로 내보내지 않는다.
- 이미 설치돼 있어 바로 검증된다.

기본 모델은 설치돼 있던 `qwen2.5:1.5b-instruct-q4_K_M`이다. "먼저 되는 것" 1종을 붙인 것이고, **여러 모델 성능 비교·프롬프트 튜닝은 이 작업 범위 밖**이다. 1.5B라 설명이 거칠 수 있다.

무료 외부 API(예: Gemini, Groq)는 `backends/`에 백엔드를 추가하고 `config.json`의 `backend`만 바꾸면 붙지만, **외부 전송은 데이터 외부 반출 제약을 먼저 확인**해야 한다.

## 설정 (`config.json`)

| 키 | 뜻 |
|---|---|
| `backend` | 지금은 `"ollama"`만 |
| `model` | Ollama 모델 이름 (`ollama list`로 확인) |
| `endpoint` | Ollama 주소. 기본 `http://localhost:11434` |
| `timeout_seconds` | 한 번 호출의 제한 시간. 넘으면 `unavailable` |
| `temperature`, `max_output_tokens` | 생성 옵션 |
| `data_scope` | 전송 범위. 지금은 `"summary"`(요약만)만 허용 |

## 결과 읽기

| `status` | 뜻 | `explanation` |
|---|---|---|
| `ok` | 모델이 응답함 | 설명 문자열 |
| `unavailable` | 모델 미연결·연결 실패·시간 초과 | `null` |
| `error` | 입력 오류·빈 응답·백엔드 예외 | `null` |

`status`가 `ok`가 아니어도 예외는 없다. 1차 분석과 능동 검사는 그대로 동작하고 이 구간은 "분석 불가"로 남는다.

## 실행과 테스트

```bash
cd src
python -m unittest ap_eye.tests.test_model_connector -v   # 네트워크 없이: 범위 강제, 실패 경로, 설명·판정 분리
python -m ap_eye.tests.run_model_integration              # 실제 로컬 Ollama 호출 (수동 확인, Ollama 실행 필요)
```

`test_model_connector`는 가짜 백엔드로 모델을 호출하지 않는다. `run_model_integration`은 단위 테스트가 아니라 실제 Ollama로 한 번 돌려보는 수동 스크립트다. Ollama가 꺼져 있으면 `unavailable`이 나오는데, 이것이 의도한 저하 동작이다.
