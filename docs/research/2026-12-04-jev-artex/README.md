# ARTEX 자료로 공식 Jev와 로컬 SemIf 비교

이슈: https://github.com/AP-EYE/workspace/issues/293

## 자료와 평가 범위

2026-11-26 ARTEX 자료 1,338건에서 조회 GET 656건을 골랐다. POST·PUT·PATCH·HEAD 682건은 이번 읽기 BOLA 선별에서 제외했다. crAPI 166건, DVAPI 124건, vuln-bank 193건, VulnShop 173건이다. 비공개 Filebeat Bulk의 해시와 요청 ID 집합을 공개 인계본과 대조했다.

정답 축은 확인된 노출 5건, 차단 1건, 미확정 650건이다. 미확정을 정상으로 처리하지 않았다. 공격 시도 431건은 BOLA 정답 431건을 뜻하지 않는다. 검증된 정상 집단이 없어 전체 정확도·정밀도·오탐률은 계산하지 않는다. 기존 합성 트래픽 두 건과도 합산하지 않는다.

## 모델 입력

1. 현재 요청의 메서드·경로·쿼리·응답 상태·크기·JSON 구조·응답시간과 같은 run의 직전 요청 최대 3건을 사용했다. 미래 요청은 넣지 않았다.
2. 토큰·비밀번호·쿠키·API 키 필드 값은 제거했다. JSON 문자열과 식별자 값은 실행마다 생성한 HMAC 가명으로 바꿨다. 같은 가명은 원문 값의 일치를 보존할 뿐, 동일인이나 객체 소유자라는 증거가 아니다. 비 JSON 본문은 길이만 남겼다.
3. 깊이 5, 객체 키 24개, 배열 원소 4개까지 보존하고 생략 건수를 표시했다. 16,000바이트를 넘으면 과거 문맥부터 줄이고 표시한다. 이번 최대 요청은 12,261바이트였다.
4. outcome, behavior_intent, 라벨 근거, resource_owner_alias, actor_alias, Planner 의도는 모델에 보내지 않았다. 공개 주석의 소유자를 모델 관측으로 복사하면 정답 유출이므로 제외했다.
5. 실제 소유자·접근 허용 정책을 새로 복원한 실험은 아니다. 원문 의미를 가명화했고 과거 문맥도 제한했다. 원문 전체·완전한 세션·현재 운영 피처 입력의 성능을 나타내지 않는다.

두 모델은 같은 state와 질문, 같은 순서의 normal/suspect/insufficient 선택지 설명을 사용한다. Jev choice API와 SemIf 프롬프트 직렬화는 다르다. 평가 라벨은 입력 파일과 분리했다.

## Jev 결과

Jev 1.14.0은 656건 모두 응답했다. suspect 46건, insufficient 578건, normal 32건이다. 확인된 노출 5건은 suspect 1건, insufficient 4건, normal 0건이었다.

insufficient를 유지하면 624/656건(95.1%)이 후속 검토 대상이다. 5건을 모두 남긴 것은 최종 BOLA 판정 5건 성공이나 높은 정밀도를 뜻하지 않는다. 기존 기준 1-P(normal)>0.05를 이식하면 656건 전부 검토 대상으로 잡힌다. 검증 없이 운영에 적용하지 않는다.

입력 1,269,904토큰, 공개 입력 단가 $0.042/100만 토큰 기준 예상 사용료 $0.053335968이다. 출력은 무료다. 세금·충전 수수료·청구 조정은 포함하지 않았다. 요청시간 중앙값 190.6305ms, 관측 p95 216.506ms다. 인터넷·장비 부하를 통제한 성능 비교는 아니다.

## SemIf 비교

기존 SemIf 방식과 Qwen3-4B Q4_K_M은 656건 전부를 suspect로 골랐다. 확인된 노출 5건도 모두 suspect지만, 전체를 검토하므로 후보를 줄이지 못한다. 이번 가명 입력·질문·모델 설정의 결과이며 SemIf 전체 제품 성능을 대표하지 않는다.

| 결과 | Jev | SemIf 방식 + Qwen3-4B |
|---|---:|---:|
| 정상 후보 normal | 32 | 0 |
| 의심 suspect | 46 | 656 |
| 정보 부족 insufficient | 578 | 0 |
| 의심과 정보 부족을 합친 검토 대상 | 624 | 656 |
| 확인된 노출 5건의 분류 | 의심 1, 정보 부족 4 | 의심 5 |
| 0.05 임계값을 그대로 적용한 검토 대상 | 656 | 656 |

**결론:** 이번 조건에서 Jev는 정상 후보와 정보 부족을 나눴지만, 보류를 포함하면 95.1%를 다시 봐야 한다. Jev가 BOLA를 더 잘 찾는다는 결론은 내릴 수 없다. 단가만으로 교체를 결정하기보다, 원문 의미를 보존하는 안전한 입력과 실제 관측에서 복구한 요청자·객체 관계, 검수된 정상 사례를 갖춘 비교가 필요하다. 정답표의 소유자 주석을 입력에 복사하는 방식으로 이 한계를 메우지 않는다.

SemIf 최초 실행은 650건 성공, 문맥 길이 초과 6건이었다. 본문을 자르지 않고 실패한 6건만 8,192토큰 문맥으로 다시 실행해 모두 성공했다. 다른 650건은 4,096토큰 문맥 그대로다. 원 시도와 재시도는 각각 보존했고 최종 집계는 요청당 한 결과만 사용한다. 재시도 프로세스의 셸 종료 표시는 1이었지만 manifest는 completed, 6개 응답과 입력 해시 대조는 모두 성공했다. 이를 숨기거나 오류 시도 6건을 정답에 합산하지 않았다.

## 검증과 실행

분류 실패를 정상으로 바꾸지 않는다. API 오류와 사용량 누락 시 중단하고 미계상 호출을 남긴다. 이번 Jev 실행은 재시도 0회, 미계상 호출 0건이다. 선택지 확률과 confidence는 별도 저장했고, 이번 업무의 정답 확률로 검증한 값은 아니다.

API 호출은 Python 표준 라이브러리를 사용한다. 로컬 비교는 기존 CUDA llama-cpp-python 환경, Qwen3-4B Q4_K_M과 고정 SemIf prompt/tokenizer 계약을 쓰는 GGUFScorer다. 문맥 4,096토큰, GPU 전체 offload 요청, warm-up 없음이며 모델 로딩은 요청시간에서 제외한다. upstream 파일은 수정하지 않았다.

```powershell
$env:PYTHONPATH='src'
python -m ap_eye.research.jev_artex prepare --private-raw D:/SJH_Data/Projects/workspace/.runtime/private-datasets/issue214/PRIVATE-raw-filebeat-bulk.ndjson --output docs/research/2026-12-04-jev-artex/prepared-new
# TYPESAFE_API_KEY를 안전한 프로세스 환경변수로 설정한 뒤 실행한다.
python -m ap_eye.research.jev_artex execute --prepared docs/research/2026-12-04-jev-artex/prepared --output docs/research/2026-12-04-jev-artex/live-new
& D:/SJH_Data/Projects/semif-cuda-172/.venv/Scripts/python.exe -m ap_eye.research.jev_artex semif --prepared docs/research/2026-12-04-jev-artex/prepared --output docs/research/2026-12-04-jev-artex/semif-new --vendor-src D:/SJH_Data/Projects/semif-1f2dea3/src/src
python docs/research/2026-12-04-jev-artex/verify.py --private-raw D:/SJH_Data/Projects/workspace/.runtime/private-datasets/issue214/PRIVATE-raw-filebeat-bulk.ndjson
```

Jev 실행 시작 당시 소스는 provenance/live-runner.py, 최초 SemIf 비교 소스는 provenance/comparison-runner.py, 문맥 재시도 소스는 provenance/retry-runner.py에 보존했다. 각 해시를 실행 manifest와 대조했다. manifest의 파일 해시는 Windows에서 쓴 CRLF 파일 기준이라, 루트 `.gitattributes`로 이 폴더와 정책 재실행 폴더의 `*.jsonl`을 줄바꿈 변환 없이 저장한다. LF 환경이나 GitHub ZIP에서도 같은 바이트가 나오고, `verify.py`가 파일 해시와 manifest를 직접 비교한다. 사본은 실행 당시 증거이며 실행 진입점은 src/ap_eye/research/jev_artex.py다.

공개 입력은 #316 리뷰 뒤 경로를 다시 가명화한 사본이다. 같은 HTTP 메서드의 OpenAPI 템플릿을 대조해 위치가 고정된 조각만 남겼다. 일치하는 명세가 없으면 비어 있지 않은 조각을 모두 가렸다. 처음 가린 참조는 보존했고 새로 가린 값의 참조는 당시 본문과의 값 일치를 보장하지 않는다.

검증기는 현재 요청과 이전 요청의 경로를 비공개 원문과 대조한다. ARTEX 준비 입력과 정책 실험 사본 5개에서 드러난 동적 경로 값은 0건이었다. 기존 실행 결과의 해시는 `original_payload_sha256`에 연결하고, 공개 사본은 `payload_sha256`으로 확인한다. `original_requests_sha256`은 과거 실행 manifest와 대조한다. 표의 수치는 당시 입력으로 얻었으며 가명화 후 모델을 재호출하지 않았다. 검증기는 두 모델의 656개 ID 집합, 라벨 유출 0건, 미래 시각 유입 0건, 자격증명 원문 118개와 공개 입력의 일치 0건도 확인한다.

## 근거

- [데이터 출처](../../dataset/issue214-autonomous-campaign-20261126/README.md)
- [준비 manifest](prepared/manifest.json), [가명화한 공개 입력](prepared/requests.jsonl), [평가 라벨](prepared/labels.jsonl)
- [Jev 실행](live-first/manifest.json), [Jev 결과](live-first/results.jsonl), [Jev 집계](live-first/summary.json)
- [SemIf 최초 실행](semif-first/manifest.json), [재시도](semif-retry/manifest.json), [최종 결과](semif-final/results.jsonl), [최종 집계](semif-final/summary.json)
- [두 모델 검증](verification.json), [최종 병합](semif-final/manifest.json)
- [공식 모델·가격](https://docs.typesafe.ai/models), [HTTP 계약](https://docs.typesafe.ai/api)
