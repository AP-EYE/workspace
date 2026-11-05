"""Manual check (#96): do the verdict tests catch a broken `judge_read`?

Not a unit test. Each mutant removes or weakens one check in `judge_read`, then runs the
`test_verdict` unit tests against it in memory (the source file is not changed) and replays the
36 recorded Memos responses with it (``replay_memos_cases``), counting request-level and
memo-level differences from the gold labels. A mutant nothing catches means that check is
unverified. Run from ``src``:

    python -m ap_eye.tests.mutate_verdict

M8 behaves exactly like the original (the final 보류 branch is unreachable), so no test can
catch it; it is listed to show that, not as a gap.
"""

import inspect
import io
import unittest

import ap_eye.tests.test_verdict as tv
import ap_eye.verdict.read_bola as rb
from ap_eye.tests.replay_memos_cases import replay


def _replay_differences(judge) -> tuple[int, int]:
    rows = replay(judge=judge)
    requests = sum(row["verdict"] != row["gold"] for row in rows)
    memos = sum(row["judged_bola_objects"] != row["expected_bola_objects"] for row in rows)
    return requests, memos

MUTANTS = {
    "M1 응답 에러 검사 제거":
        ('    if owner.get("error") or other.get("error"):\n'
         '        return "보류", "요청 또는 응답 해석 실패로 접근 근거가 충분하지 않음"\n', ''),
    "M2 정책 소유자 비교 제거":
        ('if not policy or policy.get("owner") != owner_principal:', 'if not policy:'),
    "M3 소유자가 허용 목록에 있어야 하는 조건 제거":
        (' or owner_principal not in readers):', '):'),
    "M4 404를 차단으로 보지 않음":
        ('other["status"] in {403, 404}', 'other["status"] in {403}'),
    "M5 응답 owner 비교 제거":
        ('identifier(body.get("id")) == identifier(record_id)\n'
         '                    and identifier(body.get("owner")) == owner_principal',
         'identifier(body.get("id")) == identifier(record_id)'),
    "M6 소유자 응답 status 검사 제거":
        ('if owner["status"] != 200 or not matches(owner_body):', 'if not matches(owner_body):'),
    "M7 shared를 BOLA 대상에서 제외":
        ('if visibility in {"private", "shared"} and other_principal not in readers:',
         'if visibility == "private" and other_principal not in readers:'),
    "M8 공개·허용 조건 없이 정상 (원본과 동작 같음)":
        ('if visibility == "public" or other_principal in readers:', 'if True:'),
    "M9 정책을 무시하고 다른 계정이 200이면 BOLA":
        ('if visibility in {"private", "shared"} and other_principal not in readers:', 'if True:'),
    "M10 403·404를 차단(정상)으로 보지 않음":
        ('other["status"] in {403, 404}', 'other["status"] in set()'),
}


def main() -> None:
    source = inspect.getsource(rb.judge_read)
    original = tv.judge_read
    try:
        for name, (old, new) in MUTANTS.items():
            if old not in source:
                print(f"건너뜀  {name} (판정 코드가 바뀌어 패턴이 없음)")
                continue
            namespace = {"identifier": rb.identifier}
            exec(source.replace(old, new), namespace)
            tv.judge_read = namespace["judge_read"]
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(tv.VerdictTests)
            result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
            failed = len(result.failures) + len(result.errors)
            requests, memos = _replay_differences(namespace["judge_read"])
            caught = failed or requests or memos
            print(f"{'잡음  ' if caught else '못잡음'}  {name}  "
                  f"(단위 테스트 실패 {failed}개 | 실측 재생: 요청 다름 {requests}, 메모 다름 {memos})")
    finally:
        tv.judge_read = original


if __name__ == "__main__":
    main()
