# SemIf 사용 설명서: API 트래픽 1차 분류

문서 번호: AP-EYE-172-M01 · 작성일: 2026-11-15 · 대상: SemIf를 처음 사용하는 팀원

**이 문서의 목표는 가상 API 사례 1건을 실행하고 결과를 읽는 것이다.**

ASD-STE100의 절차형 문서 방식을 참고했다. 한 단계에 한 동작을 적었다. 실행 절차에는 예상 결과와 실패 조치를 붙였다. ASD-STE100은 영어 기술문서 표준이다. 이 한국어 문서는 표준 준수 인증 문서가 아니다. [공식 안내](https://www.asd-ste100.org/)

## A. 사용할 도구를 확인한다

| 이름 | 이 문서에서 뜻하는 것 |
|---|---|
| Jev | TypeSafe의 분류 서비스. 이번 로컬 시험에서는 사용하지 않는다. |
| SemIf | 공개 모델의 선택지 점수를 읽는 프로그램. 예전 이름은 OpenJev다. 정확한 철자는 `SemIf`다. |
| Qwen3-4B | 이번에 SemIf와 함께 실행하는 언어 모델. 실제 계산을 담당한다. |
| GGUF | 로컬 모델 파일 형식. 이번 파일명은 `Qwen3-4B-Q4_K_M.gguf`다. |
| 1차 선별 | 상세 검토가 필요한 API 트래픽 후보를 고르는 단계. |
| 2차 분석 | 1차 후보를 더 자세히 확인하는 단계. |

SemIf와 Jev는 다른 프로젝트다. SemIf 결과를 Jev 제품의 성능으로 쓰지 않는다. SemIf 원본도 이 구분을 명시한다. [고정 버전 설명](https://github.com/TheoLeeCJ/SemIf/blob/1f2dea3e25379f9dfc98cb83c324f00ab5deda37/README.md)

## B. 그림으로 동작을 확인한다

![사실·질문·선택지를 SemIf와 로컬 모델에 넣고, 선택지 점수에서 코드가 이상 신호를 계산하는 과정](assets/semif-operation.png)

1. 관측한 사실을 입력한다.
2. 분류 질문을 입력한다.
3. 선택지를 입력한다.
4. SemIf로 모델을 실행한다.
5. 선택지별 점수를 읽는다.
6. 코드의 기준에 따라 검토 후보를 표시한다.

이번 방식은 긴 답변을 생성하지 않고 선택지 점수를 읽는다. 실행할 때마다 모델을 새로 학습하는 방식도 아니다. 이미 학습된 모델에 사실과 질문을 준다. [고정 버전 구현](https://github.com/TheoLeeCJ/SemIf/blob/1f2dea3e25379f9dfc98cb83c324f00ab5deda37/src/semif_phase1/direct.py)

## C. 입력 항목을 구분한다

아래 내용은 **가상 사례**다.

> 사용자 A가 자기 소유 객체를 조회했다. 소유자는 읽을 수 있다는 정책이 있다. 응답은 200이다. 반환 객체는 1개다. 요청 수와 응답 크기는 평소 범위다.

| 입력 키 | 넣을 내용 | 예시 |
|---|---|---|
| `id` | 사례 식별자 | `manual-own-object-01` |
| `state` | 관측 사실과 확보한 맥락 | 요청자 A, 소유자 A, 응답 200 |
| `question` | 모델에 물을 질문 | 상세 검토가 필요한가? |
| `options` | 허용할 선택지와 각 선택지의 뜻 | normal, suspect, insufficient |

`normal`은 정상 후보를 뜻한다. `suspect`는 의심 후보를 뜻한다. `insufficient`는 정보 부족을 뜻한다.

**확인:** 정보 부족은 모델이 선택한 분류 결과다. 프로그램 실행 실패와 구분한다.

입력 파일은 [semif-example.jsonl](assets/semif-example.jsonl)이다. JSONL은 한 줄에 JSON 한 건을 적는 파일이다. 실행 입력은 영어다. 한국어 입력의 동등한 성능은 이번 절차에서 검증하지 않았다.

### 입력을 작성할 때 적용한다

1. 실제로 확보한 사실만 적는다.
2. 모르는 항목은 모른다고 적는다.
3. 평가 정답은 입력에서 제외한다.
4. 비밀번호와 원본 인증 토큰은 입력에서 제외한다.
5. 질문과 선택지 문구를 결과와 함께 보관한다.

예를 들어 객체 소유자를 확인하지 못했으면 `소유자 미확인`으로 적는다. 요청자를 객체 소유자로 추정해서 적지 않는다.

## D. 예제 1건을 실행한다

**적용 환경:** Windows CMD, 준비된 로컬 SemIf 환경.

현재 PC에서 확인한 경로를 사용한다. 다른 PC에서는 레포·SemIf·모델 경로를 해당 PC의 경로로 바꾼다. 아직 설치하지 않았으면 H.를 먼저 읽는다.

### D-1. 명령 프롬프트를 연다

Windows에서 **명령 프롬프트(CMD)**를 연다.

**예상 결과:** `C:\...>` 형태의 입력 줄이 나타난다.

**실패 조치:** Windows 검색에서 `cmd`를 실행한다.

### D-2. 레포 경로를 지정한다

```bat
set "REPO=D:\SJH_Data\Projects\workspace-172"
```

**예상 결과:** 오류 문구 없이 다음 입력 줄이 나타난다.

### D-3. SemIf 경로를 지정한다

```bat
set "SEMIF_HOME=D:\SJH_Data\Projects\semif-1f2dea3"
```

**예상 결과:** 오류 문구 없이 다음 입력 줄이 나타난다.

### D-4. 실행 프로그램을 확인한다

```bat
"%SEMIF_HOME%\.venv\Scripts\semif-score.exe" --help
```

**예상 결과:** `--mode`, `--backend`, `--input`, `--output` 등의 옵션이 나타난다.

**실패 조치:** “지정된 경로를 찾을 수 없습니다”가 나오면 D-3의 경로를 확인한다. 프로그램이 없으면 H.를 따른다.

### D-5. 결과 폴더를 준비한다

```bat
if not exist "%REPO%\.runtime" mkdir "%REPO%\.runtime"
```

**예상 결과:** `.runtime` 폴더가 존재한다.

### D-6. 예제를 실행한다

아래 명령은 **한 명령**이다. `^`를 포함해 전체를 붙여 넣는다. `^` 뒤에는 공백을 넣지 않는다.

```bat
"%SEMIF_HOME%\.venv\Scripts\semif-score.exe" ^
  --mode direct --backend llamacpp ^
  --model "%SEMIF_HOME%\models\tokenizer" ^
  --revision 1cfa9a7208912126459214e8b04321603b3df60c ^
  --gguf "%SEMIF_HOME%\models\gguf\Qwen3-4B-Q4_K_M.gguf" ^
  --llama-threads 6 --max-tokens 2048 ^
  --input "%REPO%\docs\guides\assets\semif-example.jsonl" ^
  --output "%REPO%\.runtime\semif-manual-01.jsonl"
```

**예상 결과:** 모델 로드 로그가 나타난다. 실행이 끝나면 출력 파일에 JSON 한 줄이 저장된다. 첫 로드에는 시간이 걸릴 수 있다.

**실패 조치:** 같은 출력 파일이 이미 있으면 파일명을 `semif-manual-02.jsonl`로 바꾼다. 이전 결과를 삭제하지 않는다. 다른 오류는 G.에서 확인한다.

### D-7. 선택지 점수를 확인한다

```bat
"%SEMIF_HOME%\.venv\Scripts\python.exe" -c "import json; from pathlib import Path; r=json.loads(Path(r'%REPO%\.runtime\semif-manual-01.jsonl').read_text(encoding='utf-8')); print(dict(zip(r['option_ids'],r['probabilities'])))"
```

**예상 결과:** `normal`, `suspect`, `insufficient`와 숫자 3개가 나타난다. 숫자는 실행 환경과 입력에 따라 달라질 수 있다.

**실패 조치:** 파일명을 바꿨으면 D-7의 파일명도 같은 이름으로 바꾼다.

## E. 결과를 읽는다

| 출력 키 | 확인할 내용 |
|---|---|
| `option_ids` | 점수와 연결할 선택지 순서 |
| `probabilities` | 같은 순서의 선택지 점수 |
| `input_tokens` | 입력 길이 |
| `total_seconds` | 해당 사례의 처리 시간. 모델 로드 시간은 별도 |
| `prompt_sha256` | 실제 질문·입력을 구별하는 해시 |
| `model` | 모델 파일 해시와 실행 환경 |

선택지와 점수를 **같은 위치끼리** 연결한다. 배열의 첫 숫자가 항상 정상 점수라고 외우지 않는다. 먼저 `option_ids`를 확인한다.

선택지 점수는 **주어진 선택지 사이의 상대적인 점수**다. 예를 들어 0.90을 “실제로 정상일 확률 90%가 검증됐다”는 뜻으로 읽지 않는다.

![예시 점수 normal 0.90, suspect 0.08, insufficient 0.02에서 최댓값 선택지는 normal이지만, 이상 점수 0.10은 임시 기준 0.05보다 크므로 검토 후보가 되는 예](assets/semif-selection.png)

그림 2의 숫자는 설명용 예시다. 실제 모델 출력이 아니다.

현재 AP-EYE 어댑터는 다음 기준을 사용한다.

```text
이상 점수 = 1 - 정상 선택지 점수
검토 후보 = 이상 점수 > 0.05
```

그림의 정상 점수는 0.90이다. 이상 점수는 0.10이다. 가장 높은 선택지는 정상이다. 그러나 0.10은 0.05보다 크다. 따라서 어댑터는 검토 후보로 표시한다.

**주의:** 0.05는 검증 전 임시값이다. 이 값만으로 운영 적용을 승인하지 않는다. [현재 어댑터](../../src/ap_eye/analyzers/semif.py)

`semif-score` 명령 자체는 AP-EYE의 검토 후보 표시까지 수행하지 않는다. 이 명령은 선택지 점수를 만든다. 그 점수를 AP-EYE 어댑터 코드가 위 기준으로 처리한다.

## F. 팀 작업에 연결한다

11.13 피드백은 1차에 ML 또는 LLM 분류기를 선택할 수 있게 하자는 방향이다. 1차 의심 후보는 2차 LLM에서 상세 분석한다. [녹취 46:17~46:52](https://github.com/AP-EYE/workspace/blob/develop/review/2026-11-13-녹취.md#L175-L177)

| 담당 작업 | 전달할 내용 | 받을 내용 |
|---|---|---|
| 민경님, [#174](https://github.com/AP-EYE/workspace/issues/174) | 확보 가능한 요청·응답 피처와 결측 표시 | 분류기에 필요한 입력 조건 |
| 성빈 선배님, [#175](https://github.com/AP-EYE/workspace/issues/175) | 학습한 ML과 평가 데이터 조건 | 같은 사례의 SemIf 결과·처리 시간 |
| 재훈님, [#172](https://github.com/AP-EYE/workspace/issues/172) | SemIf 실행 코드·실패 사례·입출력 초안 | 피처 형식과 검토된 평가 사례 |
| 유상님, [#176](https://github.com/AP-EYE/workspace/issues/176) | 2차 결과 JSON과 표시 기준 | 1차 후보와 근거·실행 상태 |

### 현재 연결 상태를 확인한다

- SemIf 설치와 로컬 분류 시험은 진행했다.
- AP-EYE 분석기 어댑터는 [PR #173](https://github.com/AP-EYE/workspace/pull/173)으로 병합됐다.
- 공통 이벤트→피처→분석기 선택→2차 설명의 [임시 Python API와 비교 CLI](../research/2026-11-15-common-screening/README.md)를 추가했다.
- 응답 크기 미탐을 재현했다. 최대 응답 크기와 별도 수치 가드를 추가했다. [실제 GPU 실행과 결과](../research/2026-11-15-semif-miss-gpu/README.md)를 확인한다. GPU를 써도 모델의 수치 판단 오류는 남는다.
- 운영 화면에서 ML과 SemIf를 선택하는 연결은 남아 있다.
- 실제 운영 수집·저장 경로에 새 선택 기능을 적용하는 작업은 남아 있다.

현재 어댑터는 숫자 벡터를 받는다. `semif-score`는 사실·질문·선택지를 직접 받는다. 두 입력 형식을 혼동하지 않는다.

### 결과를 팀에 공유한다

1. 입력 파일을 첨부한다.
2. 출력 파일을 첨부한다.
3. 모델 해시를 적는다.
4. 질문·선택지 버전을 적는다.
5. 실행 오류를 별도로 적는다.
6. 분류 결과와 실제 권한 위반 판정을 구분한다.

이상 신호만으로 BOLA를 확정하지 않는다. 공유·공개·업무상 허용 여부를 확인한다. 허용 의도의 근거가 부족하면 최종 판정은 보류다.

## G. 오류를 조치한다

| 관측한 증상 | 확인할 대상 | 조치 |
|---|---|---|
| 실행 파일 경로 오류 | `SEMIF_HOME` | 설치 폴더를 다시 지정한다. |
| 모델 파일을 찾지 못함 | `--gguf` | 실제 GGUF 파일 경로를 지정한다. |
| 토크나이저 로드 실패 | `--model` | H.의 고정 버전 파일을 준비한다. |
| 출력 파일이 이미 존재함 | `--output` | 새 출력 파일명을 지정한다. |
| 입력 토큰 상한 초과 | 입력 사실·질문·선택지 길이 | 원본을 보존한 새 입력에서 불필요한 문장을 줄인다. |
| GGUF와 토크나이저 불일치 | 모델 해시와 토크나이저 버전 | 다른 버전을 섞지 않았는지 확인한다. |
| API 어댑터가 `unavailable` 반환 | 모델 환경변수·과거 기준선 | 누락 원인을 확인한다. 정상 결과로 집계하지 않는다. |
| 숫자를 바꿔도 계속 같은 선택 | 사례·프롬프트·원시 점수 | 실패 사례로 보관한다. 숫자 비교를 코드로 보완할지 검토한다. |

**참고:** PowerShell에서는 llama.cpp 진단 로그가 오류처럼 보일 수 있다. 이 절차는 CMD를 사용한다. 실제 Python 예외와 출력 파일 생성 여부를 확인한다.

## H. 다른 PC에 설치할 때 확인한다

이 문서의 실행 검증은 준비된 현재 PC에서 수행했다. 아래 설치 안내는 고정 소스의 설치 방법을 정리한 것이다. 새 PC에서의 재설치는 수행하지 않았다.

1. Git을 준비한다.
2. Python을 준비한다. 원본의 요구 조건은 Python 3.10 이상이다. 현재 PC는 Python 3.13.5를 사용했다.
3. 빈 설치 폴더에 [SemIf 고정 버전](https://github.com/TheoLeeCJ/SemIf/tree/1f2dea3e25379f9dfc98cb83c324f00ab5deda37)을 받는다.
4. 전용 Python 가상환경을 만든다.
5. 가상환경의 pip로 CPU 실행 의존성을 설치한다. 원본 폴더에서 `pip install -e ".[llamacpp]"`를 사용한다. Windows에서 C/C++ 빌드 도구가 필요할 수 있다.
6. [GGUF 모델 파일](https://huggingface.co/Qwen/Qwen3-4B-GGUF/blob/main/Qwen3-4B-Q4_K_M.gguf)을 준비한다. 파일 크기는 약 2.5GB다.
7. [고정 토크나이저](https://huggingface.co/Qwen/Qwen3-4B/tree/1cfa9a7208912126459214e8b04321603b3df60c)를 준비한다. 모델 가중치 전체를 토크나이저 폴더에 받을 필요는 없다.
8. 아래 GGUF 해시와 파일을 대조한다.
9. D.의 경로를 새 PC에 맞춘다.

확인할 GGUF SHA-256:

```text
7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5
```

CMD에서 파일 해시를 확인하려면 다음 명령을 사용한다.

```bat
certutil -hashfile "%SEMIF_HOME%\models\gguf\Qwen3-4B-Q4_K_M.gguf" SHA256
```

해시가 다르면 같은 모델의 실험 결과로 합치지 않는다.

## I. 확인 근거

2026-11-15에 D-2~D-7의 CMD 명령을 현재 PC에서 실행했다. 출력의 선택지 3개와 점수 3개를 확인했다. 이번 가상 사례의 최댓값 선택지는 `normal`이었다. 이는 사용 절차 확인이며 분류 성능 평가가 아니다.

- [고정 SemIf 설명](https://github.com/TheoLeeCJ/SemIf/blob/1f2dea3e25379f9dfc98cb83c324f00ab5deda37/README.md): Jev와의 관계, 선택지 점수 방식.
- [고정 CLI 코드](https://github.com/TheoLeeCJ/SemIf/blob/1f2dea3e25379f9dfc98cb83c324f00ab5deda37/src/semif_phase1/cli.py): 실행 옵션, JSONL 입출력.
- [AP-EYE 어댑터](../../src/ap_eye/analyzers/semif.py): 현재 질문, 숫자 벡터 입력, 임시 임계값.
- [이번 예제의 실제 실행 결과](assets/semif-example-result.jsonl): 가상 사례 1건의 점수. 성능 평가가 아니다.
- [8사례·48회 탐색 결과](../research/2026-11-15-semif-input-comparison/README.md): 입력 표현·질문 변경에 따른 차이와 실패 사례.
- [공통 입출력 초안](../research/2026-11-15-semif-input-comparison/input-contract-draft.md): #174·#175·#176과 협의할 연결 형식.

그림은 이 문서를 위해 직접 제작했다. PNG는 문서 삽입용이다. 같은 폴더의 HTML·SVG는 수정용 원본이다.
