# 1차 선별

어떤 요청이 2차 LLM 분석으로 넘어갔는지 확인하는 폴더입니다. 선별 점수, 2차 전달 여부, 최종 판정을 각각 기록하세요.

## 기록 방법

1. 실험에 적용한 단계와 적용 순서를 적으세요.
2. 각 단계의 입력·제외·통과 건수를 적으세요. BOLA가 제외됐다면 건수를 적으세요.
3. 여러 단계를 같은 데이터로 비교한 실험은 [통합 평가](../09-integrated-evaluation/README.md)에 올리세요.

## 대표 기록

- 정답표 수정본을 기준으로 2차 LLM으로 넘어가는 건수를 재계산한 기록입니다. [#312 단계별 선별 비교](../09-integrated-evaluation/README.md#312-단계별-선별-비교)
- 정책 입력 유무, 규칙 필터 적용 여부, 사용한 정답표 조건을 확인할 수 있습니다. [#304 규칙 필터와 Jev 평가](../../research/2026-12-04-jev-policy-screening/README.md)

## 관련 폴더

- [규칙 필터](rules/README.md)
- [ML 선별](ml/README.md)
- [SemIf 선별](semif/README.md)
- [ML 모델 학습](model-training/README.md)
