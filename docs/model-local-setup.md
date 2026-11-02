# 로컬 모델 환경 셋팅 (공통 모델 연결부, #95)

AP-EYE의 공통 모델 연결부(`src/ap_eye/model/`)는 **로컬 모델**로 이상 징후를 설명한다. 데이터를 기기 밖으로 내보내지 않으려는 환경(연구 범위: 데이터 외부 반출 불가)에서 그대로 쓰도록, 로컬 LLM 런타임 **Ollama** 위에서 돈다. 이 문서는 **처음 보는 사람이 그대로 따라 할 수 있는** 설치·실행·교체·점검 명령을 모았다.

> 설명은 보조 자료이고 BOLA 판정이 아니다. 판정은 `src/ap_eye/verdict/read_bola.py`가 요청 근거로 따로 한다.

## 왜 Ollama인가 (런타임)

- **로컬·온프렘 추론의 사실상 표준 런타임**이다. 2026년 기준 개발자·프라이버시 중심 사용자가 로컬 LLM을 돌릴 때 기본으로 고르는 도구로 꼽힌다([Local LLM Inference 2026 가이드](https://blog.starmorph.com/blog/local-llm-inference-tools-guide), [DIT: 로컬 AI 런타임 비교](https://dintechnologies.com/blog/2026-inference-runtimes-local-ai-tooling-maturity)). 대규모 프로덕션 서빙은 보통 vLLM으로 넘어가지만, 우리처럼 **데이터를 밖에 못 내보내는 온프렘 환경의 프로토타입**에는 Ollama가 맞다.
- **표준 HTTP API**(`/api/chat`)라 우리 코드를 Python 표준 라이브러리(`urllib`)만으로 붙였다. 추가 의존성이 없다.
- 모델 교체가 `ollama pull` + 설정 한 줄로 끝난다.

(출처는 2차 자료가 섞여 있어 "Fortune 500 85%" 같은 수치는 인용하지 않는다. 버전·릴리스의 1차 출처는 [Ollama 릴리스 페이지](https://github.com/ollama/ollama/releases)다.)

## 1. 설치

### Windows
- [ollama.com/download](https://ollama.com/download)에서 설치 관리자를 받아 설치하면 백그라운드 서비스로 뜬다.
- 또는 `winget install Ollama.Ollama`.

### macOS / Linux
```bash
# macOS: ollama.com/download 또는
brew install ollama
# Linux:
curl -fsSL https://ollama.com/install.sh | sh
```

설치 확인:
```bash
ollama --version
```

> 참고: 우리 연결부는 안정적인 `/api/chat` 엔드포인트만 쓰므로 **특정 최신 버전이 필요하지 않다.** 아주 최신 아키텍처의 모델을 받을 때만 런타임 업데이트가 필요할 수 있고, 그때는 `ollama pull`이 알려준다.

## 2. 서버 실행

- Windows 설치본은 자동으로 `http://localhost:11434`에 뜬다.
- 수동으로 띄우려면:
```bash
ollama serve
```
서버 응답 확인:
```bash
curl http://localhost:11434/api/tags
```

## 3. 모델 받기

기본 모델을 받는다(선택 근거는 아래 "6. 모델 선택" 참고):
```bash
ollama pull exaone3.5:2.4b        # 현재 기본값
# 다른 모델을 쓰려면 그 이름으로 pull 후 config.json을 바꾼다
ollama pull <다른-모델이름>
```
설치된 모델 목록:
```bash
ollama list
```
빠른 대화 테스트(설치 확인용):
```bash
ollama run <모델이름> "한 문장으로 자기소개 해줘"
```

## 4. 연결부 실행과 점검

`src`에서:
```bash
# 네트워크 없이 도는 단위 테스트 (범위 강제, 실패 경로, 설명/판정 분리)
python -m unittest ap_eye.tests.test_model_connector -v

# 실제 로컬 Ollama로 한 번 호출 (수동 확인)
python -m ap_eye.tests.run_model_integration

# 여러 모델을 같은 입력으로 비교 (기본값 고를 때)
python -m ap_eye.tests.compare_models
python -m ap_eye.tests.compare_models qwen2.5:3b exaone3.5:2.4b
```

Ollama가 꺼져 있으면 연결부는 예외를 던지지 않고 `status: unavailable`(설명 없음)을 돌려준다. 이것이 의도한 "분석 불가" 저하 동작이다.

## 5. 모델 교체

같은 Ollama 안에서 모델만 바꾸는 경우 — **코드 변경 없이 설정 한 줄**:

```jsonc
// src/ap_eye/model/config.json
{
  "backend": "ollama",
  "model": "exaone3.5:2.4b",                  // ← 이 값만 바꾼다
  "endpoint": "http://localhost:11434",
  "timeout_seconds": 60,
  "data_scope": "summary"
}
```

바꿀 모델이 안 깔려 있으면 먼저 `ollama pull <이름>`. 외부 API 백엔드(Gemini·Groq 등)로 가려면 `src/ap_eye/model/backends/`에 백엔드 파일을 추가하고 `backend` 값을 바꾼다. 호출부(`analyze_anomaly`)와 테스트는 그대로다. **외부 전송 백엔드는 데이터 외부 반출 제약을 먼저 확인한다.**

## 6. 모델 선택 (로컬 CPU 기준)

생성형 채팅(instruct) 모델이 필요하다. 임베딩 전용(`bge-m3` 등)은 설명 생성에 못 쓴다. 한국어가 되고 CPU에서 돌 만한 소형 후보를 **실제로 돌려 비교**해 기본값을 정했다(비교 스크립트: `../src/ap_eye/tests/compare_models.py`). 기준은 ① 준 수치에 충실한가 ② 한국어가 읽을 만한가 ③ 설명이 판정(정상/보류/BOLA)을 말하지 않는가, 그리고 CPU 지연이다.

### 비교 결과 (2026-11-01, CPU, 같은 이상징후 2케이스)

| 모델 | 크기 | 지연 | 수치 충실 | 한국어 | 판정 안 함 | 총평 |
|---|---|---|---|---|---|---|
| **exaone3.5:2.4b** (LG, 한국어 특화) | 1.6 GB | 9–14초 | 정확 | 자연스럽고 구조적 | 지킴 | **채택.** 두 규칙 다 설명, 과해석 없이 "추가 모니터링 필요"로 유보 |
| qwen2.5:3b | 1.9 GB | 12–15초 | 정확 | 유창 | 지킴 | 2위. 가끔 과해석("빠르게 호출") |
| qwen2.5:1.5b-instruct | 986 MB | 9초 | 정확 | 기계적·반복적 | 지킴 | 되지만 밋밋. 처음 "있던 것" |
| gemma2:2b | 1.6 GB | 8–10초 | 일부 누락 | 자연스러움 | 지킴 | `denials` 규칙 통째로 빠뜨림. 불완전 |
| llama3.2:3b | 2.0 GB | 22초 | 붕괴 | 무한 반복 | — | **사용 불가**(반복 루프). 가장 느림 |

**결정: 기본 모델 = `exaone3.5:2.4b`.** 설명 품질이 가장 낫고, 한국어 특화라 한국어 운영자 대상에 맞으며, 2.4B·CPU 9–14초로 실용적이다. "있던 것(1.5b)"을 그대로 쓰지 않고 비교로 더 나은 것을 골랐다.

**주의(정직한 한계):**
- 비교 스크립트의 "판정 단어 등장" 경고는 **부분문자열 검사**라, qwen2.5:3b·exaone의 형용사 "정상적인/정상적으로"(normal)를 판정 라벨로 오탐했다. 직접 읽으면 실제로 판정(정상/보류/BOLA)을 내린 모델은 없다.
- 이것은 **기본값 1개를 고르기 위한 비교**이며 정식 성능 수치 주장이 아니다. 케이스 2개뿐이고 CPU 지연은 기기·부하에 따라 달라진다.
- 설명 품질이 더 필요하면 `qwen2.5:7b` 등으로 올릴 수 있으나 CPU에서 느려진다(교체는 `config.json` 한 줄).
- 확인된 오해 사례: exaone이 `burst` 케이스에서 `median_gap_seconds`(요청 간격)를 "응답 지연"으로 잘못 읽었다. 숫자 비교는 맞으나 지표 의미를 헷갈린 것으로, 소형 모델의 한계다. 프롬프트에 지표 뜻을 넣으면 줄지만 프롬프트 튜닝은 이 작업 범위 밖이다.

## 7. 문제 해결

| 증상 | 확인 |
|---|---|
| 연결부가 `unavailable` | `curl http://localhost:11434/api/tags`로 서버가 떠 있는지. 꺼졌으면 `ollama serve` |
| `unavailable`인데 서버는 떠 있음 | `ollama list`에 설정의 `model`이 있는지. 없으면 `ollama pull <이름>` |
| `unavailable`, 사유가 timeout | CPU라 느릴 수 있음. `config.json`의 `timeout_seconds`를 늘리거나 더 작은 모델로 |
| `unavailable`, 사유가 설정 오류 | `endpoint`가 루프백(`localhost`/`127.0.0.1`)이 아니면 거부된다(데이터 외부 반출 방지). 설정 파일·필수 항목 확인 |
| `status`가 `skipped` | 오류 아님. 1차 분석이 자료 부족이거나 이상이 아니라 설명을 생략한 정상 동작 |
| 한국어가 깨져 보임 | 터미널 코드페이지 문제일 뿐 데이터는 UTF-8 정상. `set PYTHONIOENCODING=utf-8` 후 재실행 |
