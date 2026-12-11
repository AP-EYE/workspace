# 로컬 LLM 기반 API 읽기 BOLA 탐지 플랫폼 개발 (가제)

> **작성 메모 (투고 전 삭제)**
> - 상태: 초안 틀. 4.3 결과는 새 데이터로 Akto와 AP-EYE를 다시 돌린 뒤 채운다. 수치가 없는 곳은 `TBD`다.
> - 형식: 한국융합보안학회 논문지 양식을 참고한다(국문 요약, 영문 ABSTRACT, Key words, 번호 절, 번호 참고문헌). 투고 직전에 학회 양식 파일로 옮긴다.
> - 제목: 현재 가제는 위와 같다. 대안 "로컬 LLM 기반 읽기 BOLA 탐지를 적용한 API 보안 플랫폼 개발". 팀 논의 후 확정한다.
> - 작성 원칙: 주장마다 레포의 실측 문서나 코드를 근거로 단다(`> 근거:` 줄). 근거 없는 주장은 넣지 않는다. 논문 인용은 읽기 수준(1차, 2차, 초록만, 원문 미확인)을 참고문헌 옆 메모에 적는다.
> - **제목 확인 필요**: 로컬 LLM이 판정에 기여하는지 아직 최신 코드로 잰 결과가 없다. 12/05 예비 실험(#312)에서는 로컬 LLM(qwen3.5:4b)이 남은 48건을 모두 보류로 답했지만, 그 뒤 바뀐 것이 있어 이 결과로 판단하지 않는다.
>   - 12/06 LLM 응답 잘림 수정(`b657be5`, Ollama `num_ctx` 16384). 12/05의 48건에는 잘림 5건이 보류로 들어가 있었다.
>   - 12/06 정답표 수정(#302, BOLA 33→35, 보류 39→10). LLM 판정은 수정 전 정답표로 채점됐고 다시 돌리지 않았다.
>   - 12/07~08 Jev 입력 가명화·호출 순서 수정(`bba611d`, `a617d8a`).
>   - #335 Akto 재실험과 같은 데이터로 LLM을 다시 돌린 뒤, LLM의 기여가 보이지 않으면 제목과 1.2절의 "로컬 LLM 기반"을 바꾼다.
>   근거: `docs/research/2026-12-05-ml-jev-llm-funnel/README.md`
> - **저자**: 이름만 적었다. 순서·소속·교신저자 표기는 팀 논의 후 투고 양식에서 정한다.

곽민경, 심재훈, 임성빈, 양유상, 최한림, 조재현

## 요약

API의 객체 수준 인가 취약점(BOLA)은 OWASP API Security Top 10 2023에서 1위에 오른 위험이다[1]. Akto와 같은 재전송 기반 API 보안 도구는 저장된 요청의 인증 정보를 바꿔 다시 보낸 뒤 응답 코드와 응답 유사도로 취약 여부를 정한다. 이 방식은 조회한 데이터의 주인이 누구인지, 공개된 데이터인지를 알지 못한다. 그래서 공개 데이터나 본인 데이터 조회를 취약점으로 오인하고, 검사 대상 선정 조건에 맞지 않는 API는 아예 검사하지 않는다. 본 연구는 오픈소스 API 보안 도구 Akto에서 이러한 미탐과 오탐을 실측으로 확인하고, 운영 트래픽에서 읽기 BOLA를 찾는 플랫폼 AP-EYE를 개발하였다. AP-EYE는 게이트웨이 로그에서 요청자와 조회 객체의 소유 관계를 추출하고, 규칙과 머신러닝으로 의심 요청을 단계적으로 선별한 뒤, 데이터를 외부로 보내지 않는 로컬 LLM이 정상·보류·BOLA로 판정한다. 같은 데이터에서 Akto와 비교한 결과 `TBD`.

## Development of a Local LLM-Based Platform for Detecting Read BOLA in APIs (가제)

### ABSTRACT

`TBD` (국문 요약 확정 후 번역)

Key words : API Security, Broken Object Level Authorization, Authorization, Local LLM, Traffic Analysis

---

## 1. 서 론

### 1.1 연구 배경

BOLA는 서버가 요청한 객체에 대한 접근 권한을 객체 단위로 확인하지 않아, 권한이 없는 사용자가 다른 사람의 객체에 접근할 수 있는 취약점으로, OWASP API Security Top 10에서 1위를 차지하고 있다[1]. HackerOne에 공개된 버그 바운티 보고서 107건을 분석한 연구에서도 84건이 BOLA로 확인되었다[11]. BOLA 요청은 서버 입장에서 정상 요청과 형태가 같고 대개 성공 응답을 돌려주므로, 오류나 특정 패턴으로 찾기 어렵다[12].

> 근거: [1] OWASP API1:2023. [11] `docs/research/논문 정리/BOLA in the Wild.md`(107건 선별, 84건 BOLA). [12] Unit 42 블로그 "BOLA doesn't trigger any errors or exhibit specific behavior". 정의는 OWASP의 원인(객체 단위 권한 검사 누락)과 2.3절 판정 기준(권한 없는 사용자에게 남의 객체가 반환됨)을 함께 담았다.
> 메모: 국내 금융권 사고 기사는 원인이 BOLA로 확인되지 않아 근거로 쓰지 않는다. ARTEX 관련 공개 분석은 4.2절 데이터 설명에서만 쓴다.

기존 도구와 연구는 주로 테스트 계정을 바꿔 요청을 다시 보내는 능동 진단을 쓴다[2][3][4]. 이 방식은 "다른 사용자의 요청이 성공하면 위반"이라는 규칙에 기대므로, 원래 누구나 볼 수 있는 공개 데이터에서도 경고를 낸다[4]. 본 연구가 Akto를 실측한 결과에서도 본인 데이터나 공개 범위 안의 데이터를 정당하게 조회한 요청에 경고를 냈고, 미리 정한 검사 대상 선정 조건에 맞지 않는 목록 조회 API는 검사하지 않아 실제 취약점을 놓쳤다(2.2절).

> 근거: [4] EvoMaster "남의 리소스 접근=위반으로 단순화하면 오탐" (`docs/research/논문 정리/EvoMaster - Enhancing REST API fuzzing.md`). 정당 조회 오탐과 선정 조건 미탐은 2.2절 <표 1>.

### 1.2 연구 목표

본 연구는 테스트 요청을 따로 만들어 보내지 않고 운영 트래픽과 엔드포인트 정책 설정으로 읽기 BOLA를 찾으며, 판단 근거가 부족한 요청은 보류로 분리하는 API 보안 플랫폼 AP-EYE를 개발하는 것을 목표로 한다. 연구 범위는 데이터를 바꾸지 않는 조회(GET) 요청으로 한정한다.

먼저 오픈소스 API 보안 도구 Akto를 테스트 앱에 적용해 미탐과 오탐이 생기는 원인을 확인하였다. 이어 그 원인마다 대응하는 단계를 설계하였다. 게이트웨이 로그에서 요청자와 객체 소유자를 연결하고, 규칙 필터·머신러닝·분류 모델로 검사할 요청을 줄인 뒤, 로컬 LLM이 정상·보류·BOLA 세 단계로 판정한다. 로컬 LLM을 쓰는 이유는 보안 인력이 부족하고 데이터를 외부로 보낼 수 없는 소규모 조직에서도 운영할 수 있게 하기 위해서다.

> 근거: 목표 문장 `arch/architecture.md` "목표", 로컬 모델 이유 `docs/model-local-setup.md`.

논문의 구성은 다음과 같다. 2장에서 기존 도구와 선행 연구를 살펴보고 Akto 실측으로 한계를 확인한다. 3장에서 AP-EYE의 단계적 판정 체계를 설명한다. 4장에서 구현 환경과 평가 결과, 한계를 제시하고, 5장에서 결론을 맺는다.

---

## 2. 관련 연구 및 한계 분석

### 2.1 기존 BOLA 탐지 방식

#### 2.1.1 명세·퍼징 기반 능동 진단

RESTler는 클라우드 REST API의 보안 규칙을 제안하고, 다른 사용자의 토큰으로 다시 요청해 성공하면 위반으로 본다[3]. EvoMaster는 REST API 퍼징에 인가 위반 검사를 더했고, 이런 단순 규칙이 오탐을 만든다는 점을 지적하였다[4]. 이후 연구들은 공개 데이터와 본인 데이터를 구분하는 방법을 더했다. AuthScope는 로그인하지 않은 상태로 앱을 실행해 볼 수 있는 데이터를 공개로 보고 제외하였고[15], AuthProbe는 두 계정의 목록 API 결과로 소유권을 정해 오탐을 줄였다[5]. BACScan은 두 세션의 탐색 결과에서 주소와 내용이 같으면 공개로 판단하였으며, 실제 앱 20개에서 기존 도구(EvoCrawl, BurpSuite)와 정밀도·재현율을 비교해 기존 도구의 오탐·미탐 원인을 응답만 보고 판정하는 방식에서 찾았다[6]. 다만 크롤러가 탐색하지 못한 페이지는 놓치며, GET 요청에는 성능 문제로 토큰을 넣지 않았다[6]. BACFuzz는 역할 계층에 따른 권한 위반을 찾지만 객체 상태에 따른 권한은 범위 밖으로 두었다[7]. 이들은 테스트 요청을 직접 만들어 보내야 하며, 대부분 공개·공유·본인 데이터를 판단할 근거가 부족할 때 이를 따로 표시하지 않는다.

> 근거: `docs/research/선행연구 직접 비교 - 객체별 권한 판단.md`, `docs/research/api Bola 탐지 툴 조사/BOLA 툴 비교표 (Claude).md`. 같은 문서 90행: 읽은 9편 중 보류율을 지표로 보고한 연구를 찾지 못함.
> [15] AuthScope, [7] BACFuzz: 같은 문서 비교표(110~114행)와 "공개 필터 계열의 뿌리"(`docs/research/논문 정리.md`). "대부분": 팀 비교표에서 EvoMaster는 일부 규칙에 "결론 불가"를 낸다(`BOLA 툴 비교표 (Claude).md` 2절).
> [6] BACScan 읽기 수준: 1차 + 2차 일부(2.3, 5.3, 6절, 표 1·3). 원문 `docs/research/data/bacscan.txt`.
> - 표 1: 정답 세트에 **Memos-0.9.0**(알려진 취약점 4 + 5, IDDE 27개)이 있다. 우리 Memos 평가 자료도 같은 0.9.0이며, BACScan이 쓴 앱이라 골랐다(`docs/dataset/읽기 탐지 테스트 자료 선정 결과.md`).
> - 표 3: EvoCrawl·BurpSuite·BACScan의 TP·FP·FN·정밀도·재현율을 읽기(RBAC)와 변경(MBAC)으로 나눠 비교. 4.3절 <표 3> 형식으로 그대로 가져온다.
> - 2.3절: 응답 기반 판정은 "읽기(RBAC)에는 대체로 잘 맞는다"고 본다. 우리는 읽기에서도 공개·공유·본인 데이터를 구분하지 못하면 오탐이 난다는 점(<표 1> Akto 실측)으로 차이를 설명해야 한다.
> - 6절: "excluding token insertion for GET requests is primarily a performance trade-off" → GET 요청 토큰 삽입 제외는 성능 때문. 크롤러 탐색 누락으로 미탐.

#### 2.1.2 LLM 기반 진단

최근에는 LLM으로 BOLA 검사를 자동화하는 시도가 나왔다. BOLABuster는 OpenAPI 명세만으로 취약 가능 엔드포인트와 호출 순서를 찾고, LLM이 테스트 스크립트를 만들어 실행한 뒤 AI 판정을 사람이 검증한다[12]. Karate-BOLA-Guard는 로컬에서 실행한 LLM(Llama 3 8B, Mistral, Phi-3 Mini 등)과 검색 증강 생성으로 BOLA 테스트 코드를 만들고 반복해서 개선한다[13]. 다만 생성한 테스트를 실제 API에 실행하지 않고 코드의 품질을 1~5점으로 평가했으며, 오탐은 향후 과제로 남겼다[13]. 퍼저와 LLM을 결합한 연구는 LLM이 직접 퍼징할 때보다 실행 기록을 근거로 판단할 때 성공률이 높았다고 보고하였다[14]. 이 연구들도 명세를 바탕으로 요청을 만드는 능동 진단이며, 운영 트래픽으로 판정하거나 보류를 분리하지는 않는다. 특히 BOLABuster와 Karate-BOLA-Guard는 정답표와 대조한 오탐·미탐을 보고하지 않았다[12][13].

> 읽기 수준: [12] 블로그 전문 확인. [13] **1차**(제목, Abstract, I절, IV.G 한계, V·VI절. `docs/papers/Karate-BOLA-Guard_ACCESS2025.pdf`). [14] **초록만 확인**(본문 2028-06 엠바고).
> [13] 근거 문장:
> - III.F: "since we don't execute our test against production API, their focus is on generation" → 생성한 테스트를 운영 API에 실행하지 않고 생성에 초점을 둔다.
> - IV.G: "The potential for generating tests that incorrectly identify non-existent vulnerabilities needs further investigation" → 없는 취약점을 잡는 테스트(오탐)는 추가 연구가 필요하다.
> - 로컬 실행: III절 "Local execution ensures data privacy". 상용 모델과의 비교는 없음(1차 범위에서 찾지 못함).
> - 2차 읽기 후보: 로컬 모델 간 비교(속도·토큰·편차 CoV)는 우리 4.2절 보조 실험(로컬 vs 상용)의 지표 설계에 참고할 수 있다.
> 메모: [14]의 대상 앱(crAPI, VulnBank, DVAPI)과 [13]의 대상 앱(VAmPI, crAPI)이 우리 데이터셋과 겹친다. 4.2절에서 대비할 수 있다.
> 메모: LLM 기반 선행연구 조사는 #287(재훈)과 범위가 같다. 결과를 받아 보강한다.

#### 2.1.3 트래픽·런타임 기반 탐지

운영 트래픽을 분석해 인가 위험을 찾는 연구도 있다. 비침습 트래픽 분석 프레임워크는 접근 이력과 사람이 정한 가중치로 경보를 내지만, 규칙과 가중치를 앱마다 다시 맞춰야 한다고 밝혔다[10]. IDORacle은 소스 코드와 데이터베이스 계층을 계측해 런타임에 객체 수준 인가를 강제하며, 공개·그룹 데이터를 정책으로 등록해 처리한다[9]. BolaZ는 소스 코드의 데이터 흐름을 분석해, 사용자에게 ID를 돌려준 API의 결과를 그 사용자가 접근할 수 있는 범위로 본다[8]. 소스 접근이 필요한 방식은 블랙박스 환경에 바로 쓰기 어렵다.

정리하면, 테스트 요청을 만들지 않고 트래픽으로 판정하면서, 근거가 부족한 요청을 보류로 분리하고, 정답표와 대조해 오탐·미탐과 보류 비율을 함께 보고한 연구는 본 연구의 조사 범위에서 찾지 못하였다.

> 근거: `docs/research/선행연구 직접 비교 - 객체별 권한 판단.md` 226~270행(인용문과 절 번호 있음). [8] BolaZ 236~252행("BolaZ uses SELECT statements of P-APIs as MSG intervals of resource IDs"), 113행 비교표.
> 마지막 문단: 같은 문서 16·90·327행("읽은 논문 9편의 평가에서 보류율이나 판정 불가 비율을 지표로 보고한 것은 찾지 못했다"). "없다"가 아니라 "조사 범위에서 찾지 못했다"로 쓴다.

### 2.2 Akto 실측으로 본 한계

Akto는 저장된 트래픽에서 API를 고르고, BOLA 템플릿으로 인증 정보나 사용자 ID를 바꿔 다시 보낸 뒤 응답 코드·길이·유사도로 판정하는 오픈소스 도구다[2]. 본 연구는 Akto 1.78.5를 테스트 앱 Memos와 wger에 적용해 다음 한계를 확인하였다. Memos는 BACScan[6]의 정답 세트에 포함된 것과 같은 0.9.0 버전을 썼다. 실측 자료는 두 가지다. 96건 기준선은 Akto에 기본으로 들어 있는 BOLA 템플릿 3종, 즉 인증 토큰을 다른 사용자 것으로 바꾸는 `REPLACE_AUTH_TOKEN`, 요청에 사용자 ID 파라미터를 더하는 `ADD_USER_ID`, 요청 속 사용자 ID 값을 바꾸는 `FUZZ_USER_ID`를 정답 케이스 96건(wger 60, Memos 36)에 돌린 결과이고, 66건 분석(#38)은 정답 케이스별로 템플릿이 검사를 건너뛰거나 오탐을 낸 원인을 템플릿 원문과 대조한 것이다.

<표 1> Akto 실측에서 확인한 한계

| 한계 | 사례 | 원인 | 근거 자료 |
|---|---|---|---|
| 검사 대상 선정 단계의 미탐 | 정답 BOLA 22건 중 단건 조회 8건은 모두 탐지했지만, 목록 조회 14건(Memos `GET /api/memo?creatorId=…` 8건, wger 6건)은 모든 템플릿에서 실행 전에 제외되어 0건 탐지. 전체 96건 중 44건(45.8%)이 검사되지 않음 | 요청에 식별자가 있어야 검사 대상으로 고름. 목록 조회는 요청에 식별자 없이 응답에 남의 데이터가 섞여 나와 선정 조건을 통과하지 못함 | 96건 기준선, 66건 분석 |
| 요청 단위로 판정하지 않는 오탐 | 정답이 정상인 Memos 단건 조회 6건(본인 메모, 로그인 사용자에게 공개된 메모 조회)을 BOLA로 판정 | 그 요청의 요청자와 응답 데이터의 주인·공개 범위를 보지 않고, 토큰을 바꿔 다시 보낸 응답이 원래 응답과 90% 이상 같으면 BOLA로 판정 | 66건 분석, 96건 기준선 |
| 사용자 식별 필드 이름의 하드코딩 | Akto의 ID 변조 템플릿 `FUZZ_USER_ID`는 `user_id`, `uid`, `account_id`, `customer_id` 등 정해진 이름 목록에 맞는 필드만 대상으로 삼음. Memos의 `creatorId`와 wger의 경로 ID는 목록에 없어 단건·목록 모두 제외됨 | 앱마다 다른 소유자 필드 이름을 로그에서 찾지 않고 템플릿에 고정함 | 템플릿 YAML, 66건 분석 |

또한 Akto는 검사한 요청을 경고와 무경고 둘로만 나누므로, 2행처럼 공개 범위를 확인하지 않은 요청도 BOLA로 확정된다.

> 근거:
> - Memos 0.9.0 = BACScan 정답 세트: `docs/research/data/bacscan.txt` 표 1, `docs/dataset/읽기 탐지 테스트 자료 선정 결과.md`.
> - 96건 기준선 수치: `docs/akto/baseline/summary.md` 결과 표(검사 52 / 미검사 44, 단건 8/8, 목록 0/14).
> - **표에서 뺀 것과 이유**: (a) 기준선 오탐 14건 중 12건은 Akto가 같은 인증을 지우는 동작 때문에 같은 세션을 다른 문자열로 넣은 대조군이라 두 사용자 사이 오탐이 아니다(summary.md 2번). (b) #38의 wger 자기 조회 오탐 4건은 엔드포인트가 실제로 취약해서 생긴, 요청 단위 채점상의 오탐이다(skip.md 1-B). 두 경우 모두 Akto의 한계로 내세우기 어려워 본문 사례에서 뺐다. 2행 근거로는 기준선의 PROTECTED 메모 정상 조회 오탐 2건(Memos-008, 014, summary.md 3번)도 함께 쓸 수 있다.
> - "미검사 44건 = 판정 불가 상태 없음"으로 쓰지 않는다: Akto 화면은 Skip 목록과 사유를 보여 준다(`06_skipped_23-1.png`). 차이는 Skip이 "검사하지 않음"이고, AP-EYE의 보류는 "검사했으나 근거 부족"이라는 점이다.
> - 1행: `docs/akto/baseline/runs/20261015-memos/README.md`, `report.md` 5절(템플릿별 Skip 사유 표), 스크린샷 `screenshots/06_skipped_23-1.png`, `06b_skipped_reason-1.png`~`-5.png`("Request API failed to satisfy api_selection_filters block, skipping execution"), `07_novuln_6.png`(검사 후 통과 목록에 `GET /api/memo` 없음). `docs/akto/three-way-eval/2026-10-27-A-B-C-memos36-comparison.md`.
>   원인 분석: **`docs/akto/issue-38/skip.md` 2절(#38)**. 템플릿별 Skip 원인을 import한 YAML 행 번호와 실측 Error message로 대조했다. 목록 BOLA 미탐의 결정적 원인은 원인 ②(`REPLACE_AUTH_TOKEN`·`PARAMETER_POLLUTION`의 `private_variable_context: gt 0`, 요청에 식별자 0개)다. 원인 ①(이름 불일치)은 `FUZZ_USER_ID`, 원인 ③(버전 경로 없음)은 `OLD_VERSION`, 원인 ④(인증 검사)는 `ADD_USER_ID`가 Memos 목록에서 먼저 걸린 경우다. 템플릿×대상 매트릭스는 같은 문서 3절.
> - 기준선 전체: TP 8, FN 14, FP 14, TN 30, 해당없음(정상인데 미검사) 30, 재현율·정밀도 각 36.4%(`docs/akto/baseline/summary.md`, `docs/akto/2026-10-24-akto-artex-three-way-evaluation-plan.md:9`).
> - 2행: `docs/akto/issue-38/skip.md` 1-A절(HAR 케이스별 수집, `REPLACE_AUTH_TOKEN`, Memos-002, 003, 008, 014, 020, 021). Burp로 한꺼번에 수집했을 때는 대신 `POST /api/memo` 생성 요청에 오탐 1건이 났다(`docs/akto/baseline/runs/20261015-memos/README.md`). 수집 방식에 따라 오탐 종류가 바뀐다는 점도 #38에 실측돼 있다.
> - #38 합계(정답 66건 = wger 30 + Memos 36): 재현율 36.4%(8/22), 정밀도 44.4%(8/18). 96건 기준선과는 대상 수가 다르니 한 수치로 섞지 않는다.
> - 3행: 실행에 쓴 템플릿 YAML(`docs/akto/baseline/runs/20261015-memos/templates/`)의 `api_selection_filters`.
>   - `BOLA by Accessing Existing User Data Through User ID Fuzzing.yaml` 81·86행(`FUZZ_USER_ID`): 요청 본문·쿼리의 키가 `^UserId$|^user_id$|^uid$|^member_id$|^profile_id$|^account_id$|^customer_id$|username …` 정규식에 맞아야 선정. `creatorId`는 맞지 않음.
>   - `IDOR by adding user id in query params.yaml` 86~87행(`ADD_USER_ID`): `param_context` `param: user|customer`. 다만 Memos 목록에서는 이 조건보다 인증 검사가 먼저 걸려 제외됐다(#38 원인 ④). 그래서 이 템플릿은 3행 근거에서 보조로만 쓴다.
>   - `BOLA by changing auth token.yaml` 81~82행(`REPLACE_AUTH_TOKEN`): `private_variable_context: gt: 0`. 1행(목록 미탐)의 결정적 근거다.
>   - 팀 보고와 일치: 11/30 피드백 "Akto의 고정된 소유자 필드", 12/07 녹취 10:36~11:41 "하드코딩 되어 있는 걸 못 잡았었잖아요".
>   - Akto 원본 위치(고정 커밋): 템플릿 저장소 `akto-api-security/tests-library`. 실행본과 원본이 같은지는 `docs/akto/2026-10-04-akto-deep-analysis.md:54`의 주의대로 실행 버전 기준으로 적는다.
> - **새 데이터로 Akto를 다시 돌리면 이 표의 수치를 새 결과로 바꾼다.**

### 2.3 읽기 BOLA 판정이 어려운 이유

같은 조회 요청이라도 응답 데이터의 성격에 따라 판정이 달라진다. 누구나 볼 수 있는 공개 데이터, 요청자 본인의 데이터, 공유받은 데이터를 조회한 것은 정상이다. 다른 사용자의 비공개 데이터를 받은 경우만 BOLA다. 그런데 트래픽만 보고는 응답 데이터의 주인과 공개 범위를 항상 알 수 없다. 근거가 부족한데도 정상이나 BOLA로 확정하면 미탐이나 오탐이 된다. 그래서 본 연구는 근거가 부족한 요청을 보류로 분리하고 사람이 확인하게 한다.

> 근거: `docs/research/BOLA 확정·보류 판정 4줄 정리.md`, `docs/research/2026-10-02 목록 조회 판정 브리핑 최종안.md`. 사례 표(공개·본인·공유·타인 비공개)를 <표 2>로 넣을지 검토.

---

## 3. 트래픽 기반 읽기 BOLA 단계적 판정 체계

### 3.1 설계 방향

AP-EYE는 다음 원칙으로 설계하였다.

1. 운영 트래픽을 관찰하고 알리며, 자동으로 차단하지 않는다.
2. 검사 대상을 미리 고르지 않고 게이트웨이를 지난 모든 조회 요청을 입력으로 삼는다(<표 1> 1행 대응).
3. 비용이 낮은 규칙부터 적용하고, 남은 요청만 비용이 큰 모델에 보낸다.
4. 판단 근거가 부족하면 확정하지 않고 보류한다.
5. 데이터를 외부로 보내지 않도록 로컬 LLM을 기본으로 쓴다.

> 근거: `arch/architecture.md` "설계 원칙".

[그림 1] AP-EYE 구성도 (`docs/results/architecture.png`)

### 3.2 트래픽 수집과 피처 추출

게이트웨이(nginx)에 로깅 모듈을 붙여 요청과 응답을 기록하고, 인증 토큰은 원문 대신 지문으로 바꿔 저장한다. 수집한 로그는 요청 단위 피처로 바꾼다. 핵심 피처는 요청자와 조회 객체 소유자가 다른지(`owner_is_other`)와 같은 사용자의 최근 요청 이력이다.

요청자와 소유자를 연결하려면 응답에서 소유자를 나타내는 필드를 알아야 한다. Akto처럼 필드 이름을 템플릿에 고정하면 앱마다 다른 이름의 소유자 필드를 놓치므로(<표 1> 3행), AP-EYE는 로그에서 소유자 필드 후보를 점수로 추천하고 운영자가 확정한다.

> 근거: `src/ap_eye/gateway/log.js`, `docs/research/2026-11-23-request-features/README.md`(#232), `docs/research/2026-11-25-owner-field-suggestion/README.md`(#235, #309).
> 메모: 추천 성능은 일상 로그 평가(#308) 결과가 나오면 넣는다.

### 3.3 1차 선별

1차 선별은 세 단계다.

1. **규칙 필터**: 실패 응답, 공개 API, 본인 범위 조회를 제외한다. 어떤 엔드포인트가 공개 API이고 본인 범위 조회인지는 운영자가 엔드포인트 정책으로 정한다.
2. **머신러닝**: 정상 조회 위주로 비지도 학습한 Isolation Forest가 요청 1건마다 이상 점수를 매겨, 정상으로 보이는 요청을 더 거른다.
3. **분류 모델 선별(Jev)**: 엔드포인트 정책을 함께 주고 정상·의심·정보 부족 중 하나를 고르게 해 정상 후보를 거른다. 요청자와 소유자가 다르면 바로 2차로 보낸다.

> 근거: ML `docs/214-request-ml-benchmark.md`(pyod IForest, 요청 단위, 비지도), `docs/research/2026-11-27-vulnshop-ml-evaluation/README.md`. Jev `docs/research/2026-12-04-jev-policy-screening/README.md`(#304), `docs/research/2026-12-04-jev-artex/README.md`(#293).
> **메모(중요): Jev는 TypeSafe의 분류 서비스이고 폐쇄 API다**(`docs/guides/semif-first-stage-manual.md:13`, `docs/plan/교수 요구사항 총정리.md:48`). 1.2절과 3.1절의 "데이터를 외부로 보내지 않는다"는 원칙과 맞지 않는다. 논문에서는 (1) Jev 자리에 로컬 대체재(SemIf + Qwen3-4B)를 쓴 결과를 넣거나, (2) Jev를 외부 API로 쓰는 선택 구성이라고 밝히고 가명화 입력을 보낸다고 적어야 한다. 팀 논의 필요.
> 메모: ML 단독 성능의 한계도 있다. 같은 IForest 모델의 정상 오탐률이 데이터를 3배로 늘리자 3.33%에서 17.35%로 올랐다(`docs/214-request-ml-benchmark.md:124`).
> 메모: 교수님 요청(12/07) "규칙과 ML의 배치를 바꾼 근거를 데이터로". 예비 결과: ML을 맨 앞에 두면 656건 중 462건이 남고, 규칙 필터를 먼저 두면 127건이 남는다(#312). 새 데이터로 다시 확인한다.

### 3.4 2차 판정

1차 선별을 통과한 요청은 같은 세션의 이전 요청, 요청자 확인 여부, 소유자 정책 등 판정 근거와 함께 2차로 보낸다. 근거가 충분한 조합(요청자 확인 + 소유자 전용 정책상 거부 + 내용 반환)은 규칙으로 바로 판정한다. 나머지는 로컬 LLM이 정상·보류·BOLA 중 하나와 판정 이유를 낸다. LLM에 원본 로그 대신 규칙으로 추출한 판정 근거를 전달한다.

> 근거: `docs/research/2026-12-01-app-independent-context/README.md`(#280), `src/ap_eye/verdict/read_bola.py`, `docs/research/2026-12-05-ml-jev-llm-funnel/README.md`(#312).
> 메모: "판정 근거를 전달하면 BOLA를 덜 놓친다"는 12/07 회의 보고는 정답표 기준 수치가 필요하다.

### 3.5 Akto 한계와 AP-EYE 대응

<표 2> Akto 한계별 AP-EYE 대응

| Akto 한계 (<표 1>) | AP-EYE 대응 | 단계 |
|---|---|---|
| 1행. 검사 대상 선정 단계의 미탐 | 대상을 미리 고르지 않고 게이트웨이를 지난 모든 조회 요청을 선별 입력으로 삼음. 목록 조회도 응답 속 객체의 소유자를 요청자와 비교 | 3.2, 3.3 |
| 2행. 요청 단위로 판정하지 않는 오탐 | 요청마다 요청자와 응답 객체의 소유자를 비교하고, 엔드포인트 정책(공개·본인 범위)으로 정당 조회를 제외. 남은 요청은 소유자 정책과 응답 내용까지 보는 규칙 판정과 LLM 판정 | 3.2, 3.3, 3.4 |
| 2행. 경고·무경고 둘로만 판정 | 근거가 부족한 요청은 보류로 분리해 사람이 확인 | 3.4 |
| 3행. 사용자 식별 필드 이름의 하드코딩 | 로그 기반 소유자 필드 추천 후 운영자가 확정 | 3.2 |

> 메모: 승인 검사(ARTEX)와 대시보드는 플랫폼 구성으로 한 문단만 쓸지, 범위 밖으로 둘지 결정 필요.
> 메모: 3장에 요청 1건이 단계를 거치는 예시(예: Memos 목록 조회가 소유자 비교로 2차까지 가는 과정)를 넣으면 <표 2>가 읽기 쉬워진다. 새 문단이라 팀 확인 후 추가.

---

## 4. 구현 및 평가

### 4.1 구현 환경

| 구성 | 구현 |
|---|---|
| 수집 | nginx 1.31.5 게이트웨이와 로깅 모듈 `log.js`, Filebeat 9.5.6 |
| 저장·검색 | Elasticsearch 9.5.6, PostgreSQL |
| 피처·선별 | Python 3.11, Isolation Forest(pyod) |
| 1차 분류 모델 | Jev(TypeSafe, 외부 API) 또는 로컬 SemIf + Qwen3-4B `TBD (논문에 쓸 구성)` |
| 2차 판정 | Ollama 위의 로컬 LLM `TBD (최종 모델. #312 예비 실험은 qwen3.5:4b)` |
| 대시보드 | Python 웹 서버와 HTML·JavaScript 화면 |
| 배포 | Docker Compose |

> 근거: `src/docker-compose.yml`(nginx, Filebeat, PostgreSQL, Python 이미지), `src/docker-compose.demo.yml`(Elasticsearch), `src/ap_eye/dashboard/server.py`와 `web/`, `docs/model-local-setup.md`(Ollama). 버전과 모델은 최종 실험 시점 커밋 기준으로 다시 확인한다.

### 4.2 실험 설계

- **데이터셋**: #289 개발 데이터(crAPI, DVAPI, vuln-bank, VulnShop. 버전 `TBD`). Akto 재실험은 #335. 원본으로 보호 내용 반환을 확인한 정답표가 있어 비교 기준으로 쓴다. #308 일상 로그는 라벨이 공격 의도까지만 있어 비교 실험에는 쓰지 않는다. 직접 만든 시나리오라는 점을 밝힌다.
- **정답표**: 요청마다 정상·보류·BOLA. 만든 방법과 검수 방법을 적는다.
- **비교 구성**: 같은 데이터에 다음을 적용한다.
  - A. Akto (기본 BOLA 템플릿)
  - B. AP-EYE 1차 선별과 규칙 판정까지
  - C. B + 로컬 LLM 판정
  - D. B + 상용 LLM 판정 (보조 실험)
- **지표**: 이상징후 선별과 BOLA 판정을 따로 잰다.
  - 1차 선별: 단계별 남은 건수, 걸러진 BOLA 수
  - 2차 판정: 정밀도, 재현율, 오탐률, 보류율
  - 보조(C, D 비교): 판정 근거의 정확성, 같은 입력 반복 시 일치율, 건당 지연시간, 비용

> 메모: 구성 비교 방식은 [14]의 "퍼저 단독 / LLM 단독 / 하이브리드" 비교와 같은 형식이다.
> 메모: 12/07 교수 피드백. 100%에 가까운 결과는 데이터를 늘려 다시 확인한 뒤에만 쓴다.

### 4.3 결과 및 분석

<표 3> 같은 데이터에서 Akto와 AP-EYE 비교: `TBD`
(형식: 구성별 TP, FP, FN, 보류, 정밀도, 재현율. 표 아래에 구성별 오탐·미탐 원인 분석. BACScan[6] 표 3과 5.3절 방식)

<표 4> 1차 선별 단계별 남은 건수: `TBD`

<표 5> 로컬 LLM과 상용 LLM 비교: `TBD`

> 예비 결과(논문에 쓰지 않음, 새 데이터로 대체):
> - 12/05~07 #312: ARTEX 656건에서 규칙 필터 → ML → Jev → 규칙 판정 순서로 49건이 2차 LLM에 남았고 걸러진 BOLA는 0건(12/07 수정 정답표로 재계산). 같은 실험의 LLM 판정(48건 모두 보류)은 응답 잘림 수정·정답표 수정 **전** 결과라 쓰지 않는다. (`docs/research/2026-12-05-ml-jev-llm-funnel/README.md`)
> - 10/27: Memos 36건에서 Akto 0/8, ARTEX 5/8 탐지. 지금의 AP-EYE 파이프라인(규칙 → ML → Jev → LLM)이 생기기 전 ARTEX 능동 검사와 비교한 실험이라 4.3의 비교로 쓰지 않는다. Akto가 8건을 모두 검사하지 않았다는 사실만 2.2절 근거로 쓴다. (`docs/akto/three-way-eval/2026-10-27-A-B-C-memos36-comparison.md`)

### 4.4 한계

- 평가 트래픽은 실제 사용자가 아니라 직접 만든 시나리오다.
- 테스트 앱 `TBD`개로, 다른 구조의 API에서 같은 결과가 나오는지는 확인하지 않았다.
- 연구 범위는 조회 요청이며, 데이터 변경 요청의 BOLA는 다루지 않는다. 버그 바운티 보고서 분석에서 가장 많은 유형(41.7%)이 수정·삭제 같은 상태 변경 작업의 BOLA였으므로[11], 이 부분은 향후 과제다.
- 운영자가 엔드포인트 정책(공개 API, 본인 범위)과 소유자 필드를 설정해야 한다. 소유자 필드는 추천하지만 정책은 사람이 정한다.
- 머신러닝 모델은 API마다 따로 학습하므로, 새 API에는 정상 트래픽을 모아 다시 학습해야 한다.
- 소유자 필드나 요청자 신원을 찾지 못한 요청은 보류로 남는다.
- LLM 판정은 같은 입력에서도 달라질 수 있다.

> 근거: [11] Action-Level Object BOLA 41.7%(`docs/research/논문 정리/BOLA in the Wild.md` 74·91행, 6.1절). API별 ML은 운영 코드가 다른 API 요청을 `api_mismatch`로 거절함(`docs/research/2026-12-05-ml-jev-llm-funnel/README.md:53`). 정책을 사람이 정한 점은 같은 문서 52행.

---

## 5. 결 론

`TBD` (결과 확정 후 작성)

> 쓸 내용: 무엇을 연구하고 개발했는지(Akto 한계 실측, 단계적 판정 체계, 보류 분리, 소유자 필드 추천), 결과 한 줄, 이후 과제(데이터 변경 요청, 실제 운영 로그, Akto 기여).

---

## 참고문헌

[1] OWASP, "API1:2023 Broken Object Level Authorization", OWASP API Security Top 10 2023. https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/
[2] Akto, "Akto: API security platform", GitHub. https://github.com/akto-api-security/akto
[3] V. Atlidakis, P. Godefroid and M. Polishchuk, "Checking Security Properties of Cloud Service REST APIs", ICST, 2020. https://doi.org/10.1109/ICST46399.2020.00046
[4] Sahin, Zhang and Arcuri, "Enhancing REST API Fuzzing with Access Policy Violation Checks and Injection Attacks", arXiv:2604.00702, 2026.
[5] `TBD (저자)`, "AuthProbe: Specification-Driven, Multi-Identity Detection of Broken Object-Level Authorization in Recruitment APIs", arXiv:2607.20574, 2026.
[6] F. Liu, Y. Zhang, E. Li, W. Meng, Y. Shi, Q. Wang, C. Wang, Z. Lin and M. Yang, "BACScan: Automatic Black-Box Detection of Broken-Access-Control Vulnerabilities in Web Applications", ACM CCS, 2025. https://doi.org/10.1145/3719027.3744825
[7] `TBD (저자)`, "BACFuzz", arXiv:2507.15984, 2025.
[8] `TBD (저자)`, "BolaZ", arXiv:2507.02309, 2025.
[9] Y. Song, G. Shi et al., "IDORacle: Template-Guided SQL-Sink Mediation for Object-Level Authorization in Java Applications", arXiv:2609.12426, 2026.
[10] `TBD (저자)`, "A Non-Intrusive Traffic Analysis Framework for Authorization Risk Detection and Coordinated Response in Web Applications", arXiv:2607.16754, 2026.
[11] B. Kaur, "Broken Object Level Authorization in the Wild: An Empirical Taxonomy from 100+ Bug Bounty Disclosures", arXiv:2605.25865, 2026.
[12] R. Mazon and J. Chen, "Harnessing LLMs for Automating BOLA Detection", Unit 42, Palo Alto Networks, 2024. https://unit42.paloaltonetworks.com/automated-bola-detection-and-ai/
[13] E. M. Pasca, D. Delinschi, R. Erdei and O. Matei, "LLM-Driven, Self-Improving Framework for Security Test Automation: Leveraging Karate DSL for Augmented API Resilience", IEEE Access, Vol. 13, 2025. https://doi.org/10.1109/ACCESS.2025.3554960
[14] S. Rudrapatna Suresh, "LLM-Augmented REST API Fuzzing for Authorization Vulnerability Discovery", Master Thesis, TU Delft, 2026. https://resolver.tudelft.nl/uuid:a98bf685-5abe-4062-97b4-44729d2b3af4
[15] Zuo, Zhao and Lin, "AuthScope: Towards Automatic Discovery of Vulnerable Authorizations in Online Services", ACM CCS, 2017. https://doi.org/10.1145/3133956.3134089

> 읽기 수준 메모: [3]~[11], [15]는 `docs/papers/`의 PDF와 `docs/research/선행연구 직접 비교 - 객체별 권한 판단.md`에서 인용문과 절 번호를 확인함(문서별 수준은 그 문서를 따름). [12] 블로그 전문. [13] 1차. [14] 초록만. 저자 `TBD`는 PDF 첫 쪽에서 채운다. 참고문헌 형식은 학회 양식에 맞춰 마지막에 정리한다.

