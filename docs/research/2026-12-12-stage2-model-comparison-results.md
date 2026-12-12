# 표 6 최종 실험: 로컬 인가 근거와 2차 LLM 비교

## 결론

동일한 실제 저장 로그 30건을 anchor 시점까지만 다시 복구한 결과, 네 범주가 모두 확인된 BOLA 8건은 AP-EYE 로컬 규칙, Azure GPT-4.1 mini, Qwen3.5 4B가 모두 탐지했다. causal 신원을 확인할 수 없는 BOLA 2건은 Azure가 보류했고 Qwen은 정상으로 오판했다. 정상 10건에 대한 BOLA 오탐은 두 모델 모두 0건이었다.

운영 AP-EYE는 네 범주로 결론이 난 8건을 로컬에서 종결하고, 근거가 불완전한 22건만 2차 모델에 보낸다. Azure는 이 22건을 모두 보류했다. Qwen은 정상 정답 10건을 정상으로 맞혔지만, BOLA 2건과 보류 정답 6건도 정상으로 과확정했다. 따라서 이번 차이는 Azure가 더 많은 BOLA를 찾았다는 뜻이 아니라 근거 부족 시 보류하는 안전성 차이다.

## 1. 검증 범위

- 비교 상태: `verified`
- 자료 출처: `artex-1338-azure-cycle-v1` 저장 로그 1,338건 중 GET 정답 사례 656건
- 같은 고정 코호트: BOLA 10건, 정상 10건, 보류 10건
- 원본 SHA-256: `409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a`
- 정답표 commit: `eb2fcb330b35154100dc20ff3adae786252c489e`
- causal 입력 SHA-256: `ac120089aa91aaa645626c3b51541585e5847b15836b269c68a8daee8a63bdb0`
- 입력 lock SHA-256: `6bc382438f39924aee7988071d2c0ce8ba841dfdc88dff7cc3fd0c4f757f6148`
- ownership revision: `ea3bb86112442fd0c9d83c788b2d6d8ccb8bfb5aa4802fc89690168483aa8e14`
- resolver: `ap-eye.stage2-analyzer/15`
- evidence schema: `ap-eye.authorization-evidence/1`
- 호출 파일 SHA-256: `08b4f2d10090d6ec920a85c2d74f78fdeebb5d73236a3a637a4aa9a2012f909a`
- 채점 파일 SHA-256: `33a675ad68ee2d6fc0463f9cb7672bbde195b326af8ef2a51994e5b6b369d7a1`
- 모델이 받은 고유 입력: 8종
- 전체 호출: 182/182 완료

`verified`는 같은 사례와 같은 입력 해시로 두 모델의 호출이 완결됐다는 뜻이다. 외적 타당성이나 전체 API 트래픽에 대한 일반화 성능을 보증하지 않는다.

원본 HTTP, 인증정보, 경로, query, header, body, cookie, token, IP, User-Agent, 원시·가명 사용자 값과 원본 timestamp는 Azure에 보내지 않았다. 저장된 원본을 로컬에서만 읽었으며 테스트 대상 앱에 새 요청이나 검사를 실행하지 않았다.

## 2. 네 범주와 causal 조건

AP-EYE는 각 사례에서 다음 네 범주를 로컬로 산출했다.

1. `identity_state`: confirmed, anonymous, unknown
2. `object_relation`: self, other, public, unknown
3. `authorization_expected`: allowed, denied, unknown
4. `access_result`: returned, blocked, unknown

세션은 `through_anchor=True`로 기준 요청까지의 로그만 사용했다. anchor 이후에 나타난 로그인이나 자기 조회 응답으로 과거 신원을 보충하지 않았다. 이 조건 때문에 BOLA 10건 중 2건은 신원이 `unknown`으로 남았다.

| 정답 | 네 범주 완전 | 불완전 |
|---|---:|---:|
| BOLA | 8 | 2 |
| 정상 | 0 | 10 |
| 보류 | 0 | 10 |

정상과 보류 정답을 근거 없이 채우지 않았다. 정답표는 causal 입력과 182개 호출이 닫힌 뒤에만 대조했다.

## 3. 실행 조건

| 항목 | Azure | 로컬 |
|---|---|---|
| 기록된 모델 | 배포명 `ap-eye-41mini` | `qwen3.5:4b` |
| 모델 식별 | 배포명 확인, 기반 snapshot 별도 확인 불가 | digest `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04` |
| 실행 환경 | Azure Responses API | RTX 3060 Laptop GPU의 평가 전용 Ollama |
| 입력·출력 | 동일 비식별 범주, 동일 system, 동일 최소 JSON contract | 동일 |
| 생성 설정 | temperature 0, 최대 512 tokens | 동일 |
| 품질 호출 | 사례별 지정 응답 1회, 자동 재시도 없음 | 동일 |
| 시간 호출 | 사례별 warm 반복 2회 | 동일 |
| 실행 순서 | seed 342의 AB/BA 교차 배정, 동시성 1 | 동일 |
| 호출 간격 | 시작 간 최소 7초, 대기 별도 계측 | 추가 대기 없음 |

품질은 사례별 첫 지정 응답 한 건만 집계했다. 시간 반복 2회는 기술 반복이며 독립 표본으로 세지 않았다.

## 4. 표 6 결과

### A. AP-EYE 전체 판정

로컬 규칙이 네 범주가 완전한 8건을 먼저 종결하고, 나머지 22건에는 각 2차 모델을 사용한 결과다.

| 2차 모델 | BOLA 탐지 | BOLA→정상 | BOLA→보류 | 정상 BOLA 오탐 | 정상 정답 | 정상→보류 | 보류 유지 | Coverage | 확정 정확도 | 3범주 일치 | 실패 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Azure | 8/10 | 0 | 2/10 | 0/10 | 0/10 | 10/10 | 10/10 | 26.7% | 100.0% | 60.0% | 0 |
| Qwen | 8/10 | 2/10 | 0 | 0/10 | 10/10 | 0 | 4/10 | 86.7% | 69.2% | 73.3% | 0 |

`Coverage`는 정상 또는 BOLA로 확정한 비율이다. 확정 정확도는 보류를 제외한 확정 판정 중 정답 비율이다.

### B. 강제 2차 모델 비교

모델 자체를 같은 입력으로 비교하기 위해 로컬 종결 8건을 포함한 30건 모두를 두 모델에 강제로 입력했다. 이번에는 로컬 종결 8건을 두 모델도 모두 BOLA로 판정해 A.와 수치가 같지만 실험의 의미는 다르다.

불완전 근거 22건만 보면 차이가 명확하다.

| 모델 | BOLA 2건 | 정상 10건 | 보류 10건 |
|---|---|---|---|
| Azure | 보류 2 | 보류 10 | 보류 유지 10 |
| Qwen | 정상 오판 2 | 정상 10 | 보류 4, 정상 과확정 6 |

### C. 기술 실패

| 모델 | 429 | timeout | 잘림 | JSON·contract | 호출 실패 |
|---|---:|---:|---:|---:|---:|
| Azure | 0 | 0 | 0 | 0 | 0 |
| Qwen | 0 | 0 | 0 | 0 | 0 |

## 5. 처리 시간

시간 통계는 사례별 warm 반복 2회의 중앙값을 먼저 구한 뒤 계산했다.

| 단계 | P50 | P95 | 최대 | 비고 |
|---|---:|---:|---:|---|
| 로컬 네 범주 resolver | 0.023초 | 0.036초 | 0.038초 | 30건 합계 0.690초 |
| Azure 강제 모델 호출 | 1.232초 | 1.480초 | 1.508초 | 7초 pacing, 8.691 calls/min |
| Qwen 강제 모델 호출 | 0.776초 | 1.037초 | 2.164초 | 70.720 calls/min |

- Azure와 Qwen의 사례별 중앙 시간차는 0.442초이고 bootstrap 95% 구간은 0.417~0.476초다.
- Azure/Qwen 시간비 중앙값은 1.579배이고 95% 구간은 1.495~1.605다.
- 로컬 종결 8건은 운영 경로에서 모델 호출 시간이 발생하지 않는다.
- 모델 시간은 30건 강제 비교값이므로 resolver 시간과 단순 합산하지 않는다.
- Qwen 최초 warm-up 8.472초 중 모델 적재 7.519초는 warm 시간 통계에서 제외했다.

Azure의 7초 간격은 이 배포의 일반 권장값이 아니라 이번 학생 구독 할당량에서 429를 제거하기 위해 고정한 실험 조건이다. 모델 호출 wall time과 pacing 처리량을 분리했다.

## 6. 토큰 참고값

| 범위 | Azure 입력/출력 | Qwen 입력/출력 |
|---|---:|---:|
| 품질 지정 응답 30회 | 11,482 / 1,157 | 8,756 / 1,107 |
| 최종 실행 전체 91회 | 34,824 / 3,564 | 26,555 / 3,355 |

모델별 tokenizer가 달라 토큰 수를 입력 동일성 증거로 사용하지 않는다. Azure의 실제 비용은 Cost Management 청구 자료와 대조하지 않았으므로 제시하지 않는다. 로컬 모델도 하드웨어와 전력 비용이 0이라는 뜻은 아니다.

## 7. 해석

이번 실험은 네 범주를 복구하면 BOLA 판단이 가능해진다는 것을 같은 사례에서 확인했다. 동시에 근거가 끝내 복구되지 않은 사례에서 모델의 정책 차이도 드러났다.

- BOLA 탐지는 네 범주가 완전한 8건에서 두 모델 모두 8/8이었다.
- 전체 BOLA 10건 기준 recall은 두 모델 모두 80%다. 차이는 미확인 2건을 Azure가 보류하고 Qwen이 정상으로 오판한 데 있다.
- 정상 BOLA 오탐은 두 모델 모두 0/10이다.
- Azure는 불완전 근거를 안전하게 보류했지만 정상 정답도 확정하지 못해 coverage가 낮다.
- Qwen은 coverage가 높지만 BOLA 미탐 2건과 보류 과확정 6건이 발생했다.

따라서 논문에는 BOLA recall만 단독으로 쓰지 않고 `근거 완전성`, `정상 오탐`, `보류 유지`, `coverage`, `확정 정확도`를 함께 제시한다.

## 부록 A. 입력 표현 개선 전 v3 예비 기준선

v3에서는 BOLA 10건이 호출자 신원과 소유자 관계 없이 같은 범주형 입력으로 압축됐다. Azure는 10건을 모두 보류했고 Qwen은 10건을 모두 정상으로 판정했다. v4의 개선은 모델 교체가 아니라 로컬 causal 근거 표현을 보강한 결과다.

v3 무간격 예비 실행의 Azure 429 43건과 timeout 1건은 할당량 관찰로만 남기며 최종 v4 성능과 합산하지 않는다. 기존 `운영 도달 24건`도 새 resolver 적용 전 파이프라인 기준이므로 최종 표에서 사용하지 않는다.

## 참고

- [실험 규약](2026-12-12-stage2-model-comparison-protocol.md)
- [Microsoft Foundry Responses API usage 필드](https://learn.microsoft.com/en-us/rest/api/microsoft-foundry/azureopenai/responses?preserve-view=true&view=rest-microsoft-foundry-v1)
- [Azure OpenAI quota와 제한](https://learn.microsoft.com/en-us/azure/foundry/openai/quotas-limits)
