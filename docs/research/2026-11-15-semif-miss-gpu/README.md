# 응답 크기 미탐 재현, 수치 가드와 GPU 실행

기존 합성 실험의 응답 크기 100배 증가 사례는 입력 누락 없이 모델에서 정상으로 분류됐다. 모델 결과를 덮어쓰지 않고 별도의 수치 가드로 후보를 유지하도록 보완했다. 민경님 #174 피처 초안의 최대 응답 크기도 추가했다.

이 문서는 로컬 시제품 검증이다. 실제 공격 판정 성능이나 BOLA 검출률을 측정한 결과가 아니다. 운영 서버와 화면에는 적용하지 않았다.

현재 우선순위는 **미탐 억제**다. 실제 SemIf 비교 실행(`--semif`)은 GPU를 기본으로 쓰고, 기본 선택은 `semif-guarded`다. 모델 또는 수치 규칙 중 하나라도 의심하면 검토 대상으로 남긴다. 실행 불가·결측도 정상으로 통과시키지 않는다. 오탐을 줄이는 임계값 조정은 이후에 한다. 모든 실제 공격의 미탐 0건을 검증했다는 뜻은 아니다. CPU 비교가 필요할 때만 `--device cpu`를 명시한다.

기본값을 바꾼 뒤 `--semif`만 지정해 실제 실행했다. [기록](evidence/gpu-default-recall/comparison.json)에서 요청 급증·응답 급증·객체 ID 증가·거부 응답 증가의 합성 사례 4개가 모두 후보로 남았다. 정상 대조군은 정상, 결측·빈 창은 실행 불가로 남았다. [실행 설정](evidence/gpu-default-recall/provenance.json)에 CUDA와 `semif-guarded` 선택을 기록했다.

## A. 확인한 미탐

기존 [공통 선별 run-02](../2026-11-15-common-screening/evidence/run-02/comparison.json)의 `large-response` 사례다. 입력은 평균 응답 크기 60,000바이트, 학습 창 평균들의 최대값 600바이트, 관측/최대 비율 100을 포함했다. 토큰 502개로 입력 잘림이 없었다. 모델은 정상 선택지에 0.97591003을 줬고, `1-P(normal)=0.02408997`이 임시 기준 0.05보다 작아 후보가 되지 않았다.

같은 GGUF와 기존 CPU 어댑터로 입력을 재실행해 이 결과를 재현했다. 프롬프트 해시는 `2ef7243a6410ae634d0b8770f36016dc4ddb8475a40ea0b63bef3e5f41dec2c9`다. 모델 SHA-256은 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`다.

확인 가능한 원인은 선택 점수와 임계값의 조합이다. 모델 내부에서 왜 해당 선택지의 점수가 높았는지는 이 실험으로 설명할 수 없다. `P(normal)`은 선택지 사이의 조건부 점수이며 검증된 정상 확률이 아니다.

## B. 입력 표현을 바꾼 결과

원본과 문구 변경 5종, 나머지 선택지 순열 5종을 정상·응답 급증 두 사례에 각각 적용했다. 총 22회 실제 CPU 추론이다. [원본 입력과 출력](evidence/cpu-probes/results.jsonl), [모델 기록](evidence/cpu-probes/manifest.json), [전체 표](observations.md)를 보존했다.

1. 원본 표현은 응답 급증을 다시 놓쳤다.
2. 코드가 계산한 비교 문장을 추가하면 급증은 후보, 정상은 정상으로 남았다. 다만 두 사례뿐이므로 채택 근거로 충분하지 않다.
3. 응답 필드만 남기거나 질문을 더 직접적으로 바꾸면 급증은 잡았지만 정상 사례도 후보로 보냈다.
4. 같은 숫자에서 선택지 순서만 바꿔도 후보 여부가 달라졌다. 점수는 선택지 ID에 다시 대응한 뒤 비교했다.

![입력 표현별 조건부 이상 점수](prompt-sensitivity.png)

정상 사례 11개 표현 중 6개가 후보, 급증 사례 11개 표현 중 8개가 후보였다. 이는 동일 사례의 표현 민감도이며, 독립 표본 22건의 검출 성능이 아니다. CUDA 빌드와 겹친 CPU 진단 시간은 속도 비교에서 제외한다.

## C. 코드 보완

`GuardedSemIf`는 원래 SemIf 결과와 기존 임시 수치 규칙 결과를 따로 보존한다. 둘 중 하나가 기준을 넘으면 후보로 남긴다. 수치 규칙은 학습 구간의 최대값 3배 초과, 요청 간격은 최소값의 1/3 미만, 비율은 하한 0.2를 쓰는 미검증 기준이다. 두 점수를 각 임계값으로 나눈 값의 최댓값을 반환하므로 결합 점수는 확률이 아니다.

- `detail.model_result`: 모델의 원래 정상·의심·자료부족 결과.
- `detail.numeric_guard_result`: 수치 규칙 결과와 피처별 비교값.
- `detail.numeric_guard_triggered`, `model_failed`: 후보가 남은 이유와 모델 실패 여부.
- 입력 결측은 0으로 채우지 않는다. 모델이 없고 규칙도 후보를 만들지 못하면 실행 불가다. 모델 실패 중 규칙으로 후보가 남아도 모델 성공으로 표시하지 않는다.

모델의 오탐을 줄였다는 의미는 아니다. 모델이 정상으로 분류해도 명확한 수치 초과를 취소할 수 없도록 한 보완이다. 수치 기준과 모델 기준 0.05는 독립 데이터로 보정해야 한다.

Python API에서는 `GuardedSemIf(reference, scorer=...).predict(frame)` 또는 `screen(frame, {"semif-guarded": stage}, selected="semif-guarded")`로 사용한다. 비교 CLI는 `--selected semif-guarded`를 지원한다. 원본 SemIf와 가드 결합을 함께 비교할 때 같은 입력은 실제 모델 결과를 재사용한다. `--semif`를 생략하면 실제 모델이 실행되지 않는다.

## D. #174 피처 초안 반영

[민경님 커밋 ee30adaa](https://github.com/AP-EYE/workspace/commit/ee30adaa45c96eb402b9f992005889556c57f922)은 추출 코드가 없는 정의 초안이다. [항목별 비교](feature-draft-174.md)에 이름·단위·계산 차이와 미반영 범위를 정리했다.

`screening-features/1`에 `request_count`, `response_bytes_max`, `min_gap_seconds`, `not_found_ratio`를 추가했다. 기존 평균과 중앙값은 보존한다. 응답 크기 일부가 결측이면 최대값도 결측으로 둔다. 초안의 부분 최대값 허용보다 엄격한 방침이다. 정상 기간 대비 비율 정의, 응답 객체 수, IP·UA 수집 변경은 아직 연결하지 않았다.

300초 창에서 600바이트 응답 99개와 60,000바이트 응답 하나를 넣은 회귀 테스트는 평균 1,194, 최대값 60,000을 확인했다. 모델 응답을 정상으로 고정해도 최대값 가드가 후보를 유지했다. 최대값을 600으로 바꾼 대조군은 정상이었다. 이 테스트는 추출·분기 검증이며 실제 모델 추론과 구별한다.

기존 run-02와 CPU 표현 진단은 `screening-features/0` 입력이다. 새 피처를 넣은 결과와 섞어 성능 비교하지 않는다. 60초 창의 과거 실험을 300초 실험으로 바꿔 표기하지 않는다.

## E. GPU와 실행 근거

별도 `D:/SJH_Data/Projects/semif-cuda-172/.venv`에서 Python 3.13.5, `llama-cpp-python==0.3.35`를 CUDA 소스 빌드했다. RTX 3060 Laptop GPU 6GiB에서 실행했다. CPU 기준 환경과 vendor 소스는 그대로 보존했다. `GGUFScorer`는 CPU에서 0개, CUDA에서 전체 레이어를 요청하며 지원하지 않는 빌드에서는 실패한다. 자동 CPU 대체는 없다.

[CUDA 네이티브 로그](evidence/cuda-benchmark.log)에 `offloaded 37/37 layers to GPU`가 기록됐다. [실행 기록](evidence/cuda-benchmark/manifest.json)의 VRAM은 모델 로드 전 1,436MiB, 준비 후 4,547MiB, close 후 1,556MiB다. 화면과 다른 프로그램이 GPU를 공유하므로 전후 VRAM이 정확히 같지는 않다.

| 고정 프롬프트 | CPU 중앙값 | CUDA 중앙값 | CPU/CUDA |
|---|---:|---:|---:|
| usual, 513토큰 | 1.802초 | 0.291초 | 6.19배 |
| large-response, 502토큰 | 1.519초 | 0.230초 | 6.62배 |

두 장치 모두 같은 CUDA 가능 venv·모델·고수준 어댑터·2,048토큰 문맥·6개 스레드를 사용했다. 같은 입력으로 준비 실행 1회를 제외하고 사례별 3회를 측정했다. 위 시간은 토큰화와 전방 계산이며 모델 최초 로드 시간은 제외한다. 고정된 두 사례의 로컬 속도 관찰이다. [CPU 결과](evidence/cpu-benchmark/results.jsonl), [CUDA 결과](evidence/cuda-benchmark/results.jsonl).

| 장치 | usual 정상 선택지 점수 / 후보 여부 | large-response 정상 선택지 점수 / 후보 여부 |
|---|---|---|
| CPU | 0.94669570 / 후보 | 0.98517349 / 정상 |
| CUDA | 0.93094733 / 후보 | 0.90467938 / 후보 |

두 장치 모두 최댓값 선택지는 정상이었지만 후보 기준 `1-P(normal)>0.05`의 결과는 위처럼 달랐다. 각 장치 안에서는 3회 결과가 같았다. CUDA는 이 급증 사례를 후보로 보냈지만 정상 대조군도 후보로 보냈다. 이를 정확도 개선으로 해석하지 않는다. 같은 프롬프트 해시라도 장치·커널·어댑터 설정에 따른 점수 차이가 임계값을 넘을 수 있으므로 실행 환경을 고정한 보정이 필요하다. 구체적인 커널 원인은 추가 진단 전에는 단정하지 않는다.

![동일 어댑터 CPU와 CUDA 실행 시간](device-timing.png)

기존 CPU 저수준 어댑터와 새 고수준 어댑터는 프롬프트 해시가 같아도 계산 설정에 따라 조건부 점수가 달랐다. [고수준 CPU 확인](evidence/cpu-parity/results.jsonl)에서도 응답 급증은 정상으로 남았다. GPU 속도 비교는 새 고수준 어댑터를 CPU·CUDA 양쪽에 사용한다.

### 새 피처와 가드를 실제 GPU 모델에 연결

[실제 실행 결과](evidence/cuda-guard/results.jsonl)는 피처 버전1의 새 입력이다. 60초 정상·전체 응답 급증과 300초 단일 응답 급증을 각각 실제 추론했다. 자료부족 사례는 모델을 호출하지 않았다.

| 합성 사례 | 원래 SemIf 후보 분류 | 수치 가드 포함 | 실제 1차 추론 |
|---|---|---|---:|
| 평소 트래픽 | 정상 | 정상 | 1회 |
| 전체 응답 크기 급증 | 후보 | 후보 | 1회 |
| 300초 창의 큰 응답 하나 | 정상 | 후보 | 1회 |
| 응답 크기 누락 | 실행 불가 | 실행 불가 | 0회 |

큰 응답 하나 사례의 모델 정상 선택지 점수는 0.99981337이었다. 평균 1,194바이트, 최대값 60,000바이트를 모두 입력했어도 원래 SemIf는 후보로 남기지 않았다. 가드는 최대값의 실제 수치 초과로 후보를 유지했다. 전체 급증 사례는 최댓값 선택지는 정상이지만 `1-P(normal)`이 임시 기준을 넘으므로 원래 SemIf 후보 분류도 후보였다. 선택지 최댓값과 후보 기준을 혼동하지 않는다.

이 실행에서 2차 설명 backend는 제공하지 않았다. 후보의 2차 설명은 실행 불가, 최종 권한 판정은 보류로 유지했다. GPU로 2차 설명까지 실행했다고 읽으면 안 된다.

다시 실행할 때는 레포 `src`에서 아래 명령을 쓴다. `--output`은 존재하지 않는 새 경로로 지정한다. tokenizer와 모델은 기존 로컬 파일만 읽는다.

```bat
set PYTHONPATH=D:\SJH_Data\Projects\workspace-172\src
D:\SJH_Data\Projects\semif-cuda-172\.venv\Scripts\python.exe -B -m ap_eye.research.semif_guard_probe ^
  --output ..\docs\research\2026-11-15-semif-miss-gpu\evidence\cuda-guard-new ^
  --gguf D:\SJH_Data\Projects\semif-1f2dea3\models\gguf\Qwen3-4B-Q4_K_M.gguf ^
  --tokenizer D:\SJH_Data\Projects\semif-1f2dea3\models\tokenizer ^
  --revision 1cfa9a7208912126459214e8b04321603b3df60c ^
  --vendor-src D:\SJH_Data\Projects\semif-1f2dea3\src\src --device cuda
```

## F. 회귀 검증

[피처·가드·연결·로컬 설명·입력 테스트 99개](regression-tests.txt), [기존 분석기·SemIf 테스트 13개](analyzer-regression-tests.txt)가 통과했다. 합계 112개다. 300초 단일 급증, 3배 경계, 결측·잘못된 숫자, API·요청자·시간 구간 분리, 모델 실패, 원래 결과 보존을 확인했다.

[저장 결과 교차 확인](verification.json)은 입력 해시·모델 해시·반복 수·CPU/CUDA 후보 차이·실제 GPU 단일 급증 가드·결측 호출 0회·VRAM 반환을 확인했다. 레포 루트에서 `python docs/research/2026-11-15-semif-miss-gpu/verify.py`로 다시 검사한다. `report.py`는 저장된 결과로 표와 그림만 다시 만든다. 두 명령 모두 모델을 실행하지 않는다.

실제 트래픽의 미탐·오탐 개선은 아직 확인하지 않았다. #175의 독립 자료로 피처 누수, 학습·보정·평가 분리, 임계값을 확인해야 한다. 최종 판정은 계속 보류이며, 이상 점수만으로 BOLA를 확정하지 않는다.
