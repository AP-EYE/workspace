# 로컬 언어 모델은 읽기 BOLA 판정에서 어떤 역할을 맡았나

[이슈 #287](https://github.com/AP-EYE/workspace/issues/287) · [11월 30일 조재현 교수 피드백](../../../review/2026-11-30-조재현.md) · 2026년 12월 13일

**로컬 모델을 인가 판단에 쓴 연구가 있다.** [BACGUARD](https://arxiv.org/pdf/2611.10157#page=6)는 7B·14B 모델을 실시간 차단에 사용했다. [Lin·Cheng·Mao](https://arxiv.org/pdf/2611.00738#page=55)는 현재 요청을 업스트림으로 보내기 전에 기존 관계 상태로 Allow·Review·Block을 정하고, 반환된 응답은 다음 요청을 위한 관계 학습에 쓰는 런타임 방법을 제시했다. 게이트웨이 로그로 위험을 사후 분석하는 방식도 설명했다. 이번에 원문을 확인한 6편 중 두 조건을 함께 충족하면서 **이미 끝난 조회 요청을 로컬 모델로 분석해 정상·보류·BOLA로 구분한 연구**는 찾지 못했다.

AP-EYE의 연구 질문은 로컬 모델이 선별을 통과한 요청 중 몇 건을 추가로 판정했느냐는 것이다. [#312 원자료](../2026-12-05-ml-jev-llm-funnel/funnel.llm.partial.jsonl)에서 정답표 수정 전 규칙으로 확정하지 못한 48건은 모두 보류로 집계됐다. 모델이 보류한 43건과 출력이 잘린 5건이다. 형식 오류 1건은 규칙이 이미 판정한 별도 12건에 속한다. 수정 후 [단계별 표의 49건](../../results/09-integrated-evaluation/README.md)은 전달 대상 수다. 두 수치로 모델이 미탐을 줄였다고 결론 내릴 수 없다.

## 연구와 도구가 판단하는 단위

비교 기준은 “이 사용자가 이 객체를 읽어도 된다는 사실을 어디에서 확인하는가”이다. 도구는 링크한 기능의 공개 문서만 대조했다. 표에서 TBD는 해당 출처로 확인할 수 없는 값이다.

| 연구·도구 | 모델과 역할 | 권한을 판단하는 근거 | 평가하거나 표시한 단위 | 확인 수준 |
|---|---|---|---|---|
| [BACGUARD](https://arxiv.org/pdf/2611.10157) | 로컬 Qwen 7B·14B를 포함한 실시간 차단 실험 | 앱의 세션과 DB에서 확인한 사용자·소유 관계 | 차단 여부와 정상 요청 오차단 | 2차 |
| [Cross-Evidence](https://arxiv.org/pdf/2611.00738) | 언어 모델 없이 인가 관계를 학습해 실시간 판정 또는 로그 기반 사후 분석 | 요청·응답에서 관찰한 사용자, 객체, 행위의 관계 | 현재 요청의 허용·검토·차단. 검토와 차단 모두 경보로 집계 | 2차 |
| [Lin 등, 트래픽 분석](https://arxiv.org/pdf/2607.16754) | 규칙 기반 위험 평가 | 과거 거래에 남은 객체 접근 기록과 신원 등 | 요청별 인가 위험. 읽기 BOLA 외의 위험도 포함 | 2차 |
| [Karate-BOLA-Guard](https://doi.org/10.1109/ACCESS.2025.3554960) | 로컬 Llama 3 8B 등으로 테스트 생성 | API 명세를 바탕으로 테스트의 권한 관련 항목을 평가 | 생성한 테스트의 품질 점수 | 2차 |
| [BacAlarm](https://arxiv.org/pdf/2512.19997) | LLM은 학습 자료 생성, 분류는 앙상블 모델. 로컬 실행 여부 TBD | 여러 요청의 연관성을 학습한 결과 | 복합 API 트래픽의 접근 통제 위반 여부 | 1차 |
| [IoT 보안 로그 연구](https://arxiv.org/pdf/2507.02390) | 로컬 3B·7B·8B 모델로 로그 분류 | 특정 객체의 조회 권한은 평가 대상에서 제외 | 정상 여부 또는 위협 유형 | 2차 |
| [Akto 역할별 테스트](https://docs.akto.io/api-security-testing/how-to/conduct-role-based-testing) | 모델 사용 여부 TBD | 지정한 역할에 허용된 접근 범위 | API 컬렉션의 역할별 테스트 결과 | 공식 문서 |
| [Cloudflare API Shield 위험 표시](https://developers.cloudflare.com/api-shield/security/bola-vulnerability-detection/) | 로컬 모델 사용 여부 TBD | 세션별 트래픽 패턴. 실제 인가 정책은 개발팀 확인 필요 | 위험 표시가 붙은 엔드포인트와 관련 세션 | 공식 문서 |
| [AP-EYE의 2차 분석](../../results/04-stage2-llm-analysis/README.md) | 로컬 Qwen3.5 4B 실험 | [로그에 남은 신원과 소유자 설정 등](../../results/05-context-information/README.md) | 개별 조회 요청의 정상·보류·BOLA | 저장된 실험 기록 |

## 논문에 인용할 때 주의할 점

**실시간 차단과 사후 판정의 차이.** BACGUARD가 정상 요청을 얼마나 차단했는지와 AP-EYE가 보류한 요청이 얼마나 되는지는 서로 다른 질문이다. 같은 모델 계열을 사용했더라도 사용할 수 있는 권한 정보와 결정 시점이 다르다.

**검토와 확정의 차이.** Cross-Evidence에서 검토 대상을 모두 경보로 세면 재현율이 100%다. 전체 요청 중 검토 비율은 43.74%, 차단 비율은 1.86%다. AP-EYE에서도 정답이 BOLA인 요청이 최종 단계까지 남았다는 사실과 그 요청을 BOLA로 확정했다는 사실을 구분해야 한다.

## 원문 검토 기록

제목·초록·서론·결론으로 연구 범위를 먼저 확인했다. 2차는 아래에 적은 방법·평가 절과 표를 추가로 대조했다. arXiv 문헌의 출판 여부는 별도로 확인하지 않아 아래에는 검토한 원고 버전을 적었다.

### 1. 로컬 모델을 쓰는 실시간 차단과 비교

Moses Ndebugre, [BACGUARD: Fact-Grounded Runtime Mitigation of Broken Access Control](https://arxiv.org/abs/2611.10157), 2026, arXiv 2611.10157v1. **2차** (§4.1, §5.1, §5.6, §5.8, §5.15, §8, §9, [저장된 원문](../../papers/BACGUARD_2611.10157.pdf)).

- 연구 질문은 앱이 보유한 인가 정보로 실시간 차단과 정상 요청 허용을 얼마나 정확히 구분할 수 있는가이다. 주 실험은 앱 6개에서 진행했고, 개발에 사용하지 않은 crAPI에서 별도로 검증했다([표 3](https://arxiv.org/pdf/2611.10157#page=5), [§5.15](https://arxiv.org/pdf/2611.10157#page=8)). [표 6](https://arxiv.org/pdf/2611.10157#page=6)의 로컬 모델 비교는 VAmPI 한 앱에 한정된다.
- 사전에 구분한 시나리오에서 Qwen2.5-Coder-7B 단독 구성은 정상 요청 60건 중 30건, 혼합 구성은 60건 중 0건을 잘못 차단했다. 혼합 구성에서 IDOR/BOLA는 규칙으로 판정했고, LLM은 VAmPI 응답의 정보 노출을 확인했다([표 4](https://arxiv.org/pdf/2611.10157#page=5), [§5.8](https://arxiv.org/pdf/2611.10157#page=7)). 이 차이를 모델 자체의 정확도 향상으로 해석할 수 없다.
- 저자는 “The guard relies on accurate and accessible data or identity stores.”라고 명시한다(§8, p. 10). **살림.** 로컬 모델 사용의 선례로 인용한다. 앱 DB를 참조하는 조건과 AP-EYE의 로그 기반 조건은 구분한다.

### 2. 검토를 경보에 포함한 연구와 비교

Siqi Lin, Qianheng Cheng, Yiping Mao, [Cross-Evidence Authorization State Learning for Runtime Detection of Broken Object-Level Authorization in Black-Box Web Applications](https://arxiv.org/abs/2611.00738), 2026, arXiv 2611.00738v1. **2차** (§8.6, §9.2, §9.8, §11.1, §11.5, §12, [저장된 원문](../../papers/CrossEvidence_2611.00738.pdf)).

- 앱 내부 권한표가 보이지 않을 때 트래픽만으로 인가 관계를 얼마나 신뢰할 수 있는지 살폈다. 합성 자료의 정답과 일곱 방법을 비교했다. 다섯 차례에 걸친 요청 총 64,400건에서 제안 방법의 평균 재현율은 100.00%, F1은 56.63%, 오탐률은 33.65%였다([표 17](https://arxiv.org/pdf/2611.00738#page=38)).
- 핵심 정의는 “both Review and Block are treated as positive risk predictions”이다([§11.1, 본문 53쪽](https://arxiv.org/pdf/2611.00738#page=54)). §9.2의 성능 수치는 이 집계 기준을 따른다. 실시간 판정에서는 현재 요청을 업스트림으로 보내기 전에 기존 상태로 Allow·Review·Block을 정하고, 반환된 응답은 그 결정을 바꾸지 않으며 다음 요청의 관계 학습에만 사용한다(§5, §7.2). 독립 앱에서의 검증은 후속 과제로 남았다(§9.8). **살림.**
- [§11.5](https://arxiv.org/pdf/2611.00738#page=55)에서는 미러링한 트래픽이나 게이트웨이 로그로 위험을 사후 분석하는 방식도 설명한다. AP-EYE도 로그를 사후 분석하며, 조회가 끝난 뒤 해당 요청에 돌아온 응답까지 그 요청의 판정 근거로 쓴다.

### 3. 요청별 위험을 평가한 연구와 비교

Siqi Lin 등, [A Non-Intrusive Traffic Analysis Framework for Authorization Risk Detection and Coordinated Response in Web Applications](https://arxiv.org/abs/2607.16754), 2026, arXiv 2607.16754v1. **2차** (§5.1~5.3, §6, §7, [저장된 원문](../../papers/TrafficAuthzRisk_2607.16754.pdf)).

- 연구진은 여러 트래픽 근거를 함께 사용할 때 인가 위험 분류가 어떻게 달라지는지 비교했다. 합성 정답은 정상 1,000건, 객체 접근 위험 600건, 그 밖의 권한·맥락 위험 400건이다. 전체 위험 1,000건 중 998건을 분류했고 정상 오탐은 0건이었다(표 2, 3).
- “The experiment contained no real user data”라는 범위 제한이 있다(§5.1, p. 9). **살림.** 요청별 결과를 다룬다는 공통점이 있다. 여러 위험 유형이 섞인 실험의 재현율을 읽기 BOLA 재현율로 인용할 수 없다.

### 4. 로컬 모델이 만든 테스트의 품질과 비교

Emil Marian Pasca 등, [LLM-Driven, Self-Improving Framework for Security Test Automation: Leveraging Karate DSL for Augmented API Resilience](https://ieeexplore.ieee.org/document/10942340), IEEE Access 13, 56861~56886, 2025. **2차** (§III, §IV-B·G, §V, [저장된 원문](../../papers/Karate-BOLA-Guard_ACCESS2025.pdf)).

- 검색 증강 생성이 테스트의 품질과 소요 시간에 미치는 영향을 물었다. 추가 운영 API 수는 초록(p. 56861)에 15개, 본문(p. 56870)에 10개로 적혀 있어 TBD로 둔다. 생성된 테스트를 기준표에 따라 1~5점으로 평가했다. Llama 3 8B의 GPU 평균 처리 시간은 143.76초였다(표 4, 6). 이는 개별 조회 요청의 판정 시간이 아니다.
- 운영 API 검증에는 “without executing the tests against production endpoints”라는 제한이 있다(주 5, p. 56870). **살림.** 로컬 모델을 BOLA 관련 연구에 사용한 선례다. 논문의 Accuracy는 테스트 품질 점수로, 정답을 맞힌 요청의 비율과 다르다.

### 5. 학습 자료 생성에 LLM을 쓴 연구

Yanjing Yang 등, [BacAlarm: Mining and Simulating Composite API Traffic to Prevent Broken Access Control Violations](https://arxiv.org/abs/2512.19997), 2025, arXiv 2512.19997v1. **1차** (초록, §I, §VIII, §IX, [저장된 원문](../../papers/BacAlarm_2512.19997.pdf)).

- 여러 요청의 맥락이 필요한 접근 통제 위반을 다뤘다. LLM은 학습 자료를 생성하고 별도의 앙상블 모델이 분류를 맡았다. 저자는 비교 방법보다 F1과 MCC가 향상됐다고 보고했다.
- 시험 자료는 “not directly obtained from real online operating environments”였다(§VIII, p. 13). **보류.** 요청 사이의 맥락을 본다는 점은 비슷하다. 로컬 언어 모델이 직접 판정한 실험으로 인용하지 않는다.

### 6. 소형 모델의 로그 분류와 비교

Jorge J. Tejero-Fernández, Alfonso Sánchez-Macián, [Evaluating Language Models for Threat Detection in IoT Security Logs](https://arxiv.org/abs/2507.02390), 2025, arXiv 2507.02390v1. **2차** (§3.1, §4.1~4.2, §5.2, §6, [저장된 원문](../../papers/IoTLogLM_2507.02390.pdf)).

- Edge-IIoTset의 위협 유형 정답을 사용해 전통적 ML과 로컬 언어 모델을 비교했다. 다중 분류 축소 자료 7,500건 중 시험용은 1,125건이었다. 미세조정한 DeepSeek 8B의 F1은 0.7479였다(표 4, 10).
- 저자는 장비 제약 때문에 “the experiments were executed with a subset of entries from the dataset”이라고 설명한다(§4.1, p. 7). **보류.** 소형 모델로 로그를 분류한 사례로만 쓴다. 특정 사용자의 객체 조회 권한을 정답으로 삼지 않았다.

## 검색 범위와 한계

- 2026년 12월 1일과 7일에 작성한 기존 조사 기록(로컬 작업 브랜치 `docs/287-related-work`, 커밋 `cb4dd3e`)의 문헌 후보를 출발점으로 삼았다. 기존 검색어에는 `small language model local LLM HTTP log anomaly detection web attack`, `API 인가 취약점 BOLA IDOR 탐지 논문 LLM`이 포함됐다.
- 12월 13일에는 arXiv 논문 색인과 공개 웹에서 `"broken object level authorization" "LLM" audit API traffic logs runtime access decisions abstention`, `"authorization" "API" "logs" local model traffic access control review LLM`, `"API" "access control" "BOLA" traffic logs audit local LLM model runtime evaluation abstention API logging research`를 검색했다. IEEE와 arXiv의 원문, Akto와 Cloudflare의 공식 문서를 대조했다.
- 소형 모델을 일률적인 매개변수 수로 정의하지 않고 논문이 명시한 크기와 실행 위치를 따로 적었다. 공개 원문을 기준으로 고른 비교 사례이므로 비공개 제품 내부 구현이나 유료 논문 전체에 대해서는 결론을 내리지 않는다.
