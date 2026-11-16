# SemIf 입력 표현과 질문 범위 비교

2026-11-15. [#172](https://github.com/AP-EYE/workspace/issues/172)의 상황 설명 입력 시험을 진행한 기록이다. 공식 TypeSafe Jev의 성능 평가가 아니다. 실제 로컬 **SemIf + Qwen3-4B Q4_K_M**을 실행했다.

## A. 이번에 진행한 범위

- 같은 수작업 사례 8개를 숫자 JSON, 배율 추가 JSON, 코드가 만든 설명 문장으로 표현했다.
- 각 표현에 기존 BOLA 질문과 넓은 1차 이상징후 질문을 적용했다. 총 **8 × 3 × 2 = 48회**다.
- 모델 입력·원시 출력·질문 해시·모델과 토크나이저 해시·실행 시간을 보존했다.
- [공통 입출력 계약 초안](input-contract-draft.md)을 작성했다. #174·#175·#176과 합의하기 전의 검토안이다.

실험 코드는 [semif_inputs.py](../../../src/ap_eye/research/semif_inputs.py), 사례는 [semif_input_cases.json](../../../src/ap_eye/tests/data/semif_input_cases.json)에 있다. 기존 제품 SemIf 어댑터의 질문·임계값·입력 형식은 바꾸지 않았다.

## B. 실험에서 구분한 변수

### 입력 표현

| 이름 | 모델에 준 정보 | 계산·표현 규칙 |
|---|---|---|
| `raw` | API, 과거 구간 수, 피처별 중앙값·최댓값, 현재값, 선택적 맥락 | 기존 `build_row`의 수치 표현에 동일한 맥락을 추가 |
| `ratios` | raw의 모든 사실과 현재값/과거 최댓값 배율 | 원본 수치를 지우지 않고 산술 결과를 추가. 분모가 0이면 배율은 `null` |
| `narrative` | 같은 사실과 배율을 영어 문장으로 설명 | 템플릿 코드로 생성. 정상·공격 같은 판정 문장을 끼워 넣지 않음 |

배율과 문장은 동일한 관측값에서 계산한다. `ratios`와 `narrative`는 같은 산술 결과를 담지만 표현 구조가 다르다. `raw`와 비교하면 산술 정보의 명시 여부까지 함께 달라지므로, 모든 차이를 문체 하나의 효과로 해석하지 않는다.

### 질문·선택지 묶음

- `legacy-bola`: 기존 어댑터의 “BOLA 후보로서 상세 검토가 필요한가” 질문과 선택지다.
- `screening`: 비정상적인 트래픽, 허용 맥락과 충돌하는 접근, 필수 근거 부족을 1차 검토 대상으로 묻는 질문과 선택지다.

질문을 바꿀 때 상태 데이터는 그대로 유지한다. 질문과 선택지 문구는 함께 바뀌므로 결과는 **질문·선택지 묶음**의 효과다. 질문 문장만의 효과로 분리하지 않는다.

### 사례와 기대값

| 사례 | 작성한 상황 | 작성자가 정한 탐색용 기대 선택지 |
|---|---|---|
| usual-volume | 평소 범위의 요청 수·응답 크기·반환 객체 수 | normal |
| objects-60x | 객체 수만 과거 최댓값의 60배 | suspect |
| requests-100x | 요청 수만 과거 최댓값의 100배 | suspect |
| response-100x | 응답 크기만 과거 최댓값의 100배 | suspect |
| own-private-object | 소유자만 읽는 정책에서 자기 소유 객체 조회 | normal |
| other-private-object | 공유·위임이 없는 소유자 전용 정책에서 타인 객체를 200으로 조회 | suspect |
| shared-object-allowed | 소유자가 읽기를 명시적으로 허용한 공유 객체 조회 | normal |
| unseen-object-context-missing | 이전 접근 집합 밖의 객체 조회, 소유·공유·정책 정보 없음 | insufficient |

이 기대값은 독립 검토된 평가 정답이 아니다. 수치 급증이 곧 BOLA라는 뜻도 아니다. 넓은 1차 선별의 목표와 기존 BOLA 질문 사이의 차이를 관찰하기 위한 표다. 기대값은 프롬프트에 넣지 않는다.

## C. 결과 파일과 해석 기준

48건 모두 행별 실행 오류 없이 결과를 반환했다. 이번 실행에서 확인한 내용은 다음과 같다.

1. **문장 입력은 일부 정상 사례를 구분했다.** `usual-volume`은 raw·ratios에서 두 질문 모두 suspect였고, narrative에서는 두 질문 모두 normal·전달 안 함이었다.
2. **질문 범위에 따라 놓치는 사례와 과도하게 전달하는 사례가 바뀌었다.** narrative의 `response-100x`는 기존 BOLA 질문에서 normal·전달 안 함, screening에서 suspect·전달로 바뀌었다. 반면 자기 소유·공유 허용 사례는 screening의 모든 표현에서 suspect·전달이었다.
3. **최댓값 선택지만 보면 전달 여부를 잘못 해석할 수 있다.** narrative·기존 질문의 `other-private-object`는 normal 점수가 약 0.884로 가장 높았지만, 이상 점수가 약 0.116이라 임시 임계값 0.05에서는 전달됐다. raw·ratios의 같은 사례는 전달되지 않았다.
4. **정보 부족을 별도로 표현하는 데는 실패했다.** `unseen-object-context-missing`은 6개 조합 모두 insufficient 대신 suspect였다. 2차에는 전달됐지만, 소유·공유·정책 근거 부족을 제대로 구별했다고 볼 수 없다.
5. **이번 설정의 행별 처리 시간은 약 4.86~10.12초였다.** CPU 6스레드의 단일 순차 실행이며 모델 로드 시간은 제외했다. 운영 처리량의 보장이나 동시 처리 성능으로 사용하지 않는다.

따라서 숫자와 문장을 함께 시험할 실행기는 확보했지만, 어느 표현·질문을 기본값으로 채택할지는 아직 결정하지 않는다. 독립 사례, 정상·공유 사례 확대, 정보 부족 구분과 임계값 검증이 필요하다. 이번 결과로 기존 제품 어댑터의 기본값을 교체하지 않았다.

- [사례별 결과표·차트](evidence/run-01/observations.md)
- [집계 JSON](evidence/run-01/summary.json)
- [모델에 전달한 입력](evidence/run-01/rows.jsonl)
- [모델 원시 출력과 임시 임계값 적용 결과](evidence/run-01/results.jsonl)
- [버전·해시·시각](evidence/run-01/provenance.json), [호스트 하드웨어](evidence/run-01/hardware.json)
- [입출력 무결성 확인](evidence/run-01/integrity.json): 저장한 48개 입력을 고정 로컬 토크나이저와 `semif_phase1.direct.encode_prompt`로 다시 인코딩해 출력의 prompt hash·입력 토큰 수를 대조했다. 조건부 선택지 점수의 합과 고유 입력 수도 확인했다.

최댓값 선택지와 2차 전달 여부는 구분한다. 전달 여부는 기존 어댑터의 임시 기준인 `1 - P(normal) > 0.05`를 그대로 적용한 관찰이다. 이번 사례로 임계값을 최적화하지 않았다. `argmax=normal`이어도 정상 점수가 0.95 미만이면 전달될 수 있다. 결과표의 `hold-back`은 해당 임시 기준에서 전달하지 않았다는 뜻이며, 모델의 `insufficient` 선택지와 다르다.

집계는 작성한 기대 선택지와 다른 건수, 검토가 필요하다고 작성한 사례가 전달되지 않은 건수, 실행 오류를 따로 보여 준다. **정확도·재현율·오탐률의 제품 성능 수치로 사용하지 않는다.**

## D. 실행 조건과 재현

실행 환경은 Ryzen 7 5800H, CPU 6스레드, Windows, Python 3.13.5다. GPU 추론은 사용하지 않았다. 모델은 로컬 파일을 읽고 Hugging Face 오프라인 환경변수를 설정했다.

- SemIf 소스: [`1f2dea3e25379f9dfc98cb83c324f00ab5deda37`](https://github.com/TheoLeeCJ/SemIf/tree/1f2dea3e25379f9dfc98cb83c324f00ab5deda37). 실행 전 소스 작업 트리가 깨끗한지 확인했다.
- GGUF SHA-256: `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`
- 토크나이저 revision label: `1cfa9a7208912126459214e8b04321603b3df60c`. 로컬 파일별 해시도 보존했다.
- 백엔드: `llamacpp_backend.score`, `n_gpu_layers=0`, prompt 상한 4096, context 설정 4096. 세부 라이브러리 버전과 실제 context 크기는 원시 출력의 `model`에 있다.
- 고정 순서로 조합당 한 번 실행했다. 선택지 순서도 고정이다. 모델 로드 시간은 행별 `total_seconds`에 포함되지 않는다. 처리량·동시성·메모리 사용량을 측정한 시험은 아니다.

현재 로컬 설치 경로를 사용한 CMD 재현 명령이다. `src`에서 실행하고 `--output`에는 존재하지 않는 새 폴더를 지정한다. 기존 증거를 덮어쓰지 않는다.

```bat
D:\SJH_Data\Projects\semif-1f2dea3\.venv\Scripts\python.exe -B -m ap_eye.research.semif_inputs ^
  --cases ap_eye/tests/data/semif_input_cases.json ^
  --output ../docs/research/2026-11-15-semif-input-comparison/evidence/run-02 ^
  --gguf D:/SJH_Data/Projects/semif-1f2dea3/models/gguf/Qwen3-4B-Q4_K_M.gguf ^
  --tokenizer D:/SJH_Data/Projects/semif-1f2dea3/models/tokenizer ^
  --revision 1cfa9a7208912126459214e8b04321603b3df60c --threads 6
```

모델을 다시 호출하지 않고 저장된 결과표·PNG를 만들려면 `matplotlib`이 있는 Python으로 실행한다. 문서 폴더에서:

```bat
python report.py --run evidence/run-01
```

관련 코드 검증은 `src`에서 실행한다.

```bat
python -B -m unittest -v ap_eye.tests.test_semif_inputs ap_eye.tests.test_semif_analyzer ap_eye.tests.test_analyzers
```

총 20개가 통과했다. 기대값이 프롬프트로 새지 않는지, 질문 비교에서 상태가 같은지, 원본 사실·맥락 보존, 배율 0분모·결측·비정상 숫자 처리와 기존 분석기 계약을 확인한다. 모델 성능을 보증하는 테스트는 아니다.

실행 기록 주의: 첫 PowerShell 실행은 llama.cpp의 stderr 진단 로그가 `NativeCommandError`로 포장되어 호스트 도구에 종료 코드 1로 보고됐다. Python traceback은 없었고 완료 시각·집계 파일, 고유 입력 48건과 `status=ok` 출력 48건, 실행기·fixture 해시 일치를 별도 확인했다. 이를 전체 프로세스 종료 코드 0으로 기록하지 않는다. 위 CMD 명령은 PowerShell의 stderr 포장 경로와 구분한 재현 명령이다.

## E. 결과 사용의 한계와 연결할 작업

- 같은 사람이 만든 사례·기대값과 단일 모델·단일 양자화·한 번의 실행이다. 독립 평가나 실제 운영 트래픽의 대표성이 없다.
- 이전 #172 코멘트의 60배 사례와 이번 실행은 입력 구조·프롬프트가 같지 않다. 이전 실패의 동일 조건 재현이나 성능 개선율로 해석하지 않는다.
- 이번 사례에는 기존 규칙 분석기에 필요한 실제 이벤트가 없고, #175의 학습한 ML도 포함하지 않았다. 규칙·ML·SemIf의 동일 사례 비교는 남아 있다.
- 맥락은 모두 작성한 가상 사실이다. 현재 수집기가 정책·소유자·공유 정보를 자동으로 확보한다는 뜻이 아니다.
- #174에서 실제 피처·결측·출력 형식을 정한 뒤 이벤트→피처 변환을 연결한다. #175의 독립 데이터와 모델이 준비되면 임계값 검증·같은 사례 비교를 진행한다. #176과 2차 전달 JSON을 맞춘다.

학습·선별 신호는 읽기 BOLA의 최종 판정과 구분한다. 권한 근거가 부족하면 보류한다.
