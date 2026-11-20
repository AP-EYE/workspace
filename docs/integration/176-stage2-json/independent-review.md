# #176 정답·근거 독립 검토와 불일치 조정

2026-11-18(KST). 앞선 연결 검증에서 선정한 **Memos 0.9.0 고정 HTTP 36건을 별도 모델로 블라인드 검토하고, 불일치를 원본·공식 제품 근거로 조정했다.** 최종 정답은 정상 28건(허용 22·차단 6), BOLA 8건, 보류 0건이다. 기존 gold 변경은 0건이다. 아래의 역사적 신원 근거를 수용한 이 범위에서 미해결 사례는 없다. wger·VAmPI나 #175의 향후 평가 세트까지 검토했다고 확대하지 않는다.

**블라인드 모델들이 정답에 합의한 결과는 아니다.** 두 완료된 검토 모두 기존 라벨과 14건씩 달랐고, 소유자·회원·실제 응답을 오독했다. 원답은 그대로 보존했다. 최종 조정자는 기존 정답과 탐지기 출력을 본 Codex이며 `blind=false`, `human_verified=false`로 기록했다. 사람의 독립 검토·PR 승인은 아직 없다.

## 결과와 읽는 순서

| 단계 | 실제 실행 | 원답 정상 / 보류 / BOLA | 처리 |
|---|---|---|---|
| Llama 3.1 8B, 전체 응답·6건 묶음 | 6회, 36건 완료 | 30 / 0 / 6 | 기존 라벨과 14건 불일치, 상태·라벨 모순 24건, 실제 접근 오독 3건. 원답 보존 |
| Qwen3-4B-Instruct-2507, Ollama·6건 묶음 | 첫 응답 잘림·JSON 오류, 두 번째 요청 취소 | 집계하지 않음 | 유효한 사례 검토 0건. 실패·중단 기록 보존 |
| 같은 Qwen3 4B, llama.cpp·단건 | 36회, 36건 완료 | 18 / 9 / 9 | 기존 라벨과 14건 불일치, 9요청의 11객체 허용 의도 오독, 상태·라벨 모순 9건. 원답 보존 |
| 원본·공식 제품 근거로 조정 | 36요청·52객체 관측 검토 | **28 / 0 / 8** | 기존 라벨 변경 0건. 정상은 허용 22·차단 6으로 분리 |

오류 종류는 겹치므로 건수를 합산하지 않는다. 동일 36건을 다시 검토한 것이며 72개의 독립 사례가 아니다. BOLA 8요청도 목록 공개 범위 우회라는 한 원인을 여러 조건으로 확인한 것이지 취약점 8개가 아니다. 검토 프로토콜을 실패에 맞춰 바꿨으므로 미관측 평가 세트의 정확도 비교로 사용할 수 없다.

1. [최종 사례별 정답·근거·원답과의 차이](evidence/blind-review-native-20261118/adjudication.json)
2. [조정에 추가한 제품 회원 UI·원본 신원 대응](evidence/blind-review-native-20261118/adjudication-sources.json)
3. [단건 검토 오류 목록](evidence/blind-review-native-20261118/errors.json) · [첫 검토 오류 목록](evidence/blind-review-20261117/errors.json) · [중간 시도 중단 기록](evidence/blind-review-followup-20261118/run/aborted.json)
4. [원답과 기존 gold 비교](evidence/blind-review-native-20261118/comparison.json) · [형식·상태·입력 무결성 검사](evidence/blind-review-native-20261118/validation.json)
5. [최종 산출물 확인 기록](evidence/independent-review-verification.json): 세 시도의 봉인·사전 커밋, 원본 36건·52객체 대응, 출처 발췌·해시, 이전 실제 LLM 재검증 코드와의 일치

### 무엇을 어떤 근거로 조정했나

- **본인을 타인으로 해석:** alice의 principal은 1이고 memo 3의 creator도 1이다. bob은 세션 별칭이며 실제 로그인 이름 bobby의 principal은 2, memo 6의 creator도 2다. R012/R014/R019/R020의 본인 PRIVATE 읽기는 정상이다. 로그인·동일 세션의 요청·원본 응답 creator·소유자 대조군을 함께 대조했다.
- **회원을 별도의 역할로 오해:** 공식 [회원 생성 화면](https://github.com/usememos/memos/blob/c0cb01b5279fcdca7810ba932aa57d9f55a9e946/web/src/components/Settings/MemberSection.tsx#L55-L63)은 `USER` 계정을 만들며 회원 목록은 사용자 목록과 현재 사용자 행으로 구성한다. 이 제품 근거와 실제 등록 계정 대응에 따라 alice/HOST·bobby/USER를 인스턴스 회원으로 해석한다. R015의 “USER는 회원이 아니다”와 R029의 “HOST는 회원 근거가 없다”는 주장을 채택하지 않았다. 이 추가 UI 근거는 봉인된 모델 입력에 소급 삽입하지 않았다.
- **PUBLIC·PROTECTED·PRIVATE 혼동:** 공식 화면은 전체 공개·회원 공개·본인 전용을 구분한다. 익명에게 PROTECTED/PRIVATE 본문이 반환된 R006/R018, 타인 PRIVATE가 반환된 R004는 BOLA다. 로그인만으로 타인 PRIVATE가 허용되지는 않는다.
- **차단 응답에 보호 본문이 없다는 이유로 보류:** 소유자 조회에서 존재·내용을 확인한 객체, 기록된 유효 세션 또는 의도한 익명 대조군, 실제 403 오류 본문을 함께 사용했다. 이 조건이 확인된 R003/R008/R022/R033은 정상 차단이다. 임의의 403 응답만으로 차단 정답을 만든 것은 아니다.
- **라벨은 맞지만 설명은 틀림:** R010/R030/R036은 PUBLIC와 PROTECTED가 섞인 목록을 모두 PUBLIC이라고 설명했다. R007은 본인 PRIVATE 읽기 허용 이유를 회원 역할과 구분하지 않았다. 최종 사례별 근거에 각 객체의 실제 공개 범위·소유 관계를 따로 기록했다.

과거 로그인 응답 전문·쿠키·서버 인증 로그를 새로 확보하지는 않았다. 신원 판단은 원본 수집기의 실제 로그인/세션 사용 절차와 원본의 소유자·회원 읽기 대조군을 신뢰한다. 이 전제를 독립적으로 다시 입증한 신원 감사라고 표현하지 않는다. 별도 정책 파일이 없다는 사실만으로 제품의 명시적 공개 범위 설명까지 없는 것으로 취급하지도 않는다.

생산 분석기의 실제 LLM 재검증에 사용했던 원본 12번(R031, 타인의 PUBLIC 읽기)과 16번(R021, 타인의 PRIVATE 노출)은 마지막 블라인드 모델에서도 각각 정상·BOLA였다. 다른 사례의 실패가 있으므로 이 둘의 일치를 전체 모델의 정확도나 원답 전체의 신뢰성으로 확대하지 않는다. 실제 분석기 8회 재검증과 화면 전체 흐름의 시점·범위는 [실행 확인서](verification.md)와 [실패 분석](failure-analysis.md)을 따른다.

## #176 완료 조건 대응

| 완료 조건 | 근거 |
|---|---|
| 정답·근거 독립 검토 및 오류 목록 | 위의 사전 고정 입력·별도 모델 원답·조정 기록 36건. 블라인드 답과 담당자 조정을 구분 |
| 고정 JSON·#172 공통 선별 연결 | [규격·공통 인계·API](README.md), 본문/결과 v4 및 계약 검사 |
| 수집 → 피처 → 1차 → 실제 2차 → 저장 → 표시 | [실제 E2E 기록](evidence/e2e-20261117-final/verification.json), 화면 자동 갱신·새로고침 후 유지 |
| 정책 없이 동작·선택적 근거 | 위 E2E의 `ok/보류`, [실제 큐 재검증](evidence/memos-fix-20261117/verification.json)의 정책 누락·충돌 대조군 |
| 대표 실패·재현 방법 | [판정/설명 모순 원인과 재검증](failure-analysis.md), 이 문서의 검토 모델 오류와 재현 절차 |

이 표는 선정 범위의 개발·검증 산출물 완료를 뜻한다. 팀의 PR 승인과 병합은 별도이며, 사람의 독립 라벨 검증을 했다고 표시하지 않는다.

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
python -B -m ap_eye.tests.blind_review_stage2_memos verify --output docs/integration/176-stage2-json/evidence/blind-review-followup-20261118
python -B -m ap_eye.tests.blind_review_stage2_memos verify --output docs/integration/176-stage2-json/evidence/blind-review-native-20261118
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

실행은 완료했다. 세 번째 입력은 [`61d05de`](https://github.com/AP-EYE/workspace/commit/61d05dec6acee46c713f11fc16455ac7fc9bfe8b), 36건 원답은 정답 비교 전 [`17bb7d9`](https://github.com/AP-EYE/workspace/commit/17bb7d95ee38a08504df4aa7df3a9dc25c3b309f)에 봉인했다. 재호출은 없었다. 36개 원문 모두 중복 키 없이 구조·객체 범위·실제 필드 생성 순서를 통과했고 저장된 해석 결과와 일치했다. 이 통과는 내용이 옳다는 뜻이 아니며, 내용 오류와 최종 조정은 위 결과 표와 사례별 파일에 남겼다.

검토 도구의 입력 유출 방지·봉인·중복 필드·실제 생성 순서·근거 검사 회귀 14개가 통과했다. 산출물 최종 점검에서는 봉인·출처·사례 대응·문서 링크를 검사했다. 이번 보완은 검토 도구와 문서만 변경했으며 `model/ops/screening` 제품 코드는 앞선 실제 LLM 8회 재검증 시점과 같다. 전체 제품 테스트나 브라우저 E2E를 이번에 다시 실행한 것으로 세지 않는다.
