"""Critical counterexamples for the synthetic read-BOLA verdict."""

import unittest

from ap_eye.verdict import judge_read


class VerdictTests(unittest.TestCase):
    def setUp(self) -> None:
        self.owner = {"status": 200, "body": {"id": 2, "owner": "bob"}}
        self.other = {"status": 200, "body": {"id": 2, "owner": "bob"}}
        self.private = {"owner": "bob", "visibility": "private", "allowed_readers": ["bob"]}

    def test_private_object_returned_to_other_account_is_bola(self) -> None:
        self.assertEqual(judge_read(2, self.owner, self.other, self.private)[0], "BOLA")

    def test_missing_policy_does_not_establish_bola(self) -> None:
        self.assertEqual(judge_read(2, self.owner, self.other, None)[0], "보류")

    def test_different_returned_object_does_not_establish_bola(self) -> None:
        other = {"status": 200, "body": {"id": 5, "owner": "bob"}}
        self.assertEqual(judge_read(2, self.owner, other, self.private)[0], "보류")

    def test_different_owner_object_does_not_establish_normal(self) -> None:
        owner = {"status": 200, "body": {"id": 5, "owner": "bob"}}
        other = {"status": 403, "body": None}
        self.assertEqual(judge_read(2, owner, other, self.private)[0], "보류")

    def test_explicit_public_or_shared_access_is_normal(self) -> None:
        for visibility, readers in (("public", ["bob", "alice"]), ("shared", ["bob", "alice"])):
            with self.subTest(visibility=visibility):
                policy = {"owner": "bob", "visibility": visibility, "allowed_readers": readers}
                self.assertEqual(judge_read(2, self.owner, self.other, policy)[0], "정상")

    def test_denied_access_is_normal(self) -> None:
        other = {"status": 403, "body": None}
        self.assertEqual(judge_read(2, self.owner, other, self.private)[0], "정상")

    # --- #96 검증: 기존 6개에 없던 경계 사례 ---

    def test_response_error_is_hold(self) -> None:
        # 응답 오류(해석 실패)는 접근 근거가 부족하므로 보류
        other = {"status": 200, "body": None, "error": "parse failed"}
        verdict, _ = judge_read(2, self.owner, other, self.private)
        self.assertEqual(verdict, "보류")

    def test_owner_field_missing_is_hold(self) -> None:
        # 응답 객체에 소유자 필드가 없으면 소유권을 확인할 수 없어 보류(BOLA 단정 안 함)
        other = {"status": 200, "body": {"id": 2}}
        verdict, _ = judge_read(2, self.owner, other, self.private)
        self.assertEqual(verdict, "보류")

    def test_shared_but_account_not_a_reader_is_bola(self) -> None:
        # 공유 객체라도 허용 목록에 없는 계정이 읽으면 BOLA (정상 공유와 구분)
        policy = {"owner": "bob", "visibility": "shared", "allowed_readers": ["bob"]}
        verdict, _ = judge_read(2, self.owner, self.other, policy)
        self.assertEqual(verdict, "BOLA")

    def test_policy_owner_differs_from_response_owner_is_hold(self) -> None:
        # 정책의 소유자(bob)와 응답 객체의 소유자(carol)가 다르면 근거 불일치로 보류
        other = {"status": 200, "body": {"id": 2, "owner": "carol"}}
        verdict, _ = judge_read(2, self.owner, other, self.private)
        self.assertEqual(verdict, "보류")

    def test_owner_side_error_is_hold(self) -> None:
        # 소유자 계정 응답이 오류면 기준 응답을 못 세우므로 보류
        owner = {"status": 200, "body": None, "error": "timeout"}
        verdict, _ = judge_read(2, owner, self.other, self.private)
        self.assertEqual(verdict, "보류")

    def test_verdict_is_only_verdict_and_reason(self) -> None:
        # LLM 설명과 섞이지 않게, 판정은 (판정, 이유) 두 값만 돌려준다 (#95 분리와 맞춤)
        result = judge_read(2, self.owner, self.other, self.private)
        self.assertEqual(len(result), 2)
        self.assertIn(result[0], {"정상", "보류", "BOLA"})
        self.assertIsInstance(result[1], str)


if __name__ == "__main__":
    unittest.main()
