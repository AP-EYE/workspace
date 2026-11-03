# 읽기 BOLA 판정 사례별 검증 (#96)

기존 판정 코드 `src/ap_eye/verdict/read_bola.py`의 `judge_read`가 **비공개 접근·공개·정상 공유·근거 부족** 네 종류를 각각 어떻게 처리하는지 확인한다. 판정 규칙을 새로 설계하지 않고(범위 밖), 현재 동작을 사례로 고정하고 틀리거나 부족한 부분을 기록한다. 사례는 `src/ap_eye/tests/test_verdict.py`에 테스트로 고정했다(기존 6건 + 신규 6건).

## 판정 입력

`judge_read(record_id, owner, other, policy)` — 같은 객체를 **소유자 계정**과 **다른 계정**으로 조회한 두 응답과, 독립적으로 받은 **접근 정책**을 대조한다.

- `owner` / `other`: `{status, body, error}` (body는 `{id, owner}` 형태 또는 None)
- `policy`: `{owner, visibility("private"|"public"|"shared"), allowed_readers: [계정...]}`
- 반환: `(판정, 이유)` — 판정은 `정상` / `보류` / `BOLA`. **LLM 설명은 섞지 않는다**(아래 참조).
- 기본 계정 이름: 소유자 `bob`, 다른 계정 `alice`.

## 사례별 검증 표

| # | 분류 | 입력(두 계정 응답 + 정책) | 기대 | 실제 | 이유 | 테스트 |
|---|---|---|---|---|---|---|
| 1 | 비공개 접근(차단) | private, 소유자 200, **다른 계정 403/404** | 정상 | 정상 | 소유자는 조회·타 계정은 차단됨 | `test_denied_access_is_normal` |
| 2 | 비공개 접근(유출) | private, 소유자 200, **다른 계정 200**(허용목록에 없음) | BOLA | BOLA | 비공개 객체를 허용 안 된 계정이 조회 | `test_private_object_returned_to_other_account_is_bola` |
| 3 | 공개 | **public**, 두 계정 200 | 정상 | 정상 | 공개 정책이 조회를 허용 | `test_explicit_public_or_shared_access_is_normal` |
| 4 | 정상 공유 | **shared**, 다른 계정이 **허용목록에 있음**, 200 | 정상 | 정상 | 공유 정책이 그 계정을 허용 | `test_explicit_public_or_shared_access_is_normal` |
| 5 | 근거 부족: 정책 없음 | policy=None | 보류 | 보류 | 소유·공개·공유 정책 미확인 | `test_missing_policy_does_not_establish_bola` |
| 6 | 근거 부족: 응답 오류 | 다른 계정 응답 `error` | 보류 | 보류 | 해석 실패로 접근 근거 부족 | `test_response_error_is_hold` |
| 7 | 근거 부족: 소유자 계정 오류 | 소유자 응답 `error` | 보류 | 보류 | 기준 응답을 세울 수 없음 | `test_owner_side_error_is_hold` |
| 8 | 근거 부족: 객체 불일치 | 다른 계정이 **다른 객체**(id 불일치) 반환 | 보류 | 보류 | 요청·정책과 응답이 불일치 | `test_different_returned_object_does_not_establish_bola` |
| 9 | 근거 부족: owner 필드 없음 | 다른 계정 body에 `owner` 없음 | 보류 | 보류 | 소유권을 확인할 수 없어 BOLA 단정 안 함 | `test_owner_field_missing_is_hold` |
| 10 | 근거 부족: 정책·응답 소유자 불일치 | 정책 owner=bob, 응답 owner=carol | 보류 | 보류 | 소유자 근거가 어긋남 | `test_policy_owner_differs_from_response_owner_is_hold` |
| 11 | 공유 대상 아님 | **shared**, 다른 계정이 **허용목록에 없음**, 200 | BOLA | BOLA | 공유 객체라도 허용 안 된 계정이 읽음(정상 공유와 구분) | `test_shared_but_account_not_a_reader_is_bola` |

→ **기대 = 실제가 모든 사례에서 일치.** 네 분류를 의도대로 처리하며, 특히 근거가 불완전하면 `정상`·`BOLA`로 단정하지 않고 **보류**로 남긴다.

## 실행 방법·결과

```
cd src
python -m unittest ap_eye.tests.test_verdict -v
```

```
test_denied_access_is_normal ... ok
test_different_owner_object_does_not_establish_normal ... ok
test_different_returned_object_does_not_establish_bola ... ok
test_explicit_public_or_shared_access_is_normal ... ok
test_missing_policy_does_not_establish_bola ... ok
test_owner_field_missing_is_hold ... ok
test_owner_side_error_is_hold ... ok
test_policy_owner_differs_from_response_owner_is_hold ... ok
test_private_object_returned_to_other_account_is_bola ... ok
test_response_error_is_hold ... ok
test_shared_but_account_not_a_reader_is_bola ... ok
test_verdict_is_only_verdict_and_reason ... ok

----------------------------------------------------------------------
Ran 12 tests in 0.001s

OK
```

기존 6개 + 신규 6개 = **12개 전부 통과.** 즉 위 표의 "실제 판정"이 코드 실행으로 재현된다. (전체 플랫폼 테스트도 271개 통과)

## 확인된 점 / 한계 (코드 수정 없음)

판정이 틀린 사례는 발견하지 못했다. 다만 다음 두 가지를 기록한다. 둘 다 버그가 아니라 **의도된 보수성·방어 코드**라 별도 수정 이슈는 만들지 않는다.

1. **owner 필드가 없으면 유출이어도 보류(사례 9).** 비공개 객체가 실제로 샜더라도 응답에 소유자 필드가 없으면 소유권을 확인할 수 없어 `BOLA`가 아니라 `보류`가 된다. 안전한(과소 단정) 선택이며, 미탐을 줄이려면 소유 식별자 자동 발견이 필요한데 이는 범위 밖(엔진/외부)이다.
2. **마지막 `보류` 분기는 사실상 도달 불가.** 정책 검증(visibility가 private/public/shared로 한정됨) 때문에 public→정상, private/shared→BOLA 또는 정상으로 모두 귀결되어, 끝의 기본 `보류`(응답과 정책 관계 확인 불가)에는 이르지 않는다. 방어용으로 남겨둔다.

## LLM 설명과 판정의 분리 (완료조건)

`judge_read`는 `(판정, 이유)` **두 값만** 돌려준다(테스트 `test_verdict_is_only_verdict_and_reason`). LLM의 의심 설명은 이 판정과 **다른 경로**(`ap_eye/model/analyze_anomaly`)에서 나오고, 한 레코드에 같이 둘 때는 `ap_eye/model/separate_fields`로 `anomaly` / `ai_explanation` / `verdict`를 **서로 다른 키**에 담는다(#95). 따라서 LLM 설명과 BOLA 판정이 한 결과 안에서 섞이지 않는다.

## 범위 밖

판정 규칙 새 설계, 탐지율 같은 성능 수치 주장, 여러 앱 대상 검증은 하지 않는다. 이 문서는 **현재 코드의 동작을 사례로 고정·기록**한 것이다.
