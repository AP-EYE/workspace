# 로컬 LLM 기반 API 읽기 BOLA 탐지 플랫폼 개발

> **작성 메모 (투고 전 삭제)**
> - 상태: 초안 틀. 4.3 결과는 새 데이터로 Akto와 AP-EYE를 다시 돌린 뒤 채운다. 수치가 없는 곳은 `TBD`다.
> - 이 파일은 본문에 근거와 메모를 붙인 작업본이다. 논문처럼 글만 읽으려면 `2026-12-11-paper-draft-본문.md`를 본다. 본문을 고치면 두 파일을 같이 고친다.
> - 형식: 한국융합보안학회 논문지 양식을 참고한다(국문 요약, 영문 ABSTRACT, Key words, 번호 절, 번호 참고문헌). 투고 직전에 학회 양식 파일로 옮긴다.
> - 제목: 현재 가제는 위와 같다. 대안 "로컬 LLM 기반 읽기 BOLA 탐지를 적용한 API 보안 플랫폼 개발". 팀 논의 후 확정한다.
> - 작성 원칙: 주장마다 레포의 실측 문서나 코드를 근거로 단다(`> 근거:` 줄). 근거 없는 주장은 넣지 않는다. 논문 인용은 읽기 수준(1차, 2차, 초록만, 원문 미확인)을 참고문헌 옆 메모에 적는다.
> - **제목 확인 필요**: 로컬 LLM이 판정에 기여하는지 아직 최신 코드로 잰 결과가 없다. 12/05 예비 실험(#312)에서는 로컬 LLM(qwen3.5:4b)이 남은 48건을 모두 보류로 답했지만, 그 뒤 바뀐 것이 있어 이 결과로 판단하지 않는다.
>   - 12/06 LLM 응답 잘림 수정(`b657be5`, Ollama `num_ctx` 16384). 12/05의 48건에는 잘림 5건이 보류로 들어가 있었다.
>   - 12/06 정답표 수정(#302, BOLA 33→35, 보류 39→10). LLM 판정은 수정 전 정답표로 채점됐고 다시 돌리지 않았다.
>   - 12/07~08 Jev 입력 가명화·호출 순서 수정(`bba611d`, `a617d8a`).
>   - #335 Akto 재실험과 같은 데이터로 LLM을 다시 돌린 뒤, LLM의 기여가 보이지 않으면 제목과 1.2절의 "로컬 LLM 기반"을 바꾼다.
>   근거: `docs/research/2026-12-05-ml-jev-llm-funnel/README.md`
> - **저자**: 이름만 적었다. 순서, 소속, 교신저자 표기는 팀 논의 후 투고 양식에서 정한다.
> - 표기: 본문에 가운뎃점(·)을 쓰지 않는다. 참고문헌 번호는 본문에 처음 인용된 순서다.


곽민경, 심재훈, 임성빈, 양유상, 최한림, 조재현

## 요   약

Akto와 같은 재전송 기반 API 보안 도구는 객체 수준 인가 취약점(Broken Object Level Authorization, BOLA) 중 목록 조회 취약점을 놓치고, 정당한 조회를 취약점으로 잘못 판정한다. BOLA는 OWASP API Security Top 10 2023의 첫 번째 항목이지만, 이 도구들은 요청을 다시 보내 응답이 비슷한지만 보고 조회한 데이터의 소유자와 공개 범위는 확인하지 않는다. 본 연구는 오픈소스 도구 Akto로 이 한계를 실험으로 확인하고, 운영 트래픽에서 읽기 BOLA를 탐지하는 플랫폼 AP-EYE를 개발하였다. AP-EYE는 게이트웨이 로그에서 요청자와 조회 객체의 소유자를 연결하고, 규칙과 머신러닝으로 의심 요청을 줄인 뒤, 로컬 대규모 언어 모델(Large Language Model, LLM)이 정상, 보류, BOLA 중 하나로 판정한다. 근거가 부족한 요청은 확정하지 않고 보류로 분리한다. 같은 데이터에서 Akto와 비교한 결과 [TBD].

## Development of a Local LLM-Based Platform for Detecting Read BOLA in APIs

### ABSTRACT

[TBD]

Key words : API Security, Broken Object Level Authorization, Access Control, Local LLM, Traffic Analysis

---

## 1. 서  론

### 1.1 연구 배경

객체 수준 인가 취약점(Broken Object Level Authorization, BOLA)은 서버가 객체 단위로 접근 권한을 확인하지 않아, 권한이 없는 사용자가 다른 사용자의 객체에 접근할 수 있는 취약점이다. OWASP는 이 취약점을 API Security Top 10 2023의 첫 번째 항목으로 선정하였다[1]. 실제 사례에서도 IDOR(Insecure Direct Object Reference) 또는 부적절한 접근 제어로 분류되어 HackerOne에 공개된 보고서 107건 중 84건이 BOLA였다[2]. BOLA 요청은 정상 요청과 형태가 같고 대부분 성공 응답을 받기 때문에, 오류나 특정 패턴으로는 찾기 어렵다[3].

기존 도구와 연구가 주로 쓰는 재전송 방식은 오탐과 미탐을 함께 만든다. 이 방식은 테스트 계정을 바꿔 요청을 다시 보내고, 다른 사용자의 요청이 성공하면 위반으로 본다[4][5][6]. 그래서 원래 누구나 볼 수 있는 공개 데이터에도 경고를 낸다[6]. 본 연구가 Akto로 테스트 애플리케이션을 진단한 결과에서도, 본인 데이터나 공개된 데이터를 정당하게 조회한 요청에 경고가 발생하였다. 반대로 요청에 객체 식별자가 없는 목록 조회 API는 검사 대상에서 빠져, 목록 조회 취약점 14건을 모두 놓쳤다(2.2절).

> 근거: [1] OWASP API1:2023. [2] `docs/research/논문 정리/BOLA in the Wild.md`(107건 선별, 84건 BOLA). [3] Unit 42 블로그 "BOLA doesn't trigger any errors or exhibit specific behavior". 정의는 OWASP의 원인(객체 단위 권한 검사 누락)과 2.3절 판정 기준(권한 없는 사용자에게 남의 객체가 반환됨)을 함께 담았다.
> 메모: 국내 금융권 사고 기사는 원인이 BOLA로 확인되지 않아 근거로 쓰지 않는다. ARTEX 관련 공개 분석은 4.2절 데이터 설명에서만 쓴다.

> 근거: [6] EvoMaster "남의 리소스 접근=위반으로 단순화하면 오탐" (`docs/research/논문 정리/EvoMaster - Enhancing REST API fuzzing.md`). 정당 조회 오탐과 선정 조건 미탐은 2.2절 <표 1>.

### 1.2 연구 목표와 기여

본 연구는 테스트 요청을 따로 보내지 않고 운영 트래픽으로 읽기 BOLA를 탐지하는 API 보안 플랫폼 AP-EYE를 개발하였다. AP-EYE는 게이트웨이 로그에서 요청자와 조회 객체의 소유자를 연결하고, 운영자가 정한 엔드포인트 정책과 함께 규칙 필터, 머신러닝, 분류 모델로 의심 요청을 줄인다. 남은 요청은 로컬 대규모 언어 모델(Large Language Model, LLM)이 정상, 보류, BOLA 중 하나로 판정하며, 판단 근거가 부족한 요청은 확정하지 않고 보류로 분리한다. 로컬 LLM을 쓴 이유는 데이터를 외부로 보내기 어려운 소규모 조직에서도 운영할 수 있도록 하기 위해서이다. 연구 범위는 데이터를 변경하지 않는 조회(GET) 요청으로 한정한다.

본 연구의 기여는 다음과 같다. 첫째, Akto의 BOLA 템플릿을 정답이 정해진 요청에 실행하고 템플릿 원문과 대조하여, 미탐은 검사 대상 선정 조건에서, 오탐은 응답 유사도 판정에서 생긴다는 것을 확인하였다(2.2절). 둘째, 요청자와 소유자의 관계를 기준으로 요청을 단계적으로 줄이고, 근거가 부족한 요청을 보류로 분리하는 판정 체계를 설계하고 구현하였다(3장). 셋째, 응답에서 소유자 필드 후보를 추천하여, 애플리케이션마다 다른 소유자 필드 이름을 템플릿에 고정하지 않도록 하였다(3.2절). 넷째, 같은 데이터에서 Akto와 AP-EYE의 오탐, 미탐, 보류 비율을 비교하였다(4장). [TBD: 비교 실험 결과가 나온 뒤 유지 여부 결정]

> 근거: 목표 문장 `arch/architecture.md` "목표", 로컬 모델 이유 `docs/model-local-setup.md`.

---

## 2. 관련 연구 및 한계 분석

### 2.1 기존 BOLA 탐지 방식

기존 BOLA 탐지 연구는 검사 요청을 만드는 방식에 따라 명세와 퍼징 기반 능동 진단, LLM 기반 진단, 트래픽 및 런타임 기반 탐지로 나눌 수 있다.

#### 2.1.1 명세와 퍼징 기반 능동 진단

명세와 퍼징 기반 능동 진단은 테스트 요청을 직접 만들어 보내야 하고, 대부분 판단 근거가 부족한 요청을 따로 구분하지 않는다. RESTler는 다른 사용자의 토큰으로 보낸 요청이 성공하면 위반으로 보았다[5]. EvoMaster는 REST API 퍼징에 인가 위반 검사를 추가하면서, 이러한 단순한 규칙이 오탐을 만든다는 점을 지적하였다[6].

이후 연구들은 공개 데이터와 본인 데이터를 구분하여 이 오탐을 줄이려 하였다. AuthScope는 로그인하지 않은 상태에서 볼 수 있는 데이터를 공개 데이터로 보고 검사에서 제외하였다[7]. AuthProbe는 두 계정의 목록 API 결과로 객체의 소유자를 정하였다[8]. BACScan은 두 세션에서 주소와 내용이 같은 페이지를 공개 페이지로 판단하였고, 실제 애플리케이션 20개에서 기존 도구인 EvoCrawl, BurpSuite와 정밀도 및 재현율을 비교하였다[9]. BACScan은 기존 도구의 오탐과 미탐이 응답만 보고 판정하는 방식에서 생긴다고 분석하였지만, 크롤러가 탐색하지 못한 페이지는 놓치고 성능 문제로 GET 요청에는 토큰을 넣지 않았다[9]. BACFuzz는 역할 계층에 따른 권한 위반을 찾지만, 객체 상태에 따른 권한은 연구 범위에서 제외하였다[10].

> 근거: `docs/research/선행연구 직접 비교 - 객체별 권한 판단.md`, `docs/research/api Bola 탐지 툴 조사/BOLA 툴 비교표 (Claude).md`. 같은 문서 90행: 읽은 9편 중 보류율을 지표로 보고한 연구를 찾지 못함.
> [7] AuthScope, [10] BACFuzz: 같은 문서 비교표(110~114행)와 "공개 필터 계열의 뿌리"(`docs/research/논문 정리.md`). "대부분": 팀 비교표에서 EvoMaster는 일부 규칙에 "결론 불가"를 낸다(`BOLA 툴 비교표 (Claude).md` 2절).
> [9] BACScan 읽기 수준: 1차 + 2차 일부(2.3, 5.3, 6절, 표 1·3). 원문 `docs/research/data/bacscan.txt`.
> - 표 1: 정답 세트에 **Memos-0.9.0**(알려진 취약점 4 + 5, IDDE 27개)이 있다. 우리 Memos 평가 자료도 같은 0.9.0이며, BACScan이 쓴 앱이라 골랐다(`docs/dataset/읽기 탐지 테스트 자료 선정 결과.md`).
> - 표 3: EvoCrawl·BurpSuite·BACScan의 TP·FP·FN·정밀도·재현율을 읽기(RBAC)와 변경(MBAC)으로 나눠 비교. 4.3절 <표 3> 형식으로 그대로 가져온다.
> - 2.3절: 응답 기반 판정은 "읽기(RBAC)에는 대체로 잘 맞는다"고 본다. 우리는 읽기에서도 공개·공유·본인 데이터를 구분하지 못하면 오탐이 난다는 점(<표 1> Akto 실측)으로 차이를 설명해야 한다.
> - 6절: "excluding token insertion for GET requests is primarily a performance trade-off" → GET 요청 토큰 삽입 제외는 성능 때문. 크롤러 탐색 누락으로 미탐.

#### 2.1.2 LLM 기반 진단

LLM 기반 진단은 테스트 작성을 자동화했지만, 명세로 요청을 만드는 능동 진단이라는 점은 같다. BOLABuster는 OpenAPI 명세에서 취약할 수 있는 엔드포인트와 호출 순서를 찾고, LLM이 만든 테스트 스크립트를 실행한 뒤 그 판정을 사람이 검증한다[3]. Karate-BOLA-Guard는 로컬에서 실행한 LLM(Llama 3 8B, Mistral, Phi-3 Mini 등)과 검색 증강 생성(RAG)으로 BOLA 테스트 코드를 만들고 반복해서 개선한다[11]. 그러나 생성한 테스트를 실제 API에 실행하지 않고 코드 품질을 1점에서 5점 사이로 평가하였으며, 오탐 문제는 향후 과제로 남겼다[11]. 퍼저와 LLM을 결합한 연구는 LLM이 직접 퍼징할 때보다 퍼저의 실행 기록을 근거로 판단할 때 성공률이 높았다고 보고하였다[12]. 이 연구들은 운영 트래픽으로 판정하거나 보류를 분리하지 않으며, 특히 BOLABuster와 Karate-BOLA-Guard는 정답 데이터와 대조한 오탐과 미탐을 보고하지 않았다[3][11].

> 읽기 수준: [3] 블로그 전문 확인. [11] **1차**(제목, Abstract, I절, IV.G 한계, V·VI절. `docs/papers/Karate-BOLA-Guard_ACCESS2025.pdf`). [12] **초록만 확인**(본문 2028-06 엠바고).
> [11] 근거 문장:
> - III.F: "since we don't execute our test against production API, their focus is on generation" → 생성한 테스트를 운영 API에 실행하지 않고 생성에 초점을 둔다.
> - IV.G: "The potential for generating tests that incorrectly identify non-existent vulnerabilities needs further investigation" → 없는 취약점을 잡는 테스트(오탐)는 추가 연구가 필요하다.
> - 로컬 실행: III절 "Local execution ensures data privacy". 상용 모델과의 비교는 없음(1차 범위에서 찾지 못함).
> - 2차 읽기 후보: 로컬 모델 간 비교(속도·토큰·편차 CoV)는 우리 4.2절 보조 실험(로컬 vs 상용)의 지표 설계에 참고할 수 있다.
> 메모: [12]의 대상 앱(crAPI, VulnBank, DVAPI)과 [11]의 대상 앱(VAmPI, crAPI)이 우리 데이터셋과 겹친다. 4.2절에서 대비할 수 있다.
> 메모: LLM 기반 선행연구 조사는 #287(재훈)과 범위가 같다. 결과를 받아 보강한다.

#### 2.1.3 트래픽 및 런타임 기반 탐지

트래픽이나 실행 환경을 이용하는 연구는 테스트 요청이 필요 없지만, 사람이 정한 가중치나 소스 코드 접근을 요구한다. Lin 등은 접근 이력과 사람이 정한 가중치로 경보를 내는 비침습 트래픽 분석 프레임워크를 제안하였으나, 규칙과 가중치를 애플리케이션마다 다시 조정해야 한다고 밝혔다[13]. IDORacle은 소스 코드와 데이터베이스 계층을 계측하여 실행 중에 객체 수준 인가를 강제하고, 공개 데이터와 그룹 데이터는 정책으로 등록해 처리한다[14]. BolaZ는 소스 코드의 데이터 흐름을 분석하여, 사용자에게 ID를 반환한 API의 결과를 그 사용자가 접근할 수 있는 범위로 본다[15]. 소스 코드 접근이 필요한 방식은 블랙박스 환경에 바로 쓰기 어렵다.

본 연구의 조사 범위에서는 세 가지를 함께 만족하는 연구를 찾지 못하였다. 테스트 요청 없이 트래픽으로 판정하고, 근거가 부족한 요청을 보류로 분리하며, 정답 데이터와 대조해 오탐, 미탐, 보류 비율을 함께 보고한 연구이다.

> 근거: `docs/research/선행연구 직접 비교 - 객체별 권한 판단.md` 226~270행(인용문과 절 번호 있음). [15] BolaZ 236~252행("BolaZ uses SELECT statements of P-APIs as MSG intervals of resource IDs"), 113행 비교표.
> 마지막 문단: 같은 문서 16·90·327행("읽은 논문 9편의 평가에서 보류율이나 판정 불가 비율을 지표로 보고한 것은 찾지 못했다"). "없다"가 아니라 "조사 범위에서 찾지 못했다"로 쓴다.

### 2.2 Akto의 BOLA 테스트로 확인한 한계

Akto로 BOLA 테스트를 실행한 결과, 미탐은 검사 대상 선정 단계에서, 오탐은 응답 유사도 판정 단계에서 생겼다. Akto는 수집한 트래픽에서 API 목록을 만들고, 그 API에 보안 테스트 템플릿을 실행하는 오픈소스 API 보안 플랫폼이다[4]. BOLA 테스트는 저장된 요청의 인증 정보나 사용자 ID를 바꿔 대상 서버에 다시 보낸 뒤, 응답 코드와 길이, 원래 응답과의 유사도로 취약 여부를 판정한다. 본 연구는 테스트 애플리케이션인 Memos와 wger에서 수집한 요청을 Akto 1.78.5에 불러와 BOLA 테스트를 실행하였다. Memos는 BACScan의 정답 세트에 포함된 것과 같은 0.9.0 버전이다[9].

실험은 두 가지이다. 첫째, Akto에 기본으로 포함된 BOLA 템플릿 3종을 정답이 정해진 요청 96건(wger 60건, Memos 36건)에 실행하였다. 3종은 인증 토큰을 다른 사용자의 것으로 바꾸는 REPLACE_AUTH_TOKEN, 요청에 사용자 ID 파라미터를 추가하는 ADD_USER_ID, 요청 안의 사용자 ID 값을 바꾸는 FUZZ_USER_ID이다. 둘째, 정답 요청 66건에서 템플릿이 검사를 건너뛰거나 오탐을 낸 원인을 템플릿 원문과 대조하였다. 확인한 한계는 <표 1>과 같다.

<표 1> Akto BOLA 테스트에서 확인한 한계

| 한계 | 결과 | 원인 |
|---|---|---|
| 검사 대상 선정 단계의 미탐 | 목록 조회 BOLA 14건 중 0건 탐지 | 요청에 객체 식별자가 없으면 검사하지 않음 |
| 요청 단위로 판정하지 않아 생긴 오탐 | 정상 단건 조회 6건을 BOLA로 판정 | 소유자와 공개 범위 대신 응답 유사도로 판정 |
| 사용자 식별 필드 이름의 고정 | creatorId, 경로 ID 필드를 검사에서 제외 | 미리 정한 필드 이름만 검사 |

첫째, 검사 대상 선정 단계에서 미탐이 생겼다. 정답 BOLA 22건 중 단건 조회 8건은 모두 탐지했지만, 목록 조회 14건(Memos 8건, wger 6건)은 모든 템플릿에서 실행 전에 제외되었다. 템플릿은 요청에 객체 식별자가 있어야 검사 대상으로 고르는데, 목록 조회는 요청에 식별자가 없고 응답에 다른 사용자의 데이터가 섞여 나오기 때문이다. 그 결과 전체 96건 중 44건(45.8%)이 검사되지 않았다.

둘째, 요청 단위로 판정하지 않아 오탐이 생겼다. Akto는 본인 메모나 로그인 사용자에게 공개된 메모를 조회한 Memos 단건 조회 6건을 BOLA로 판정하였으나, 이 요청들의 정답은 정상이다. Akto는 토큰을 바꿔 다시 보낸 응답이 원래 응답과 90% 이상 같으면 BOLA로 판정할 뿐, 요청자와 응답 데이터의 소유자, 공개 범위는 확인하지 않는다.

셋째, 사용자 식별 필드의 이름이 템플릿에 고정되어 있다. FUZZ_USER_ID 템플릿은 user_id, uid, account_id, customer_id 등 미리 정한 이름에 맞는 필드만 검사한다. Memos의 소유자 필드인 creatorId와 wger의 경로 ID는 이 목록에 없어 검사에서 제외되었다.

Akto는 검사한 요청을 경고와 무경고 두 가지로만 판정하므로, 근거가 부족한 요청도 둘 중 하나로 확정된다. 두 번째 한계가 그 예로, 공개 범위를 확인하지 않은 조회가 BOLA로 판정되었다.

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

읽기 BOLA는 같은 요청이라도 응답 데이터의 소유자와 공개 범위에 따라 판정이 달라진다. 예를 들어 Memos에서 사용자 A가 사용자 B의 메모 목록을 조회했을 때, 응답에 B의 공개 메모만 있으면 정상이고 B의 비공개 메모가 있으면 BOLA이다. 요청자 본인의 데이터나 공유받은 데이터를 조회한 경우도 정상이다. 그러나 트래픽만으로는 응답 데이터의 소유자와 공개 범위를 항상 알 수는 없다. 근거가 부족한데도 정상이나 BOLA로 확정하면 미탐이나 오탐이 생긴다. 그래서 본 연구는 이런 요청을 보류로 분리하여 사람이 확인하도록 하였다.

> 근거: `docs/research/BOLA 확정·보류 판정 4줄 정리.md`, `docs/research/2026-10-02 목록 조회 판정 브리핑 최종안.md`. 사례 표(공개, 본인, 공유, 타인 비공개)를 따로 넣을지 검토.

---

## 3. 트래픽 기반 읽기 BOLA 단계적 판정 체계

### 3.1 설계 방향

AP-EYE는 <표 1>의 한계를 피하도록 다섯 가지 원칙에 따라 설계하였다. 첫째, 운영 트래픽을 관찰하여 알리며 자동으로 차단하지 않는다. 둘째, 검사 대상을 미리 고르지 않고 게이트웨이를 지난 모든 조회 요청을 입력으로 삼는다. 이는 <표 1>의 검사 대상 선정 단계 미탐에 대응한다. 셋째, 비용이 낮은 규칙부터 적용하고 남은 요청만 비용이 큰 모델로 보낸다. 넷째, 판단 근거가 부족하면 확정하지 않고 보류한다. 다섯째, 데이터를 외부로 보내지 않도록 로컬 LLM을 기본으로 사용한다.

![(그림 1) AP-EYE 구성도](../results/architecture.png)

(그림 1) AP-EYE 구성도

(그림 1)은 AP-EYE의 전체 구성이다. 본 논문이 다루는 부분은 위쪽의 탐지 경로이다. 게이트웨이에서 수집한 트래픽을 피처로 바꾸고, 1차 선별과 2차 LLM 분석을 거쳐 판정 결과를 대시보드로 보낸다. 1차 선별의 머신러닝 모델은 별도로 학습하며, 2차 분석에는 세션, 요청자 신원, 소유자, 권한 정책 같은 맥락 정보를 함께 전달한다. 수집 과정에서 확인한 API는 API 인벤토리에 모아 대시보드에 목록으로 보여 준다. 아래쪽은 운영자가 대시보드에서 요청한 능동 검사를 승인한 뒤 ARTEX로 실행하는 경로이다. 이 검사는 실행 통제를 거쳐 격리된 테스트 환경에서만 수행되고, 결과는 다시 대시보드로 돌아간다. 능동 검사 경로는 플랫폼의 구성 요소이지만 본 논문의 평가 범위에서는 제외한다.

> 근거: `arch/architecture.md` "설계 원칙". (그림 1)은 `docs/results/architecture.png`(커밋 `51083e7`). 맥락 정보 항목은 `docs/results/05-context-information/README.md`, 능동 검사가 격리 연구에 한정된다는 점은 `arch/architecture.md` 116·157행.
> 메모: 구성도의 1차 선별은 "규칙 → ML / SemIf"로 적혀 있고 Jev가 없다. 3.3절 본문은 Jev로 적혀 있으므로, 3.3절 메모의 Jev 결정과 함께 그림이나 본문 중 하나를 맞춘다.

### 3.2 트래픽 수집과 피처 추출

AP-EYE는 게이트웨이 로그에서 요청자와 조회 객체의 소유자를 연결하는 데서 시작한다. 게이트웨이(nginx)에 로깅 모듈을 붙여 요청과 응답을 기록하며, 인증 토큰은 원문 대신 HMAC 값으로 바꾸어 저장한다. 수집한 로그는 요청 단위의 피처로 변환한다. 핵심 피처는 요청자와 조회 객체의 소유자가 다른지 여부와 같은 사용자의 최근 요청 이력이다.

소유자를 알려면 응답에서 소유자를 나타내는 필드를 찾아야 한다. AP-EYE는 이 필드의 후보를 로그에서 찾아 점수와 함께 추천하고, 운영자가 확인하여 확정한다. Akto처럼 필드 이름을 템플릿에 고정하면 애플리케이션마다 이름이 다른 소유자 필드를 놓치기 때문이다.

> 근거: `src/ap_eye/gateway/log.js`, `docs/research/2026-11-23-request-features/README.md`(#232), `docs/research/2026-11-25-owner-field-suggestion/README.md`(#235, #309).
> 메모: 추천 성능은 일상 로그 평가(#308) 결과가 나오면 넣는다.

### 3.3 1차 선별

1차 선별은 비용이 낮은 순서로 규칙 필터, 머신러닝, 분류 모델을 거쳐 2차 판정으로 보낼 요청을 줄인다. 규칙 필터는 실패 응답, 공개 API 조회, 본인 범위 조회를 제외한다. 어떤 엔드포인트가 공개 API이고 본인 범위 조회인지는 운영자가 엔드포인트 정책으로 정한다. 다음으로 정상 조회 위주로 비지도 학습한 Isolation Forest 모델이 요청마다 이상 점수를 매겨, 정상으로 보이는 요청을 추가로 거른다. 마지막으로 분류 모델(Jev)에 엔드포인트 정책을 함께 입력하여 정상, 의심, 정보 부족 중 하나를 고르게 하고, 정상 후보를 거른다. 단, 요청자와 소유자가 다른 요청은 이 단계를 거치지 않고 바로 2차 판정으로 보낸다.

> 근거: ML `docs/214-request-ml-benchmark.md`(pyod IForest, 요청 단위, 비지도), `docs/research/2026-11-27-vulnshop-ml-evaluation/README.md`. Jev `docs/research/2026-12-04-jev-policy-screening/README.md`(#304), `docs/research/2026-12-04-jev-artex/README.md`(#293).
> **메모(중요): Jev는 TypeSafe의 분류 서비스이고 폐쇄 API다**(`docs/guides/semif-first-stage-manual.md:13`, `docs/plan/교수 요구사항 총정리.md:48`). 1.2절과 3.1절의 "데이터를 외부로 보내지 않는다"는 원칙과 맞지 않는다. 논문에서는 (1) Jev 자리에 로컬 대체재(SemIf + Qwen3-4B)를 쓴 결과를 넣거나, (2) Jev를 외부 API로 쓰는 선택 구성이라고 밝히고 가명화 입력을 보낸다고 적어야 한다. 팀 논의 필요.
> 메모: ML 단독 성능의 한계도 있다. 같은 IForest 모델의 정상 오탐률이 데이터를 3배로 늘리자 3.33%에서 17.35%로 올랐다(`docs/214-request-ml-benchmark.md:124`).
> 메모: 교수님 요청(12/07) "규칙과 ML의 배치를 바꾼 근거를 데이터로". 예비 결과: ML을 맨 앞에 두면 656건 중 462건이 남고, 규칙 필터를 먼저 두면 127건이 남는다(#312). 새 데이터로 다시 확인한다.

### 3.4 2차 판정

2차 판정은 규칙으로 확정할 수 있는 요청을 먼저 판정하고, 나머지만 로컬 LLM에 맡긴다. 1차 선별을 통과한 요청은 같은 세션의 이전 요청, 요청자 확인 여부, 소유자 정책 등의 판정 근거와 함께 넘어온다. 요청자가 확인되었고, 소유자만 볼 수 있다는 정책에 따라 거부되어야 할 요청에 실제 내용이 반환된 경우처럼 근거가 충분한 조합은 규칙으로 바로 판정한다. 나머지 요청은 로컬 LLM이 정상, 보류, BOLA 중 하나와 그 이유를 출력한다. 이때 LLM에는 원본 로그 대신 규칙으로 추출한 판정 근거를 전달한다.

> 근거: `docs/research/2026-12-01-app-independent-context/README.md`(#280), `src/ap_eye/verdict/read_bola.py`, `docs/research/2026-12-05-ml-jev-llm-funnel/README.md`(#312).
> 메모: "판정 근거를 전달하면 BOLA를 덜 놓친다"는 12/07 회의 보고는 정답표 기준 수치가 필요하다.

### 3.5 Akto 한계와 AP-EYE 대응

<표 2>는 2.2절에서 확인한 Akto의 한계와 AP-EYE의 대응 방법을 정리한 것이다.

<표 2> Akto 한계별 AP-EYE 대응

| Akto의 한계 | AP-EYE의 대응 | 관련 절 |
|---|---|---|
| 검사 대상 선정 단계의 미탐 | 대상을 미리 고르지 않고 게이트웨이를 지난 모든 조회 요청을 입력으로 삼음. 목록 조회도 응답 속 객체의 소유자를 요청자와 비교함 | 3.2, 3.3 |
| 요청 단위로 판정하지 않아 생긴 오탐 | 요청마다 요청자와 응답 객체의 소유자를 비교하고, 엔드포인트 정책으로 정당한 조회를 제외함. 남은 요청은 소유자 정책과 응답 내용을 함께 보는 규칙과 LLM으로 판정함 | 3.2~3.4 |
| 경고와 무경고 두 가지로만 판정 | 근거가 부족한 요청은 보류로 분리하여 사람이 확인함 | 3.4 |
| 사용자 식별 필드 이름의 고정 | 로그에서 소유자 필드를 추천하고 운영자가 확정함 | 3.2 |

> 메모: 승인 검사(ARTEX)와 대시보드는 3.1절 (그림 1) 설명에서 한 문단으로 다루고, 능동 검사 경로는 평가 범위에서 제외했다.
> 메모: 3장에 요청 1건이 단계를 거치는 예시(예: Memos 목록 조회가 소유자 비교로 2차까지 가는 과정)를 넣으면 <표 2>가 읽기 쉬워진다. 새 문단이라 팀 확인 후 추가.

---

## 4. 구현 및 평가

### 4.1 구현 환경

AP-EYE의 구현 환경은 <표 3>과 같다.

<표 3> 구현 환경

| 구성 | 구현 |
|---|---|
| 수집 | nginx 1.31.5 게이트웨이, 로깅 모듈(log.js), Filebeat 9.5.6 |
| 저장 및 검색 | Elasticsearch 9.5.6, PostgreSQL |
| 피처 추출 및 선별 | Python 3.11, Isolation Forest(pyod) |
| 1차 분류 모델 | [TBD] |
| 2차 판정 | Ollama 기반 로컬 LLM [TBD] |
| 대시보드 | Python 웹 서버, HTML, JavaScript |
| 배포 | Docker Compose |

> 근거: `src/docker-compose.yml`(nginx, Filebeat, PostgreSQL, Python 이미지), `src/docker-compose.demo.yml`(Elasticsearch), `src/ap_eye/dashboard/server.py`와 `web/`, `docs/model-local-setup.md`(Ollama). 버전과 모델은 최종 실험 시점 커밋 기준으로 다시 확인한다.

### 4.2 실험 설계

평가는 연구팀이 만든 시나리오 트래픽에 요청 단위 정답을 붙여 진행한다. 트래픽은 crAPI, DVAPI, vuln-bank, VulnShop 네 개의 취약 애플리케이션에서 수집하였다[TBD: 버전]. 정답은 요청마다 정상, 보류, BOLA 중 하나이며, BOLA 정답은 원본 응답에서 보호 대상 내용이 실제로 반환되었는지 확인하여 정하였다. [TBD: 정답 검수 방법]

같은 데이터에 네 가지 구성을 적용하여 비교한다. A는 기본 BOLA 템플릿을 사용한 Akto, B는 AP-EYE의 1차 선별과 규칙 판정까지 적용한 구성, C는 B에 로컬 LLM 판정을 더한 구성, D는 B에 상용 LLM 판정을 더한 구성이다. D는 로컬 LLM과 비교하기 위한 보조 실험이다.

평가 지표는 1차 선별과 2차 판정을 나누어 측정한다. 1차 선별에서는 단계별로 남은 요청 수와 잘못 걸러진 BOLA 수를 측정한다. 2차 판정에서는 정밀도, 재현율, 오탐률, 보류율을 측정한다. C와 D의 비교에서는 판정 근거의 정확성, 같은 입력을 반복했을 때의 일치율, 요청당 처리 시간, 비용을 함께 비교한다.

> 메모: 구성 비교 방식은 [12]의 "퍼저 단독 / LLM 단독 / 하이브리드" 비교와 같은 형식이다.
> 메모: 12/07 교수 피드백. 100%에 가까운 결과는 데이터를 늘려 다시 확인한 뒤에만 쓴다.

### 4.3 결과 및 분석

[TBD]

<표 4> 같은 데이터에서 Akto와 AP-EYE 비교 [TBD]

<표 5> 1차 선별 단계별 남은 요청 수 [TBD]

<표 6> 로컬 LLM과 상용 LLM 비교 [TBD]

> 예비 결과(논문에 쓰지 않음, 새 데이터로 대체):
> - 12/05~07 #312: ARTEX 656건에서 규칙 필터 → ML → Jev → 규칙 판정 순서로 49건이 2차 LLM에 남았고 걸러진 BOLA는 0건(12/07 수정 정답표로 재계산). 같은 실험의 LLM 판정(48건 모두 보류)은 응답 잘림 수정·정답표 수정 **전** 결과라 쓰지 않는다. (`docs/research/2026-12-05-ml-jev-llm-funnel/README.md`)
> - 10/27: Memos 36건에서 Akto 0/8, ARTEX 5/8 탐지. 지금의 AP-EYE 파이프라인(규칙 → ML → Jev → LLM)이 생기기 전 ARTEX 능동 검사와 비교한 실험이라 4.3의 비교로 쓰지 않는다. Akto가 8건을 모두 검사하지 않았다는 사실만 2.2절 근거로 쓴다. (`docs/akto/three-way-eval/2026-10-27-A-B-C-memos36-comparison.md`)

### 4.4 한계

본 연구에는 데이터, 연구 범위, 운영 측면의 한계가 있다. 먼저 데이터 측면에서, 평가 트래픽은 실제 사용자가 아닌 직접 만든 시나리오로 생성하였고, 테스트 애플리케이션이 [TBD]개로 적어 다른 구조의 API에서도 같은 결과가 나오는지는 확인하지 못하였다. 연구 범위 측면에서, 조회 요청만 다루어 데이터 변경 요청의 BOLA는 다루지 않았다. 버그 바운티 보고서 분석에서 가장 많은 유형(41.7%)이 수정이나 삭제 같은 상태 변경 작업에서 발생한 BOLA였으므로[2], 이는 향후 과제로 남긴다. 운영 측면에서, 소유자 필드는 추천을 제공하지만 엔드포인트 정책은 운영자가 직접 정해야 한다. 머신러닝 모델은 API마다 따로 학습하므로 새로운 API에는 정상 트래픽을 모아 다시 학습해야 한다. 또한 소유자 필드나 요청자 신원을 찾지 못한 요청은 보류로 남으며, LLM의 판정은 같은 입력에서도 달라질 수 있다.

> 근거: [2] Action-Level Object BOLA 41.7%(`docs/research/논문 정리/BOLA in the Wild.md` 74·91행, 6.1절). API별 ML은 운영 코드가 다른 API 요청을 `api_mismatch`로 거절함(`docs/research/2026-12-05-ml-jev-llm-funnel/README.md:53`). 정책을 사람이 정한 점은 같은 문서 52행.

---

## 5. 결  론

[TBD]

> 쓸 내용: 무엇을 연구하고 개발했는지(Akto 한계 실측, 단계적 판정 체계, 보류 분리, 소유자 필드 추천), 결과 한 줄, 이후 과제(데이터 변경 요청, 실제 운영 로그, Akto 기여).

---

## 참고문헌

[1] OWASP, "API1:2023 Broken Object Level Authorization", OWASP API Security Top 10 2023, 2023. https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/

[2] B. Kaur, "Broken Object Level Authorization in the Wild: An Empirical Taxonomy from 100+ Bug Bounty Disclosures", arXiv preprint arXiv:2605.25865, 2026.

[3] R. Mazon and J. Chen, "Harnessing LLMs for Automating BOLA Detection", Unit 42, Palo Alto Networks, 2024. https://unit42.paloaltonetworks.com/automated-bola-detection-and-ai/

[4] Akto, "Akto: API Security Platform", GitHub repository. https://github.com/akto-api-security/akto

[5] V. Atlidakis, P. Godefroid and M. Polishchuk, "Checking Security Properties of Cloud Service REST APIs", Proceedings of the IEEE International Conference on Software Testing, Verification and Validation (ICST), 2020.

[6] O. Sahin, M. Zhang and A. Arcuri, "Enhancing REST API Fuzzing with Access Policy Violation Checks and Injection Attacks", arXiv preprint arXiv:2604.00702, 2026.

[7] C. Zuo, Q. Zhao and Z. Lin, "AuthScope: Towards Automatic Discovery of Vulnerable Authorizations in Online Services", Proceedings of the 2017 ACM SIGSAC Conference on Computer and Communications Security (CCS), 2017.

[8] J. Barach, "AuthProbe: Specification-Driven, Multi-Identity Detection of Broken Object-Level Authorization in Recruitment APIs", arXiv preprint arXiv:2607.20574, 2026.

[9] F. Liu, Y. Zhang, E. Li, W. Meng, Y. Shi, Q. Wang, C. Wang, Z. Lin and M. Yang, "BACScan: Automatic Black-Box Detection of Broken-Access-Control Vulnerabilities in Web Applications", Proceedings of the 2025 ACM SIGSAC Conference on Computer and Communications Security (CCS), 2025.

[10] I. P. A. Dharmaadi, M. Alhanahnah, V.-T. Pham, F. Mohsen and F. Turkmen, "BACFuzz: Exposing the Silence on Broken Access Control Vulnerabilities in Web Applications", arXiv preprint arXiv:2507.15984, 2025.

[11] E. M. Pasca, D. Delinschi, R. Erdei and O. Matei, "LLM-Driven, Self-Improving Framework for Security Test Automation: Leveraging Karate DSL for Augmented API Resilience", IEEE Access, Vol. 13, 2025.

[12] S. Rudrapatna Suresh, "LLM-Augmented REST API Fuzzing for Authorization Vulnerability Discovery", Master's Thesis, Delft University of Technology, 2026.

[13] S. Lin, Y. Luo, Z. Zhu, Y. Wang and B. Qiu, "A Non-Intrusive Traffic Analysis Framework for Authorization Risk Detection and Coordinated Response in Web Applications", arXiv preprint arXiv:2607.16754, 2026.

[14] Y. Song, G. Shi, Y. Cai, C. Wang, J. Wei, P. Chen, L. Shi and J. Wu, "IDORacle: Template-Guided SQL-Sink Mediation for Object-Level Authorization in Java Applications", arXiv preprint arXiv:2609.12426, 2026.

[15] A. Wu, Z. Feng, R. Feng, Z. Xing and Y. Liu, "Rethinking Broken Object Level Authorization Attacks Under Zero Trust Principle", arXiv preprint arXiv:2507.02309, 2025.

> 읽기 수준 메모: [2], [5]~[10], [13]~[15]는 `docs/papers/`의 PDF와 `docs/research/선행연구 직접 비교 - 객체별 권한 판단.md`에서 인용문과 절 번호를 확인함(문서별 수준은 그 문서를 따름). [3] 블로그 전문. [11] 1차. [12] 초록만. 저자는 각 PDF 첫 쪽에서 확인해 채웠다. 쪽수(pp.)는 확인하지 못해 넣지 않았다.
