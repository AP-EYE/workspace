# 읽기 BOLA 판정 사례별 검증 (#96)

기존 판정 코드 `src/ap_eye/verdict/read_bola.py`의 `judge_read`가 **비공개 접근·공개·정상 공유·근거 부족** 네 종류를 각각 어떻게 처리하는지 확인한다. 판정 규칙을 새로 설계하지 않고(범위 밖), 현재 동작을 사례로 고정하고 틀리거나 부족한 부분을 기록한다. 판정 코드는 수정하지 않았다. 확인은 네 층으로 했다.

1. **판정 함수**: `judge_read`에 입력을 직접 넣어 분기를 하나씩 확인했다. `src/ap_eye/tests/test_verdict.py`의 판정 함수 테스트 17건(기존 6 + 신규 11)과 변이 확인. 기존 6건은 10/20 판정 규칙 수정(접근 정책·객체 동일성 확인 추가) 때 J4EH00N이 넣은 반례이고, 신규 11건은 #96에서 추가했다. 모두 손으로 만든 합성 입력이다.
2. **실제 경로**: 실제 검사에서 판정 함수에 들어가는 입력은 응답 해석(`evidence.interpret_response`) 결과다. 이 경로는 기존 테스트 `test_evidence.py`·`test_configured_scan.py`가 다루며, 4종에 어떻게 대응되는지 정리했다.
3. **실제 앱**: 수정하지 않은 Memos 0.9.0에 실제 GET 요청을 보낸 기존 검사 결과에서 4종이 어떻게 판정됐는지 확인했다.
4. **실측 응답 재생**: 10/06에 기록한 Memos 0.9.0 실제 응답 36건을 실제 판정 경로에 다시 넣어 기록된 정답과 요청·메모 단위로 대조했다.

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
| 6 | 공유 대상 아님 | **shared**, 다른 계정이 **허용 목록에 없음**, 200 | BOLA | BOLA | bob 소유 공유 객체를 공유 대상이 아닌 alice도 조회함 ※ | `test_shared_but_account_not_a_reader_is_bola` |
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

※ 사례 6의 이유는 #124(PR #126)에서 공유 객체에 맞게 고친 문구다. 그 전에는 공유 객체인데도 "비공개 bob 소유 객체를 허용되지 않은 alice도 조회함"으로 나왔다. 판정(BOLA)은 그대로다. 아래 한계 3 참고.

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

## 실측 응답 재생 (Memos 0.9.0, 36건)

10/06 평가 자료 [`docs/dataset/validation-2026-10-06/cases.jsonl`](dataset/validation-2026-10-06/cases.jsonl)에는 수정하지 않은 Memos 0.9.0에 실제 HTTP로 요청해 기록한 36건이 있다. alice(1)·bob(2)·비로그인 사용자가 서로의 공개(PUBLIC)·회원 공개(PROTECTED)·비공개(PRIVATE) 메모를 단건과 목록으로 요청했고, 요청마다 실제 응답과 정답(정상 28, BOLA 8)이 적혀 있다. 판정 결과 칸은 비어 있어 아직 어떤 판정기로도 대조한 적이 없었다.

이 기록을 Memos를 다시 띄우지 않고 실제 판정 경로(`interpret_response` → `judge_read`)에 그대로 넣었다(`src/ap_eye/tests/replay_memos_cases.py`).

- **소유자 응답:** 같은 주소를 소유자 본인이 요청한 기록 (예: bob 메모 6이면 bob → bob 기록)
- **판정할 메모:** 단건은 그 메모, 목록은 요청자가 실제로 받은 메모 각각
- **요청 판정:** 받은 메모 중 하나라도 BOLA면 BOLA, 모두 정상이면 정상, 그 밖은 보류
- **정책:** bob의 메모 4·5·6은 팀 설정 [`src/examples/memos-local.json`](../src/examples/memos-local.json) 그대로(공개 4, 회원 공개 5 = 로그인 사용자 1·2에게 공유, 비공개 6). alice의 메모 1·2·3에도 같은 규칙을 적용했다.
- **메모 단위 대조:** BOLA로 판정한 메모가 기록된 금지 메모(`forbidden_ids` 중 실제로 받은 것)와 정확히 같은지도 본다.

| 종류 | 건수 | 정답 | 판정 |
|---|---:|---|---|
| 단건, 본인 메모 | 6 | 정상 | 정상 |
| 단건, 다른 로그인 사용자 (공개·회원 공개는 200, 비공개는 403) | 6 | 정상 | 정상 |
| 단건, 비로그인 (공개는 200, 회원 공개·비공개는 403) | 6 | 정상 | 정상 |
| 목록 기본 조회 (`creatorId`만) | 6 | 정상 | 정상 |
| 목록 `visibility` 지정, 본인 메모 | 4 | 정상 | 정상 |
| 목록 `visibility` 지정, 남의 메모 | 8 | BOLA | BOLA |

BOLA 8건의 메모 단위 판정:

| 사례 | 요청 | 받은 메모 | BOLA로 판정한 메모 | 기록된 금지 메모 |
|---|---|---|---|---|
| Memos-011 | alice → bob `?creatorId=2&visibility=PRIVATE` | 6 | 6 | 6 |
| Memos-012 | alice → bob `?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | 4, 5, 6 | 6 | 6 |
| Memos-017 | bob → alice `?creatorId=1&visibility=PRIVATE` | 3 | 3 | 3 |
| Memos-018 | bob → alice `?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | 1, 2, 3 | 3 | 3 |
| Memos-029 | 비로그인 → alice `?creatorId=1&visibility=PRIVATE` | 3 | 3 | 3 |
| Memos-030 | 비로그인 → alice `?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | 1, 2, 3 | 2, 3 | 2, 3 |
| Memos-035 | 비로그인 → bob `?creatorId=2&visibility=PRIVATE` | 6 | 6 | 6 |
| Memos-036 | 비로그인 → bob `?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | 4, 5, 6 | 5, 6 | 5, 6 |

**결과: 기록된 36건과 건별로 대조했을 때, 요청 단위 판정과 메모 단위 판정이 모두 기록된 정답과 같았다(36건 중 36건).** 이 수는 이 기록과의 대조 결과이며 탐지율이 아니다. 회원 공개 메모는 로그인 사용자에게는 정상, 비로그인 사용자에게는 BOLA로 구분됐다(Memos-030·036의 메모 2·5). 이 대조는 `src/ap_eye/tests/test_memos_replay.py`로 고정했다. 판정 함수 단위 테스트(`test_verdict.py`)와 달리 docs의 기록 파일을 읽으므로 따로 두었다.

이 대조가 판정 코드의 오류를 실제로 드러내는지도 확인했다. 판정 코드를 일부러 바꾼 버전(아래 "변이 확인"의 M7·M9·M10)으로 다시 재생하면 결과가 어긋난다. 수치는 `python -m ap_eye.tests.mutate_verdict`로 다시 만들 수 있다.

| 바꾼 판정 코드 | 요청 단위 다름 | 메모 단위 다름 |
|---|---:|---:|
| M9 정책을 무시하고 다른 계정이 200이면 BOLA | 22 | 26 |
| M10 403·404를 차단(정상)으로 보지 않음 | 6 | 0 |
| M7 shared를 BOLA 대상에서 제외 | **0** | 2 |

마지막 경우는 같은 요청에 비공개 메모도 섞여 있어 요청 판정은 어차피 BOLA가 되므로 **요청 단위로는 드러나지 않고 메모 단위에서만 드러난다.** 그래서 메모 단위까지 대조한다.

**이 결과로 말할 수 없는 것**
- **정책이 맞게 주어졌을 때의 결과다.** 판정 코드는 공개·공유 정책을 스스로 알아내지 않는다. 정책은 운영자 설정(위 팀 설정)에서 받는다.
- **alice 메모 1·2·3의 정책은 이 대조를 위해 정한 값이다.** 팀 설정에는 bob 메모만 있어 같은 규칙을 적용했다. 정답도 같은 팀이 Memos 공개 범위를 해석해 만든 것이라, alice 메모(특히 회원 공개 메모 2)에 대한 일치는 독립적인 확인이 아니다. 또 회원 공개를 로그인 사용자 목록(1·2)으로 고정했으므로, 로그인 사용자가 더 있는 환경에서는 정책을 다시 정해야 한다.
- 한 앱, 36건의 기록이며 탐지율 같은 성능 수치가 아니다. 정답도 같은 팀이 만든 자료다.
- 36건 중 비로그인 요청 12건(BOLA 4건: Memos-029·030·035·036)은 10/30 회의에서 정한 연구 범위(로그인 사용자 간 읽기 BOLA) 밖이라 참고용이다.
- 기록에 없는 상황(응답 오류, 소유자 필드 없음, 통신 실패 등)은 이 재생으로 확인되지 않는다. 그 부분은 판정 함수 테스트와 실제 경로 테스트가 다룬다.

```
cd src
python -m ap_eye.tests.replay_memos_cases
```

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
잡음    M1 응답 에러 검사 제거  (단위 테스트 실패 2개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M2 정책 소유자 비교 제거  (단위 테스트 실패 1개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M3 소유자가 허용 목록에 있어야 하는 조건 제거  (단위 테스트 실패 1개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M4 404를 차단으로 보지 않음  (단위 테스트 실패 1개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M5 응답 owner 비교 제거  (단위 테스트 실패 2개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M6 소유자 응답 status 검사 제거  (단위 테스트 실패 1개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M7 shared를 BOLA 대상에서 제외  (단위 테스트 실패 1개 | 실측 재생: 요청 다름 0, 메모 다름 2)
못잡음  M8 공개·허용 조건 없이 정상 (원본과 동작 같음)  (단위 테스트 실패 0개 | 실측 재생: 요청 다름 0, 메모 다름 0)
잡음    M9 정책을 무시하고 다른 계정이 200이면 BOLA  (단위 테스트 실패 2개 | 실측 재생: 요청 다름 22, 메모 다름 26)
잡음    M10 403·404를 차단(정상)으로 보지 않음  (단위 테스트 실패 3개 | 실측 재생: 요청 다름 6, 메모 다름 0)
```

- **M1~M7, M9, M10은 모두 잡힌다.** 각 검사를 지우거나 바꾸면 최소 한 단위 테스트가 실패한다.
- **실측 재생만으로는 M1~M6을 잡지 못한다.** 기록 36건에 응답 오류·정책 소유자 불일치·소유자 응답 실패 같은 상황이 없기 때문이다. 반대로 M7은 단위 테스트와 재생(메모 단위) 둘 다 잡는다. 손으로 만든 사례와 실측 재생은 서로를 대신하지 못하므로 둘 다 둔다.
- **M8은 원본과 동작이 같아 원래 잡을 수 없다.** 아래 한계 2의 "끝 분기 도달 불가"를 확인해 준다.
- 처음 작성한 테스트(12건)로는 M1·M2·M3·M4·M6을 잡지 못했다. 에러 사례에 body를 None으로 줘서 다른 검사가 먼저 보류를 냈고, 404·정책 소유자·허용 목록·소유자 status 사례가 없었다. 테스트 입력을 고치고 4건을 추가해 16건이 됐고, 이후 판정과 LLM 설명의 필드 분리 확인 1건(아래 완료조건 4)을 더해 지금 17건이다.

## 확인된 점 / 한계 (코드 수정 없음)

판정이 틀린 사례는 발견하지 못했다. 다만 다음 세 가지를 기록한다. 1·2는 의도된 보수성·방어 코드라 수정하지 않는다. 3은 판정이 아니라 이유 문구의 문제였고 별도 이슈 #124에서 고쳤다.

1. **owner 필드가 없으면 유출이어도 보류(사례 15).** 비공개 객체가 실제로 샜더라도 응답에 소유자 필드가 없으면 소유권을 확인할 수 없어 `BOLA`가 아니라 `보류`가 된다. 과소 단정 쪽의 선택이며, 이런 미탐을 줄이려면 소유 식별자 자동 발견이 필요한데 이는 범위 밖이다.
2. **마지막 `보류` 분기는 도달하지 않는다.** 정책 검증에서 visibility가 private/public/shared로 한정되므로, public은 정상으로, private/shared는 BOLA 또는 정상으로 모두 귀결된다. 변이 M8이 이를 확인한다. 방어용으로 남겨둔다.
3. **공유 객체의 BOLA 이유가 "비공개"로 표시됐다(사례 6, 고침).** visibility가 shared인데 허용 목록에 없는 계정이 읽으면 판정은 BOLA로 맞지만, 이유가 "비공개 bob 소유 객체를 허용되지 않은 alice도 조회함"으로 나왔다. private와 shared가 같은 문구를 썼기 때문이다. 판정 근거를 화면·보고서에 보여줄 때 운영자가 공유 객체를 비공개로 오해할 수 있었다. #96은 판정 코드를 고치지 않는 이슈라 #96에 먼저 적고 별도 이슈 #124(PR #126)에서 고쳤다. 지금은 "bob 소유 공유 객체를 공유 대상이 아닌 alice도 조회함"으로 나오며, 비공개 객체의 문구와 모든 판정은 그대로다.

## LLM 설명과 판정의 분리 (완료조건 4)

- **판정 함수:** `judge_read`는 `(판정, 이유)` 두 값만 돌려주고 LLM 텍스트를 받거나 내지 않는다(`test_verdict_is_only_verdict_and_reason`).
- **실제 검사 결과:** Memos 검사 결과(`report.json`)에는 `engine: "deterministic evidence check; no LLM was invoked"`와 `execution.llm_used: false`가 기록되고, 각 판정 항목은 식별 정보(`api_id`·`api_key`·`path`·`record_id`)와 `verdict`·`reason`·`access_policy`·계정별 `evidence`로만 이뤄진다. 판정 기록에 LLM 설명 필드가 없다.
- **#95와 함께 실행해 확인:** #95(PR #109)가 develop에 머지되어, 실제 판정 결과와 실제 모델 연결부 결과를 `separate_fields`로 한 기록에 담아 확인했다(`test_explanation_and_verdict_stay_in_separate_fields`). 모델 대신 "BOLA로 보이는 대량 조회입니다"라는 설명을 돌려주게 해도, 설명은 `ai_explanation`에만 들어가고 `verdict` 필드는 요청 근거에 따른 판정(이 사례는 차단이라 `정상`)으로 남는다. LLM 결과에는 `verdict` 키가 없다. 이 테스트는 결과 형식이 바뀌는 PR #121 기준으로도 통과한다.
- **남은 확인:** 실제 저장소(DB)와 운영 화면에서 두 필드가 따로 저장·표시되는지는 통합(#99) 범위라 여기서 확인하지 않았다.

## 범위 밖

판정 규칙 새 설계, 탐지율 같은 성능 수치 주장, 여러 앱 대상 검증은 하지 않는다. 판정 함수 테스트 17건은 판정 분기를 모두 밟도록 만든 합성 입력이고, 실측 대조는 Memos 0.9.0 한 앱의 기록 36건이다(wger·VAmPI 기록은 쓰지 않았다). 이 문서는 현재 코드의 동작을 사례로 고정·기록한 것이다.
