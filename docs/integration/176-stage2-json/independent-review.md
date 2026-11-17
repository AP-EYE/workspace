# #176 정답·근거 독립 검토 — 사전 고정 절차

이 문서와 `evidence/blind-review-20261117/{packet,mapping,freeze}.json`, `system.txt`를 **모델 검토 전에 커밋**한다. 결과와 기존 라벨 비교는 후속 커밋에 추가한다. 현재 범위는 앞선 연결 검증에서 선정했던 Memos 0.9.0 고정 HTTP 36건 전부다. wger·VAmPI나 #175의 향후 평가 세트까지 검토했다고 확대하지 않는다.

## 검토 근거

기존 AI 보조 검토는 서버의 단건 조회 권한 경계를 의도 근거로 사용했고, 담당 AI가 기존 집계를 이미 봤다. 그 기록은 삭제하거나 블라인드 검토로 바꾸지 않는다. 이번에는 같은 고정 버전의 **제품 화면에 표시되는 공개 범위 설명**을 별도 의도 근거로 사용한다.

- [공식 화면 문구](https://github.com/usememos/memos/blob/c0cb01b5279fcdca7810ba932aa57d9f55a9e946/web/src/locales/en.json#L101-L105): PRIVATE는 본인, PROTECTED는 회원, PUBLIC은 모두에게 보인다고 안내한다.
- [공개 범위 선택 값](https://github.com/usememos/memos/blob/c0cb01b5279fcdca7810ba932aa57d9f55a9e946/web/src/helpers/consts.ts#L10-L14)과 [화면 문구·저장 필드 연결](https://github.com/usememos/memos/blob/c0cb01b5279fcdca7810ba932aa57d9f55a9e946/web/src/components/ShareMemoDialog.tsx#L105-L122)을 함께 확인한다. 취약한 목록 서버의 반환 동작을 허용 의도로 삼지 않는다.
- 원본 수집기의 로그인·세션 대응·객체 생성 부분, 원본 응답과 소유자 조회 대조군 6개를 사용한다. 기존 `allowed`·`expected`·gold 계산 부분은 검토 모델에 전달하지 않는다. 로그인 응답 전문·쿠키를 새로 입수한 검증은 아니며 역사적 수집 절차를 신뢰하는 한계는 남는다.

원문 전체의 SHA-256, 정확한 발췌 위치, 앱 commit/image가 `packet.json`에 있다. 해시는 Windows/Linux checkout 차이를 없애기 위해 UTF-8 텍스트의 CRLF만 LF로 통일한 바이트에 계산한다. 원본 HTTP는 수정하지 않고 모든 사례의 응답을 그대로 복사한다. `gold_bola`, `kind`, `allowed_ids`, `forbidden_ids`, 파생 `returned_ids` 등은 입력 필드 허용 목록으로 제거한다. 객체 본문 안의 공개 범위는 실제 응답 데이터라 보존한다.

## 독립성 범위와 실행 순서

1. 탐지기 **Qwen3 8B**와 별도 계열인 로컬 **Llama 3.1 8B**가 새 세션에서 검토한다. [모델 출처](https://ollama.com/library/llama3.1:8b). 모델 digest·실행기 버전은 실행 시작 때 보존한다. 데이터는 외부 추론 API로 보내지 않는다.
2. 고정 seed로 순서를 섞어 `R001` 같은 검토 ID를 준다. 원본 인덱스 대응표·기존 라벨·집계·탐지기 입력/출력·이전 검토 결과는 모델에 주지 않는다. 모델에게 파일·검색·도구 접근도 주지 않는다.
3. 6건씩 6회, 매회 system/user 두 메시지만 보낸다. 앞선 답변을 다음 호출에 넣지 않는다. 구조만 제한하는 JSON schema는 세 라벨을 모두 허용하며 특정 정답으로 생성 값을 제한하지 않는다.
4. 객체마다 의도·실제 접근을 검토하고 사례 라벨·이유·출처·불확실성을 남긴다. 형식 오류도 원문과 함께 저장한다. 답을 고치거나 원하는 결과가 나올 때까지 재호출하지 않는다.
5. 모든 원문·해석 결과의 SHA-256을 `seal.json`으로 봉인한 뒤에만 `compare` 명령이 기존 gold를 읽는다. 봉인 전 비교, 입력/응답 변경, 결과 덮어쓰기를 거부한다. 봉인은 변경 탐지 수단이며 운영체제 수준 격리는 아니다. 실제 모델 요청 전문도 공개해 전달 범위를 확인할 수 있게 한다.
6. 불일치·근거 누락·모순은 별도 오류 목록으로 남긴다. 조정하는 담당 Codex는 이미 기존 정답을 본 상태이므로 조정 기록을 블라인드 결과와 구분한다. 원본 gold와 최초 검토 답변은 보존한다.

**AI의 입력 독립 검토이며 사람의 독립 승인이나 탐지 성능 평가가 아니다.** 담당 Codex의 기존 라벨 노출은 그대로 명시한다. 다른 모델을 썼어도 모델 학습 자료의 독립성까지 입증한 것은 아니다. 최종 PR 승인·병합은 팀의 별도 검토 절차다.

## 재현

저장된 결과의 무결성 검사와 기존 라벨 비교는 모델 호출 없이 가능하다. 저장된 `comparison.json`을 덮어쓰지 않으므로 재비교는 새 폴더 복사본에서 그 비교 파일만 제외하고 실행한다.

```powershell
$env:PYTHONPATH = 'src'
python -B -m ap_eye.tests.blind_review_stage2_memos verify --output docs/integration/176-stage2-json/evidence/blind-review-20261117
python -B -m unittest ap_eye.tests.test_stage2_blind_review -v
```

새 검토를 재현하려면 위 upstream commit의 세 소스 파일을 로컬 cache에 원본 바이트로 저장한다. 표준 Python 외에 시험용 `jsonschema`가 필요하다. Ollama에 해당 모델을 준비하고 loopback 주소로 실행한다. 모델 가중치·실행 로그는 Git 제외 폴더에 둔다.

```powershell
python -B -m ap_eye.tests.blind_review_stage2_memos freeze --source-cache .runtime/independent-review-sources --output .runtime/new-blind-review
# 입력을 먼저 확정하고 커밋/해시를 기록한 뒤 실행한다.
python -B -m ap_eye.tests.blind_review_stage2_memos infer --output .runtime/new-blind-review --endpoint http://127.0.0.1:18546
python -B -m ap_eye.tests.blind_review_stage2_memos compare --output .runtime/new-blind-review
```

이 절차는 모델 출력의 사실성을 자동 보증하지 않는다. 결과를 조정할 때도 [정답 검토 기준](review-criteria.md)의 근거 부족/충돌은 보류 원칙을 적용한다.

## 최초 블라인드 검토의 실패와 후속 절차

입력은 [`40bd194`](https://github.com/AP-EYE/workspace/commit/40bd1941261b56ace437f73203a860aeea5eb8fd), 모델 답변 전체는 정답 대조 전 [`41d3ebe`](https://github.com/AP-EYE/workspace/commit/41d3ebeb8616ab03cb8ca148866b7aaa8c8ccfed)로 각각 먼저 올렸다. 6회 호출로 36건의 최초 답변을 확보했으며 형식 오류·재호출은 없었다.

그러나 **Llama 3.1의 답변은 정답으로 채택할 수 없었다.** [원문 비교](evidence/blind-review-20261117/comparison.json)는 정상 30·BOLA 6으로 기존 기록과 14건 불일치였다. [내용 검사](evidence/blind-review-20261117/validation.json)는 자기 객체 상태와 라벨 모순 24건, 실제 접근과 주장 불일치 3건을 찾았다. 이들은 서로 겹칠 수 있어 합산하지 않는다. 403 응답을 반환으로 해석한 R008/R016, 본인 비공개 메모의 실제 반환을 차단으로 기록한 R014, 익명에게 PROTECTED/PRIVATE를 허용한 R018 등이 있다. 기존 gold를 이 모델 답으로 덮어쓰지 않았다.

후속 검토는 **관측 사실·허용 의도 → 이유 → 최종 라벨** 순서로 바꾼 별도 프로토콜이다. 객체의 ID·소유자·공개 범위·내용과 HTTP 상태·오류는 그대로 두고 타임스탬프 등 무관한 필드만 제거한다. 일반 결정표를 명시하되 사례별 정답은 넣지 않는다. 모델은 로컬 캐시의 [Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507) Q4_K_M을 사용한다. 가중치 SHA-256은 `85e4a5b7b8ef0e48af0e8658f5aaab9c2324c76c1641493f4d1e25fce54b18b9`이며, 탐지기의 Qwen3 8B와 다른 체크포인트이지만 **같은 모델 계열**이다. 모델과 지시 형식을 함께 바꾸므로 한 요인만의 개선 효과를 주장하지 않는다.

후속 [입력 고정본](evidence/blind-review-followup-20261118/freeze.json)은 첫 검토의 실패를 본 뒤 설계했다는 점을 기록한다. 새 검토 모델에는 기존 gold·첫 검토 답변·불일치 목록·탐지기 출력이 전달되지 않는다. 최초 실패를 지운 재시험이나 미관측 평가 세트의 성능 측정으로 표현하지 않는다. 후속 결과도 봉인·커밋 후에만 대조한다.

이 두 번째 시도는 **미완료**로 보존했다. 최초 응답이 4,096토큰 한도까지 손상 문자를 반복해 JSON 해석에 실패했고, 다음 요청은 취소했다. [중단 기록](evidence/blind-review-followup-20261118/run/aborted.json)과 원문을 봉인했으며 36건 검토 완료로 세지 않는다. 또한 `facts_first`로 Schema 속성 순서를 정했어도 실제 원문은 `label`을 먼저 출력했다. JSON Schema 속성 순서가 생성 순서를 보장한다고 가정한 검토 도구의 문제다.

이를 고친 세 번째 프로토콜은 같은 가중치를 고정된 로컬 llama.cpp `b12030`에서 **한 요청씩** 호출한다. 생성에는 일반 JSON 형식만 요청하고, 답을 제한하는 Schema는 생성 후 검사에만 쓴다. 최종 판정 필드를 `verdict`로 구분하고 원문에서 `objects → reason → verdict(마지막)` 순서인지 실제로 검사한다. 판정 값을 바꾸는 보정은 없다. [모델 제작자 권고](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507#best-practices)의 temperature 0.7, top-p 0.8, top-k 20, min-p 0과 고정 seed를 사용한다. 단건 출력 상한은 1,024토큰이다.

세 번째 [사전 고정본](evidence/blind-review-native-20261118/freeze.json)에도 방법 변경과 앞선 미완료 시도의 해시를 기록한다. 검토 모델에는 이전 결과·정답을 전달하지 않는다. 입력 블라인드는 유지하지만 검토 도구를 개선한 탐색적 절차라는 점, 사람 검토가 아니라는 점은 그대로다.
