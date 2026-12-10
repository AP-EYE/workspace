# AP-EYE 실험·검증 결과

구성도에서 찾으려는 항목을 고르세요. 해당 폴더에서 대표 결과, 실험 조건, 원본 근거를 확인할 수 있습니다.

![AP-EYE 구성도. 트래픽 수집부터 1차 선별과 2차 LLM 분석으로 이어지는 흐름과, API 인벤토리·대시보드·승인 검사 흐름을 보여줍니다.](architecture.png)

이 구성도는 결과를 찾는 기준입니다. 구현 상태와 검증 범위는 각 결과 문서에서 확인하세요. [12월 7일 교수 피드백](../../review/2026-12-07-교수-피드백.md) · [전사 12:43~13:43](../../review/2026-12-07-녹취.md?plain=1#L60-L64)

## 결과 찾기

| 구성도 항목 | 확인할 내용 |
| --- | --- |
| [트래픽 수집](01-traffic-collection/README.md) | 요청이 수집됐는지, 적재에 얼마나 걸렸는지 |
| [피처 추출](02-feature-extraction/README.md) | 어떤 값을 피처로 만들었는지, 값이 없을 때 어떻게 처리했는지 |
| [1차 선별](03-stage1-screening/README.md) | 몇 건이 2차로 넘어갔는지, 선별에서 빠진 BOLA는 몇 건인지 |
| [ML 모델 학습](03-stage1-screening/model-training/README.md) | 어떤 데이터로 학습·검증했는지, 어떤 모델을 평가했는지 |
| [2차 LLM 분석](04-stage2-llm-analysis/README.md) | 정상·보류·BOLA 판정이 정답과 얼마나 일치했는지 |
| [맥락 정보](05-context-information/README.md) | 어떤 근거가 2차 LLM이나 ARTEX에 전달됐는지 |
| [API 인벤토리](06-api-inventory/README.md) | 관측 API와 OpenAPI 명세를 어떻게 대조했는지 |
| [대시보드](07-dashboard/README.md) | 화면에 표시된 상태와 결과를 어떻게 확인했는지 |
| [검사 승인](08-approved-testing/approval/README.md) | 승인 상태와 검사 상태가 어떻게 바뀌었는지 |
| [ARTEX](08-approved-testing/artex/README.md) | 승인 후 검사 결과가 생성되고 저장됐는지 |
| [격리 실행](08-approved-testing/isolated-execution/README.md) | 실행 통제의 허용·차단과 테스트 환경의 종료를 어떻게 확인했는지 |
| [통합 평가](09-integrated-evaluation/README.md) | 같은 사례가 여러 단계를 지날 때 건수와 상태가 어떻게 바뀌었는지 |

## 결과 추가하기

1. 결과를 확인한 단계의 README를 여세요. 같은 사례가 여러 단계를 거친 평가라면 [통합 평가](09-integrated-evaluation/README.md)에 기록하세요.
2. 기존 결과 문서가 있으면 단계 README의 `대표 기록`에 요약 한 줄과 링크를 추가하세요. 새 기록이 필요하면 해당 폴더에 `YYYY-MM-DD-실험이름.md`를 만드세요.
3. 아래 양식에 맞춰 실험 조건과 검증 범위를 적으세요.
4. 결과를 함께 참고해야 하는 단계의 README에 원본 결과 링크를 추가하세요. 데이터 버전 설명은 [데이터셋 문서](../dataset/README.md)에 연결하세요.

```markdown
# 실험 이름

- 질문에 대한 답을 첫 문장에 적으세요.
- 조건에 날짜, 코드 커밋, 데이터·정답표 버전, 실행 환경을 적으세요.
- 결과에 전체 건수와 결과별 건수를 적으세요. 비교군이 있으면 같이 적으세요.
- 한계에 확인한 범위와 추가 확인이 필요한 항목을 적으세요.
- 근거에 결과표, 비식별 증빙, 관련 이슈 링크를 붙이세요.
```

게시 가능한 근거를 링크하세요. 비공개 원본이 필요하면 결과 문서에 접근 조건을 적으세요.
