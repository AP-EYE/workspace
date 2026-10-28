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


if __name__ == "__main__":
    unittest.main()
