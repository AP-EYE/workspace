"""Manual check (#96): do the verdict tests catch a broken `judge_read`?

Not a unit test. Each mutant removes or weakens one check in `judge_read`, then runs
`test_verdict` against it in memory (the source file is not changed). A mutant the tests do
not catch means that check is unverified. Run from ``src``:

    python -m ap_eye.tests.mutate_verdict

M8 behaves exactly like the original (the final 보류 branch is unreachable), so no test can
catch it; it is listed to show that, not as a gap.
"""

import inspect
import io
import unittest

import ap_eye.tests.test_verdict as tv
import ap_eye.verdict.read_bola as rb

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
            print(f"{'잡음  ' if failed else '못잡음'}  {name}  (실패 {failed}개)")
    finally:
        tv.judge_read = original


if __name__ == "__main__":
    main()
