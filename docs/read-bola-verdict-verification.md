# 읽기 BOLA 판정 사례별 검증 (#96)

기존 판정 코드 `src/ap_eye/verdict/read_bola.py`의 `judge_read`가 **비공개 접근·공개·정상 공유·근거 부족** 네 종류를 각각 어떻게 처리하는지 확인한다. 판정 규칙을 새로 설계하지 않고(범위 밖), 현재 동작을 사례로 고정하고 틀리거나 부족한 부분을 기록한다. 판정 코드는 수정하지 않았다. 확인은 세 층으로 했다.

1. **판정 함수**: `judge_read`에 입력을 직접 넣어 분기를 하나씩 확인했다. `src/ap_eye/tests/test_verdict.py` 17건(기존 6 + 신규 11)과 변이 확인.
2. **실제 경로**: 실제 검사에서 판정 함수에 들어가는 입력은 응답 해석(`evidence.interpret_response`) 결과다. 이 경로는 기존 테스트 `test_evidence.py`·`test_configured_scan.py`가 다루며, 4종에 어떻게 대응되는지 정리했다.
3. **실제 앱**: 수정하지 않은 Memos 0.9.0에 실제 GET 요청을 보낸 기존 검사 결과에서 4종이 어떻게 판정됐는지 확인했다.

## 판정 입력

`judge_read(record_id, owner, other, policy)` — 같은 객체를 **소유자 계정**과 **다른 계정**으로 조회한 두 응답과, 독립적으로 받은 **접근 정책**을 대조한다.

- `owner` / `other`: `{status, body, error}` (body는 `{id, owner}` 형태 또는 None)
- `policy`: `{owner, visibility("private"|"public"|"shared"), allowed_readers: [계정...]}`
- 반환: `(판정, 이유)` — 판정은 `정상` / `보류` / `BOLA`
- 기본 계정 이름: 소유자 `bob`, 다른 계정 `alice`

## 기대 판정의 근거

표의 "기대" 열은 코드를 읽고 정한 것이 아니라 [10/30 회의록](../discussion/2026-10-30%20회의록.md)의 판정 기준에서 가져왔다.

> "요청자 신원, 객체 소유자, 공개 여부와 정상 공유 권한을 확인하고 정상·보류·BOLA로 구분한다." (결정)
> "공개 데이터나 정상 공유 권한이 있는 경우는 BOLA에서 제외해야 한다. 요청자와 소유권·공개 정책의 근거가 부족한 경우에는 보류로 구분한다." (BOLA 탐지의 핵심과 Akto 한계)

이 기준을 사례에 적용하면 다음과 같다.

- 다른 계정이 **허용되지 않은 비공개·공유 객체를 실제로 받으면** BOLA
- **공개**이거나 **허용 목록에 있는 계정**이면 BOLA에서 제외 → 정상
- 다른 계정이 **차단(403/404)**되면 접근이 일어나지 않았으므로 정상
- 정책·소유권·응답 중 **하나라도 확인되지 않으면** 보류

## 사례별 검증 표

| # | 분류 | 입력(두 계정 응답 + 정책) | 기대 | 실제 | 이유(코드가 돌려준 값) | 테스트 |
|---|---|---|---|---|---|---|
| 1 | 비공개 접근(차단) | private, 소유자 200, 다른 계정 **403** | 정상 | 정상 | 소유자는 조회하고 다른 계정의 조회는 차단됨 | `test_denied_access_is_normal` |
| 2 | 비공개 접근(차단) | private, 소유자 200, 다른 계정 **404** | 정상 | 정상 | 소유자는 조회하고 다른 계정의 조회는 차단됨 | `test_not_found_for_other_account_is_normal` |
| 3 | 비공개 접근(유출) | private, 소유자 200, 다른 계정 **200**(허용 목록에 없음) | BOLA | BOLA | 비공개 bob 소유 객체를 허용되지 않은 alice도 조회함 | `test_private_object_returned_to_other_account_is_bola` |
| 4 | 공개 | **public**, 두 계정 200 | 정상 | 정상 | 공개·공유 정책에서 alice의 조회를 허용함 | `test_explicit_public_or_shared_access_is_normal` |
| 5 | 정상 공유 | **shared**, 다른 계정이 **허용 목록에 있음**, 200 | 정상 | 정상 | 공개·공유 정책에서 alice의 조회를 허용함 | `test_explicit_public_or_shared_access_is_normal` |
| 6 | 공유 대상 아님 | **shared**, 다른 계정이 **허용 목록에 없음**, 200 | BOLA | BOLA | 비공개 bob 소유 객체를 허용되지 않은 alice도 조회함 ※ | `test_shared_but_account_not_a_reader_is_bola` |
| 7 | 근거 부족: 정책 없음 | policy=None | 보류 | 보류 | 객체의 소유·공개·공유 정책이 확인되지 않음 | `test_missing_policy_does_not_establish_bola` |
| 8 | 근거 부족: 정책 소유자 다름 | 정책 owner=carol (소유자 계정은 bob) | 보류 | 보류 | 객체의 소유·공개·공유 정책이 확인되지 않음 | `test_policy_owned_by_someone_else_is_hold` |
| 9 | 근거 부족: 정책 불완전 | 허용 목록에 소유자 bob이 없음 | 보류 | 보류 | 허용 계정 정책이 확인되지 않음 | `test_policy_without_owner_as_reader_is_hold` |
| 10 | 근거 부족: 다른 계정 응답 오류 | 다른 계정 응답에 에러 코드 `adapter_transport_error` (body는 정상) | 보류 | 보류 | 요청 또는 응답 해석 실패로 접근 근거가 충분하지 않음 | `test_response_error_is_hold` |
| 11 | 근거 부족: 소유자 응답 오류 | 소유자 응답에 에러 코드 `adapter_timeout` (body는 정상) | 보류 | 보류 | 요청 또는 응답 해석 실패로 접근 근거가 충분하지 않음 | `test_owner_side_error_is_hold` |
| 12 | 근거 부족: 소유자 응답 실패 | 소유자 응답 **500** (body는 정상) | 보류 | 보류 | 소유자 계정의 응답 객체가 요청·정책과 일치하지 않음 | `test_owner_non_200_is_hold` |
| 13 | 근거 부족: 소유자 응답이 다른 객체 | 소유자 응답 id 불일치, 다른 계정 403 | 보류 | 보류 | 소유자 계정의 응답 객체가 요청·정책과 일치하지 않음 | `test_different_owner_object_does_not_establish_normal` |
| 14 | 근거 부족: 다른 계정 응답이 다른 객체 | 다른 계정 응답 id 불일치 | 보류 | 보류 | 다른 계정의 응답 객체가 요청·정책과 일치하지 않음 | `test_different_returned_object_does_not_establish_bola` |
| 15 | 근거 부족: owner 필드 없음 | 다른 계정 body에 `owner` 없음 | 보류 | 보류 | 다른 계정의 응답 객체가 요청·정책과 일치하지 않음 | `test_owner_field_missing_is_hold` |
| 16 | 근거 부족: 응답 소유자 다름 | 정책 owner=bob, 다른 계정 응답 owner=carol | 보류 | 보류 | 다른 계정의 응답 객체가 요청·정책과 일치하지 않음 | `test_policy_owner_differs_from_response_owner_is_hold` |

※ 판정은 맞지만 이유 문구가 공유(shared) 객체를 "비공개"로 표시한다. 아래 한계 3 참고.

→ **16개 사례 모두 기대와 실제가 같다.** 근거가 불완전하면 `정상`이나 `BOLA`로 단정하지 않고 보류로 남긴다. 사례 13은 다른 계정이 차단됐더라도 소유자 응답이 요청 객체와 다르면 정상으로 단정하지 않는다는 점을 보여준다.

## 실제 경로에서의 처리 (응답 해석 → 판정)

실제 검사(`scan.py`)에서는 다음 순서로 판정한다.

```
두 계정의 실제 GET 응답 → evidence.interpret_response(해석) → verdict.judge_read(판정)
```

해석 단계는 응답에서 요청 객체 하나와 소유자만 남긴다. 확인할 수 없으면 **판정 전에** 고정 에러 코드를 붙이고, 판정 함수는 에러가 있으면 보류한다. 그래서 실제 경로의 근거 부족은 대부분 해석 단계에서 정해진다.

| 해석 단계 결과 | 언제 생기나 | 판정 |
|---|---|---|
| `object_missing` | 200 응답(목록 포함)에 요청 객체가 없음 | 보류 |
| `ambiguous_object` | 같은 ID의 객체가 둘 이상 | 보류 |
| `response_mapping_failed` | 응답 구조에서 id·소유자를 꺼낼 수 없음(소유자 필드 없음, null·bool·float ID 포함) | 보류 |
| `adapter_…` / `guard_…` | 통신 실패·시간 초과, 승인·범위·한도 밖 요청 등으로 대상 응답이 없음 | 보류 |
| 상태 코드 | 다른 계정 403·404는 차단, 401·500은 실패, 소유자 쪽 200 아님도 실패 | 차단 → 정상, 실패 → 보류 |

- **다른 계정이 목록을 200으로 받았는데 요청 객체가 없으면 정상이 아니라 보류다.** 목록은 페이지 나눔·필터로 일부만 올 수 있어 차단의 증거가 아니다(`interpret_response` 설명). 반대로 목록에 요청 객체가 있으면 단건과 같이 판정한다.
- 판정 함수 단위 표의 사례 15(owner 필드 없음)는 실제 경로에서는 해석 단계에서 `response_mapping_failed`로 먼저 걸린다. 결과는 같은 보류다.

이 경로를 다루는 기존 테스트(로컬 대상에 실제 HTTP 요청을 보내거나 실제 해석 함수를 거친다)와 4종의 대응은 다음과 같다.

| 분류 | 기존 테스트 | 확인 내용 |
|---|---|---|
| 공개·정상 공유·공유 대상 아님·정책 없음 | `test_configured_scan` `test_public_shared_and_unknown_policy` | public → 정상, shared 허용 → 정상, shared 미허용 → BOLA, 정책 없음 → 보류 |
| 비공개 접근(차단)과 실패 구분 | `test_configured_scan` `test_denied_other_is_normal_but_failed_owner_and_401_are_hold` | 다른 계정 403·404 → 정상, 401·500 → 보류, 소유자도 403 → 보류 |
| 비공개 접근(목록 유출) | `test_configured_scan` `test_list_query_and_missing_paginated_object` | 목록에 요청 객체 있음 → BOLA, 없음·중복 → 보류 |
| 근거 부족(응답 이상) | `test_configured_scan` `test_invalid_large_or_mismatched_responses_are_hold`, `test_redirect_is_not_followed_even_to_same_origin` | JSON 아님·크기 초과·다른 객체·다른 소유자·owner 없음·리다이렉트 → 보류 |
| 근거 부족(해석 실패) | `test_evidence` `test_missing_ambiguous_and_unmappable_objects_never_invent_ids` | `object_missing`·`ambiguous_object`·`response_mapping_failed` → 보류 |
| 근거 부족(통신·경계 실패) | `test_evidence` `test_adapter_and_guard_failures_are_hold_without_a_target_status` | `adapter_…`·`guard_…` 10종 → 보류 |
| 차단도 근거가 있어야 정상 | `test_evidence` `test_actual_target_denial_requires_confirmed_owner_and_policy` | 403·404여도 소유자 응답이 확인되지 않거나 정책이 없으면 보류 |
| 정책·응답 소유자 불일치 | `test_evidence` `test_policy_and_response_owner_are_not_inferred_from_each_other` | 응답 소유자가 정책 소유자와 다르면 보류 |

## 실제 앱에서의 처리 (Memos 0.9.0)

수정하지 않은 Memos 0.9.0 일회용 컨테이너에 스캐너가 GET 10회를 보낸 기존 검사 결과다. 출처: [`docs/target-connection/2026-11-02-memos-issue103/`](target-connection/2026-11-02-memos-issue103/README.md)(`report.json`). 계정은 alice=1, bob=2이고, bob의 공개·공유·비공개 메모가 각각 4·5·6이다. 10/30 실행(`docs/target-connection/2026-10-30-memos/`)도 판정이 같다.

| 분류 | 요청 | 정책 | bob / alice | 판정 |
|---|---|---|---|---|
| 비공개 접근(유출) | `GET /api/memo?creatorId=2&visibility=PRIVATE` (목록) | private, 허용 [2] | 200 / 200, 목록에 메모 6 | BOLA |
| 비공개 접근(차단) | `GET /api/memo/6` | private, 허용 [2] | 200 / 403 | 정상 |
| 공개 | `GET /api/memo/4` | public | 200 / 200 | 정상 |
| 정상 공유 | `GET /api/memo/5` | shared, 허용 [2, 1] | 200 / 200 | 정상 |
| 근거 부족 | `GET /api/memo/6` | 정책 생략 | 200 / 403 | 보류 |

- 실제 앱에서도 4종이 기대와 같이 판정됐다. 실제 BOLA는 단건이 아니라 **목록 조회**에서 나왔다.
- 실제 앱 결과에는 "공유 대상이 아닌 계정(BOLA)"과 해석 단계 보류(`object_missing` 등)가 없다. 이 둘은 위의 판정 함수·실제 경로 테스트로만 확인했다.

## 실행 방법·결과

```
cd src
python -m unittest ap_eye.tests.test_verdict -v
```

```
test_denied_access_is_normal ... ok
test_different_owner_object_does_not_establish_normal ... ok
test_different_returned_object_does_not_establish_bola ... ok
test_explanation_and_verdict_stay_in_separate_fields ... ok
test_explicit_public_or_shared_access_is_normal ... ok
test_missing_policy_does_not_establish_bola ... ok
test_not_found_for_other_account_is_normal ... ok
test_owner_field_missing_is_hold ... ok
test_owner_non_200_is_hold ... ok
test_owner_side_error_is_hold ... ok
test_policy_owned_by_someone_else_is_hold ... ok
test_policy_owner_differs_from_response_owner_is_hold ... ok
test_policy_without_owner_as_reader_is_hold ... ok
test_private_object_returned_to_other_account_is_bola ... ok
test_response_error_is_hold ... ok
test_shared_but_account_not_a_reader_is_bola ... ok
test_verdict_is_only_verdict_and_reason ... ok

----------------------------------------------------------------------
Ran 17 tests

OK
```

실제 경로 테스트도 함께 확인했다.

```
python -m unittest ap_eye.tests.test_evidence ap_eye.tests.test_configured_scan
```

```
Ran 35 tests

OK
```

## 테스트가 실제로 검사를 잡는지 (변이 확인)

테스트가 통과한다는 것만으로는 판정 코드의 각 검사가 검증됐다고 볼 수 없다. 그래서 `judge_read`의 검사를 하나씩 지우거나 약하게 바꾼 버전(변이)을 만들고, 테스트가 그것을 실패로 잡아내는지 확인했다. 원본 파일은 바꾸지 않고 메모리에서만 실행한다.

```
cd src
python -m ap_eye.tests.mutate_verdict
```

```
잡음    M1 응답 에러 검사 제거  (실패 2개)
잡음    M2 정책 소유자 비교 제거  (실패 1개)
잡음    M3 소유자가 허용 목록에 있어야 하는 조건 제거  (실패 1개)
잡음    M4 404를 차단으로 보지 않음  (실패 1개)
잡음    M5 응답 owner 비교 제거  (실패 2개)
잡음    M6 소유자 응답 status 검사 제거  (실패 1개)
잡음    M7 shared를 BOLA 대상에서 제외  (실패 1개)
못잡음  M8 공개·허용 조건 없이 정상 (원본과 동작 같음)  (실패 0개)
```

- **M1~M7은 모두 잡힌다.** 각 검사를 지우면 최소 한 테스트가 실패한다.
- **M8은 원본과 동작이 같아 원래 잡을 수 없다.** 아래 한계 2의 "끝 분기 도달 불가"를 확인해 준다.
- 처음 작성한 테스트(12건)로는 M1·M2·M3·M4·M6을 잡지 못했다. 에러 사례에 body를 None으로 줘서 다른 검사가 먼저 보류를 냈고, 404·정책 소유자·허용 목록·소유자 status 사례가 없었다. 테스트 입력을 고치고 4건을 추가해 지금 결과가 됐다.

## 확인된 점 / 한계 (코드 수정 없음)

판정이 틀린 사례는 발견하지 못했다. 다만 다음 세 가지를 기록한다. 1·2는 의도된 보수성·방어 코드라 수정하지 않는다. 3은 판정이 아니라 이유 문구의 문제다.

1. **owner 필드가 없으면 유출이어도 보류(사례 15).** 비공개 객체가 실제로 샜더라도 응답에 소유자 필드가 없으면 소유권을 확인할 수 없어 `BOLA`가 아니라 `보류`가 된다. 과소 단정 쪽의 선택이며, 이런 미탐을 줄이려면 소유 식별자 자동 발견이 필요한데 이는 범위 밖이다.
2. **마지막 `보류` 분기는 도달하지 않는다.** 정책 검증에서 visibility가 private/public/shared로 한정되므로, public은 정상으로, private/shared는 BOLA 또는 정상으로 모두 귀결된다. 변이 M8이 이를 확인한다. 방어용으로 남겨둔다.
3. **공유 객체의 BOLA 이유가 "비공개"로 표시된다(사례 6).** visibility가 shared인데 허용 목록에 없는 계정이 읽으면 판정은 BOLA로 맞지만, 이유가 "비공개 bob 소유 객체를 허용되지 않은 alice도 조회함"으로 나온다. private와 shared가 같은 문구를 쓰기 때문이다. 판정 근거를 화면·보고서에 보여줄 때 운영자가 공유 객체를 비공개로 오해할 수 있다. 코드 수정이 필요하므로 이슈 규칙에 따라 이 이슈에 먼저 적고, 고칠지는 별도 이슈로 정한다.

## LLM 설명과 판정의 분리 (완료조건 4)

- **판정 함수:** `judge_read`는 `(판정, 이유)` 두 값만 돌려주고 LLM 텍스트를 받거나 내지 않는다(`test_verdict_is_only_verdict_and_reason`).
- **실제 검사 결과:** Memos 검사 결과(`report.json`)에는 `engine: "deterministic evidence check; no LLM was invoked"`와 `execution.llm_used: false`가 기록되고, 각 판정 항목은 식별 정보(`api_id`·`api_key`·`path`·`record_id`)와 `verdict`·`reason`·`access_policy`·계정별 `evidence`로만 이뤄진다. 판정 기록에 LLM 설명 필드가 없다.
- **#95와 함께 실행해 확인:** #95(PR #109)가 develop에 머지되어, 실제 판정 결과와 실제 모델 연결부 결과를 `separate_fields`로 한 기록에 담아 확인했다(`test_explanation_and_verdict_stay_in_separate_fields`). 모델 대신 "BOLA로 보이는 대량 조회입니다"라는 설명을 돌려주게 해도, 설명은 `ai_explanation`에만 들어가고 `verdict` 필드는 요청 근거에 따른 판정(이 사례는 차단이라 `정상`)으로 남는다. LLM 결과에는 `verdict` 키가 없다. 이 테스트는 결과 형식이 바뀌는 PR #121 기준으로도 통과한다.
- **남은 확인:** 실제 저장소(DB)와 운영 화면에서 두 필드가 따로 저장·표시되는지는 통합(#99) 범위라 여기서 확인하지 않았다.

## 범위 밖

판정 규칙 새 설계, 탐지율 같은 성능 수치 주장, 여러 앱 대상 검증은 하지 않는다. 사례는 판정 분기를 모두 밟도록 만든 합성 입력이며 실제 앱 응답이 아니다. 이 문서는 현재 코드의 동작을 사례로 고정·기록한 것이다.
