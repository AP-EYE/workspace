# 실제 저장 로그 기반 AP-EYE 표 6 실험 규약 (#342)

## 1. 목적

AP-EYE가 저장 로그에서 네 범주의 인가 근거를 로컬로 산출한 뒤, 같은 사례와 규칙으로 로컬 Qwen3.5 4B와 Azure GPT-4.1 mini의 읽기 BOLA 3단계 판정 품질과 처리 시간을 비교한다. 새 대상 요청이나 검사를 수행하지 않는 오프라인 평가다.

비교 결과는 다음 두 층으로 분리한다.

1. `AP-EYE 전체 판정`: 로컬 resolver와 로컬 단축 판정을 포함한다.
2. `강제 모델 비교`: 공정한 모델 비교를 위해 로컬 종결 사례도 두 모델에 입력한다.

## 2. 자료와 고정 코호트

- 자료 출처: `artex-1338-azure-cycle-v1` 저장 로그 1,338건 중 GET 정답 사례 656건
- 원본 SHA-256: `409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a`
- 정답표: commit `eb2fcb330b35154100dc20ff3adae786252c489e`
- 평가 코호트: BOLA 10건, 정상 10건, 보류 10건
- 사례 ID와 순서: 입력 표현 개선 전 v3 lock과 동일하게 유지

사례 ID, 원본 파일 해시, ownership revision, resolver version, 모델 입력 해시와 선정 순서를 실행 전에 잠근다. 정답은 모델 입력에 포함하지 않으며 causal 입력 생성과 두 모델의 182개 호출이 모두 끝난 뒤에만 대조한다.

기존 `운영 도달 24건`은 새 resolver 적용 전 파이프라인의 부분 집합이므로 최종 평가 코호트로 사용하지 않는다.

## 3. causal 재구성

1. 저장된 원본 ES export만 읽는다.
2. 각 사례를 production `group_session(..., through_anchor=True)`로 재구성한다.
3. anchor 이후의 로그인, 자기 조회와 소유권 응답은 사용하지 않는다.
4. 검토된 ownership 규칙을 revision으로 고정한다.
5. 다음 네 범주를 로컬에서 enum으로 산출한다.
   - `identity_state`: confirmed, anonymous, unknown
   - `object_relation`: self, other, public, unknown
   - `authorization_expected`: allowed, denied, unknown
   - `access_result`: returned, blocked, unknown
6. 네 범주를 기존 Stage 2의 `identity`, `object`, `authorization`, `access` 계약으로 매핑한다.
7. 네 범주가 판정 규칙을 충족하면 로컬에서 종결하고, 하나라도 필요한 근거가 불명확하면 2차 모델 대상으로 남긴다.
8. causal session, 네 범주, 공통 모델 입력과 ownership revision의 해시를 기록한다.

미래 로그로 근거를 보충하지 않는다. 같은 코호트를 유지하기 위해 근거가 불완전한 사례를 다른 사례로 교체하지 않는다.

## 4. 동일 입력과 반출 제한

두 모델에는 모델 이름을 제외한 다음 항목을 동일하게 제공한다.

1. system 지시문
2. 범주형 `log_facts`, 고정 ref의 `observations`, 고정 `conclusion_reasons`
3. 공통 최소 3범주 JSON schema
4. `temperature=0`, `max_output_tokens=512`

공통 입력의 canonical JSON SHA-256을 기록한다. 사례 대응, 입력 해시 또는 한쪽 모델 실행이 다르면 그 비교를 `미검증` 처리한다.

Azure에는 allowlist를 통과한 범주형 입력만 전송한다. 세션 전체, 자유서술 근거, 경로, query, header, body, cookie, token, IP, User-Agent, 원시·가명 사용자 값과 원본 timestamp는 전송하거나 실험 산출물에 복제하지 않는다. 실험 호출 시각만 별도로 기록한다.

## 5. 실행 순서

1. 모델별 비채점 warm-up을 1회 수행한다.
2. 품질은 사례별 지정 응답 1건만 채점하며 자동 재시도하지 않는다.
3. 처리 시간은 같은 사례를 모델별 2회 더 실행한다.
4. 반복 호출은 정확도 표본이나 독립 사례로 중복 계산하지 않는다.
5. 사례별 모델 순서는 seed 342로 AB/BA를 균형 배정하고 반복마다 반전한다.
6. 동시성은 1로 고정한다.
7. Qwen의 cold start는 `load_duration`으로 확인해 warm 비교와 분리한다.
8. Azure 호출 시작은 최소 7초 간격으로 하고 대기 시간을 모델 wall time과 분리한다.

운영 `analyze_stage2()`는 규칙 단축 경로와 모델별 프롬프트가 달라 강제 모델 비교 실행기로 사용하지 않는다. 평가 전용 runner가 잠긴 같은 입력을 두 provider에 직접 전달하고 공통 최소 contract로 후검증한다.

## 6. 산출물과 완결성

각 호출에는 다음을 기록한다.

- 사례 ID, provider, 목적, 반복 번호
- 공통 입력 해시, wire payload 해시, 응답 해시
- 모델·배포 버전과 Qwen digest
- 모델 호출 wall time
- 확인 가능한 토큰 수와 안전한 provider duration
- 판정과 형식·계약 검증 상태

원시 provider envelope, 인증정보, request ID, header와 프롬프트 원문은 저장하지 않는다. 품질 지정 응답의 비식별 구조화 출력만 보존한다.

최종 보고서는 다음을 모두 확인해야 `verified`로 표시한다.

- lock과 입력의 사례 ID 30개 및 순서 일치
- provider별 품질 30행, 시간 30행
- 전체 schedule 182개 호출 완주
- 사례별 두 provider의 공통 입력 해시 일치
- 입력, lock, calls와 scoring SHA-256 일치
- 중복 사례·품질·시간 행 없음
- 정답표는 호출 파일이 닫힌 뒤에만 사용

## 7. 평가 지표

### 7.1 네 범주 완전성

- 정답군별 complete, incomplete 사례 수
- 각 범주의 enum 분포
- 로컬 종결 수와 2차 모델 필요 수

### 7.2 판정 품질

- BOLA 정답의 탐지, 정상 오판, 보류, 기술 실패
- 정상 정답의 BOLA 오탐, 정상, 보류, 기술 실패
- 보류 정답의 유지, 정상·BOLA 과확정, 기술 실패
- 3범주 confusion matrix와 단순 일치율
- 확정 판정 coverage와 확정 판정 정확도
- 429, timeout, 출력 잘림, JSON·contract 오류, 호출 실패

`AP-EYE 전체 판정`과 `강제 모델 비교`를 별도 표로 제시한다. 고유 모델 입력 수도 함께 보고해 사례 수가 곧 독립 정보량이라는 오해를 막는다.

### 7.3 처리 시간

로컬 resolver는 30건의 P50, P95, 최대, 합계를 기록한다.

모델은 각 사례의 warm timing 2회 중앙값을 먼저 계산한 뒤 모델별 P50, IQR, P95, 최대, 호출 wall 합계와 calls/min을 구한다. 동일 사례에서 두 모델이 모두 완주한 경우에만 시간 차이와 비율을 계산하고, 사례 단위 고정 seed bootstrap 95% 구간을 제시한다.

실제 30사례는 모델 입력 8종으로 압축되므로 고유 입력 hash 단위 민감도 bootstrap도 함께 기록한다. 이 반복과 중복은 독립 표본으로 세지 않는다.

Azure는 모델 wall time과 7초 pacing을 포함한 처리량을 분리한다. 로컬에서 종결된 사례는 운영 경로에서 모델 호출 시간이 없으므로 강제 모델 시간과 resolver 시간을 단순 합산하지 않는다.

토큰 수는 tokenizer가 다른 모델 간 입력 동일성 증거가 아니라 비용과 내부 처리량 참고값으로만 사용한다.

## 8. 할당량과 실패 처리

입력, 사례, 출력 규격, seed와 지표는 유지한 채 Azure 시작 간격만 최소 7초로 고정한다. 실패 사례만 재호출하지 않고 전체 schedule을 새로 실행한다.

입력 표현 개선 전 v3 무간격 예비 실행에서 관찰된 Azure 429 43건과 timeout 1건은 할당량 관찰로만 보존한다. 최종 v4 성능과 합산하지 않는다. 7초는 이번 배포의 실험 조건이며 Azure 전체의 일반 권장값으로 기술하지 않는다.

## 9. 해석 한계

균형 코호트는 판정 비교용 challenge set이며 실제 운영 유병률을 나타내지 않는다. 전체 30건이 고유 모델 입력 8종으로 압축됐으므로 표본 30건을 독립적인 의미 입력 30개로 해석하지 않는다.

보류는 기술 실패가 아니다. 네 범주가 causal하게 복구되지 않은 사례의 보류와 429, timeout, 형식 오류를 분리한다. 정상으로 과확정하는 행동도 coverage 향상과 함께 오류 수를 제시한다.

이번 실험은 저장된 ARTEX 코호트와 검토된 ownership 규칙에 대한 결과다. 다른 앱과 실제 운영 분포에 대한 일반화는 신규 앱별 독립 정답표로 별도 검증해야 한다.

## 참고문헌

- Kassis, T., Agarwal, V., He, Y., Patel, D., & Brueckner, A. M. (2026). *Scientific Agent Skills: A Library of Procedural Knowledge for Research Agents*. arXiv:2609.00065. https://arxiv.org/abs/2609.00065
