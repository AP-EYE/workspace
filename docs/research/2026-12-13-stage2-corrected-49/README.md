# 수정 정답표 기준 운영 2차 판정 49건 재실행

> 수정 정답표에서 새로 산출한 49건을 Stage 2 분석기 `/16`과 로컬 `qwen3.5:4b`로 재실행했다. 로그 규칙이 BOLA로 판정한 16건 중 정답은 15건, 오탐은 1건이었다. 모델을 호출한 33건은 모두 보류였다.

## 질문

수정 정답표와 2026-12-05 선별 조건을 적용해 남은 49건을 현재 Stage 2 분석기로 다시 판정하면 정상, 보류, BOLA가 각각 몇 건이며 정답표와 얼마나 일치하는가?

이 실험은 다음 세 집합과 별개다.

1. 수정 전 60건 중 규칙 사실 판정 12건을 뺀 과거 48건
2. PR #343의 모델 비교용 30건
3. Azure 연결 확인용 합성 사례

## 고정 조건

1. 실험 단위는 `request_id` 하나다. 49건은 고정 코호트이며 모집단의 무작위 표본이 아니다.
2. 코호트는 `규칙 통과 ∧ ML 의심 ∧ (Jev r4+추가분이 normal 아님 ∨ 요청자·소유자 불일치) ∧ 규칙 사실 미판정`으로 다시 산출한다.
3. 수정 정답표 분포는 BOLA 23건, 정상 22건, 보류 4건이어야 한다.
4. 사례별로 `analyze_stage2`를 한 번만 실행한다. 실행기 수준 재시도는 하지 않는다.
5. 분석기 내부의 일관성 재질문은 운영 동작이므로 허용하되 별도 표본으로 세지 않고 `model_calls`로 기록한다.
6. 동일한 입력 해시가 반복되면 요청 단위 49건과 고유 입력 수를 함께 보고한다. 반복 입력을 독립 표본으로 해석하지 않는다.
7. 원본 HTTP, 인증값, PII, 프롬프트와 모델 서술문은 Git에 올리지 않는다. 커밋 가능한 산출물은 해시, 범주형 판정, 안전한 호출 계측과 집계뿐이다.
8. 대상 앱, Elasticsearch, 운영 API, Azure를 호출하지 않는다. 비공개 bulk는 로컬에서 세션 요약을 만드는 데만 쓴다.
9. 운영 Ollama backend에는 seed 설정이 없다. temperature 0으로 한 번 실행한 관측값이며 반복 실행을 독립 표본이나 분산 추정치로 해석하지 않는다.

## 입력 잠금

| 항목 | 고정값 |
| --- | --- |
| 선행 코드 | PR #343 HEAD `ee77c999678327bbda999fa94e2bd56ed26cdaf8` |
| 분석기 | `ap-eye.stage2-analyzer/16` |
| 49건 산출 기준 커밋 | `39ecf4f` |
| 비공개 bulk SHA-256 | `409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a` |
| 수정 정답표 당시 바이트 SHA-256 | `7e9a5d3f11415dc9d1064e281609104388ab18bc3b6ae329e3305d3e193df9d4` |
| 수정 정답표 canonical JSONL SHA-256 | `f2a0c5a84f7583fc0609df952b796812dc5843814d1b2810d77a049b44641484` |
| Jev r4 결과 SHA-256 | `a5a30c6f556a3e4996659f4740b7ea207cf631003592b32d2765da2a024dd64d` |
| Jev 추가분 결과 SHA-256 | `9c856277f8ab3c8b62e3502e6443fd4ca53a08951b582271b6c64dd47519c7b1` |
| 순서가 고정된 49건 ID SHA-256 | `2161fed1e2953e1e2140b37e517841ddbd05631968ef49ce33ce069ce8df67dd` |
| 세션 재현 helper SHA-256 | `6054be034e80fa871f5d6e1d4ebf572fe21296dca03cc786cb15e508eb7fea77` |
| 코호트 산출용 소유권 설정 | `ownership-issue214.json`, SHA-256 `99b9f21ae2dafc5a49dd44bd9c2788b4824d1b55536ac43b64a4ad3b9452f1b9` |
| 현재 Stage 2 입력용 소유권 설정 | `ownership-artex.json`, canonical JSON SHA-256 `cd9b9cc5effbff2df7139e8446f5465993493b96d054ee2ec15b44421c2cb21f` |
| 모델 | `qwen3.5:4b` |
| 모델 digest | `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04` |
| endpoint | `http://127.0.0.1:21434` |
| 생성 설정 | temperature 0, max output 2048, timeout 300초 |

선별 단계 수는 656 → 규칙 통과 127 → ML 통과 115 → Jev 통과 61 → 규칙 사실 판정 제외 49다. 이 49건을 재현할 때는 당시 요청·결과 해시가 모두 일치하는 `39ecf4f`와 `ownership-issue214.json`을 사용한다. 이후 커밋에서는 Jev 요청 가명화만 바뀌고 모델 결과를 다시 만들지 않았으므로 현재 요청 파일과 과거 결과를 섞지 않는다. 현재 분석기 입력을 만들 때는 PR #343의 `ownership-artex.json`을 사용해 최신 로컬 인가 근거를 반영한다. 기존 `funnel.llm.partial.jsonl`은 수정 전 60건이므로 입력으로 재사용하지 않는다.

비공개 bulk는 원본 파일의 바이트 해시를 검증한다. Git이 줄바꿈을 바꿀 수 있는 추적 JSON·JSONL은 키 정렬과 행 순서를 고정한 canonical 해시를 검증하므로 Windows와 Linux에서 같은 내용을 같은 입력으로 취급한다.

## 실행 경계

이 재실행은 현재 `analyze_stage2` 구현과 운영 프롬프트·출력 검증·내부 일관성 재질문을 그대로 쓴다. 다만 저장된 사례를 요청 단위로 재생하므로 운영 서비스의 창 집계, 작업 큐, DB 저장까지 포함한 종단 간 시험은 아니다. `qwen3.5:4b@21434`도 현재 기본 배포 모델을 뜻하지 않고 이 실험에서 지정한 로컬 모델이다.

주평가는 첫 번째 사례 실행의 최종 검증 판정이다. 오류와 판정 없음은 보류와 섞지 않고 상태·오류 코드로 먼저 보고한 뒤, 사용자 검토 관점의 보류 환산을 별도로 제시한다.

## 재현

이 결과는 분석기 `/16` 기준이다. `/16`은 이 실험 시점에 고정된 역사적 버전이고, 지금 develop은 이미 `/18`로 넘어갔다. `_validate_frozen_inputs`가 동결 입력의 `analyzer_version`을 현재 `ANALYZER_VERSION`과 맞춰보고 다르면 바로 거부하므로, 지금 체크아웃한 develop에서는 이 동결 입력을 그대로 실행할 수 없다. 재현하려면 [실험 커밋](https://github.com/AP-EYE/workspace/commit/5423862cce82d63f1cef0d215da15cfba71d78f3)(`5423862c`)을 쓰는 별도 작업 트리가 필요하다. 다른 버전의 분석기에 이 동결 입력을 섞어 쓰지 않는다.

기존에 쓰던 체크아웃을 전환하거나 되돌리지 말고, 저장소 루트에서 아래처럼 격리된 detached worktree를 새로 만들어 그 안에서만 작업한다.

```powershell
git worktree add -d ..\ap-eye-stage2-16-repro 5423862cce82d63f1cef0d215da15cfba71d78f3
Set-Location ..\ap-eye-stage2-16-repro
```

비공개 경로와 실행 결과는 `.runtime/issue349-stage2-49/` 아래에 둔다. 아래 명령은 방금 만든 worktree 안에서, 프로젝트 의존성을 설치한 전용 venv `.runtime/issue349-venv`를 활성화한 PowerShell로 실행했다.

```powershell
$env:PYTHONPATH = 'src'
$env:AP_EYE_STAGE2_PREFIX_PREVIEWS = '0'

python -m ap_eye.experiments.stage2_corrected_49 freeze `
  --private-bulk '<비공개 원본 경로>' `
  --output-dir .runtime/issue349-stage2-49/inputs-v1

python -m ap_eye.experiments.stage2_corrected_49 run `
  --input-dir .runtime/issue349-stage2-49/inputs-v1 `
  --output-dir .runtime/issue349-stage2-49/run-20261213-v1 `
  --endpoint http://127.0.0.1:21434 `
  --model qwen3.5:4b `
  --model-digest d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04

python -m ap_eye.experiments.stage2_corrected_49 score `
  --input-dir .runtime/issue349-stage2-49/inputs-v1 `
  --run-dir .runtime/issue349-stage2-49/run-20261213-v1 `
  --output .runtime/issue349-stage2-49/results-reproduced-v1.json
```

`freeze`와 `run`의 출력 경로는 새 디렉터리만 허용한다. `score`의 `--output`도 마찬가지로 매번 새 경로를 줘야 한다. `score()`는 지정한 출력 파일이 이미 있으면 실행 결과를 읽기 전에 바로 `FileExistsError`를 내므로, 이 문서가 참조하는 추적 파일인 `docs/research/2026-12-13-stage2-corrected-49/results.json`을 `--output`으로 주면 그 자리에서 실패한다. 재현을 다시 돌릴 때마다 `.runtime/issue349-stage2-49/` 아래에 `results-reproduced-v2.json`처럼 전과 겹치지 않는 파일명이나 디렉터리를 새로 고른다. 분석기, 텔레메트리 검증 또는 진행 출력에서 예외가 나면 `run.json`을 `incomplete`로 바꾸고 그때까지의 `cases.jsonl` 해시를 남긴다. 원인을 고친 뒤 기존 디렉터리를 이어 쓰지 않고 새 실행 디렉터리에서 처음부터 다시 실행한다. `score`는 완료되지 않은 실행, 다른 입력 잠금에서 나온 실행, 사례별 입력 해시가 바뀐 실행을 거부한다.

## 결과

2026-12-13 14:10:34Z부터 14:16:45Z까지 순차 실행했다. Python 3.13.5, scikit-learn 1.9.1, skops 0.16.0, Ollama 0.40.15를 사용했다.

- 49건 모두 상태 `ok`였고 입력 해시는 49개 모두 달랐다.
- `analyze_stage2`는 사례마다 한 번씩 총 49회 실행했다.
- 로그 규칙이 BOLA로 판정한 16건(정답 15건, 오탐 1건)은 모델 호출을 생략했다.
- 나머지 33건은 Qwen을 한 번씩 호출했고 모두 보류였다.
- 내부 재질문, 오류, 잘림은 0건이었다.

| 수정 정답 | BOLA 판정 | 보류 | 합계 |
| --- | ---: | ---: | ---: |
| BOLA | 15 | 8 | 23 |
| 정상 | 1 | 21 | 22 |
| 보류 | 0 | 4 | 4 |
| 합계 | 16 | 33 | 49 |

결정 판정 비율은 16/49(32.65%)이고, 결정한 16건 중 정답은 15건(93.75%)이다. BOLA 기준 정밀도는 93.75%, 재현율은 65.22%, F1은 76.92%다. 3단계 완전 일치율은 19/49(38.78%)지만, 고정 선별 코호트라 전체 트래픽 성능으로 일반화할 수 없다.

### 확인된 한계

1. 정상 1건을 규칙이 BOLA로 잘못 확정했다. `9a1bd96d258b795e72f6e08a21093107`은 `vuln-bank GET /api/v1/payments/merchant_id/{opaque}`이고 정답표 근거는 `no_payment_data_returned`다. 현재 요약은 응답의 조회 메타데이터를 내용 반환과 타인 소유로 읽어 `denied + returned`를 만들었다. 결제 데이터와 조회 메타데이터를 구분하는 후속 수정이 필요하다.
2. 놓친 BOLA 8건은 VulnShop 사용자 조회 7건과 주문 조회 1건이다. 모두 내용 반환은 확인됐지만 세션에서 요청자 신원을 확인하지 못해 권한 상태가 미확인으로 남았고 Qwen도 보류했다.
3. Qwen은 호출된 33건에서 결정 판정을 하나도 추가하지 못했다. 이번 결과에서 BOLA 15건을 잡은 주체는 모델이 아니라 로컬 로그 사실 규칙이다.
4. 결과는 정답표를 보지 않고 동결 입력을 실행한 뒤 별도 `score` 단계에서 계산했다. 원본 세션, 프롬프트와 모델 서술문은 `.runtime/`에만 있고 공개 결과에는 저장하지 않았다.

사례별 해시·범주형 판정·호출 계측은 [results.json](results.json)에 있다. LF 기준 파일 SHA-256은 `878eb02187f6d36cab497ef107aca058067b18684e277a2aee65b7477bfcb1ba`다.

## 설계 근거

- Timothy Kassis 외, *Scientific Agent Skills: A Library of Procedural Knowledge for Research Agents*, arXiv:2609.00065v2, 2026. 읽기 수준: 1차(제목·초록·Introduction·Limitations·Conclusion). 이 문서는 `experimental-design` skill 1.5의 절차 출처로만 사용했다. 논문 자체는 개별 skill의 효과를 과업 수준에서 검증하지 않았다고 밝히므로 성능 근거로 쓰지 않는다. <https://arxiv.org/abs/2609.00065>
- 사용한 skill release: Scientific Agent Skills v2.65.0, `experimental-design` 1.5.

## 관련 항목

- 이슈 #349
- 선행 PR #343
- `docs/research/2026-12-05-ml-jev-llm-funnel/README.md`
- `docs/research/2026-12-04-artex-ground-truth/ground-truth-656.jsonl`
