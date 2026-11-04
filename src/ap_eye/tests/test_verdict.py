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
        # 응답 오류(해석 실패)는 접근 근거가 부족하므로 보류.
        # body는 정상으로 두어, 에러 검사가 없으면 BOLA가 나오는 입력으로 에러 검사만 검증한다.
        other = {**self.other, "error": "adapter_transport_error"}  # 실제 경로의 고정 코드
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
        # 소유자 계정 응답이 오류면 기준 응답을 못 세우므로 보류 (body는 정상으로 두어 에러 검사만 검증)
        owner = {**self.owner, "error": "adapter_timeout"}  # 실제 경로의 고정 코드
        verdict, _ = judge_read(2, owner, self.other, self.private)
        self.assertEqual(verdict, "보류")

    def test_policy_owned_by_someone_else_is_hold(self) -> None:
        # 정책의 소유자가 소유자 계정과 다르면 정책을 신뢰할 수 없어 보류.
        # bob을 허용 목록에 넣어, 다른 검사가 아니라 정책 소유자 비교만으로 보류가 나오게 한다.
        policy = {**self.private, "owner": "carol", "allowed_readers": ["carol", "bob"]}
        verdict, _ = judge_read(2, self.owner, self.other, policy)
        self.assertEqual(verdict, "보류")

    def test_policy_without_owner_as_reader_is_hold(self) -> None:
        # 허용 목록에 소유자 자신이 없으면 정책이 불완전하므로 보류
        policy = {**self.private, "allowed_readers": ["dave"]}
        verdict, _ = judge_read(2, self.owner, self.other, policy)
        self.assertEqual(verdict, "보류")

    def test_not_found_for_other_account_is_normal(self) -> None:
        # 다른 계정의 404도 403과 같이 차단으로 본다
        other = {"status": 404, "body": None}
        verdict, _ = judge_read(2, self.owner, other, self.private)
        self.assertEqual(verdict, "정상")

    def test_owner_non_200_is_hold(self) -> None:
        # 소유자 응답이 200이 아니면 body가 맞아도 기준 응답으로 쓰지 않는다
        owner = {**self.owner, "status": 500}
        verdict, _ = judge_read(2, owner, self.other, self.private)
        self.assertEqual(verdict, "보류")

    def test_verdict_is_only_verdict_and_reason(self) -> None:
        # LLM 설명과 섞이지 않게, 판정은 (판정, 이유) 두 값만 돌려준다 (#95 분리와 맞춤)
        result = judge_read(2, self.owner, self.other, self.private)
        self.assertEqual(len(result), 2)
        self.assertIn(result[0], {"정상", "보류", "BOLA"})
        self.assertIsInstance(result[1], str)

    def test_explanation_and_verdict_stay_in_separate_fields(self) -> None:
        # 완료조건 4: 실제 판정과 실제 LLM 연결부 결과를 한 기록에 담아도 서로 다른 필드에 남는다
        from ap_eye.model import analyze_anomaly, separate_fields

        class Explainer:  # 모델 대신 "BOLA"라는 말이 든 설명을 돌려준다. 그래도 판정이 되면 안 된다.
            name = "fake:explainer"

            def generate(self, system, user):
                return "BOLA로 보이는 대량 조회입니다"

        anomaly = {"api_id": "GET /api/memo/{id}", "alert": True,
                   "signals": {"many_objects": {"matched": True, "observed": {"distinct_ids": 20},
                                                "limits": {"distinct_ids_high": 6}}}}
        config = {"backend": "ollama", "model": "fake", "endpoint": "http://127.0.0.1:11434",
                  "timeout_seconds": 5, "data_scope": "summary"}
        explanation = analyze_anomaly(anomaly, backend=Explainer(), config=config)
        verdict, reason = judge_read(2, self.owner, {"status": 403, "body": None}, self.private)
        record = separate_fields(anomaly, explanation, {"verdict": verdict, "reason": reason})

        self.assertEqual(explanation["status"], "ok")
        self.assertNotIn("verdict", explanation)  # LLM 결과에는 판정 필드가 없다
        self.assertEqual(record["verdict"], {"verdict": "정상", "reason": reason})  # 판정은 요청 근거대로
        self.assertIn("BOLA", record["ai_explanation"]["explanation"])  # 설명이 BOLA라고 해도
        self.assertEqual(record["verdict"]["verdict"], "정상")  # 판정 필드는 바뀌지 않는다


class RecordedMemosReplayTests(unittest.TestCase):
    """실측: 10/06에 기록한 Memos 0.9.0 응답 36건을 실제 판정 경로로 재생해 정답과 대조한다."""

    def test_recorded_memos_responses_match_gold_per_request_and_per_memo(self) -> None:
        from ap_eye.tests.replay_memos_cases import replay

        rows = replay()
        self.assertEqual(len(rows), 36)
        for row in rows:
            with self.subTest(case=row["case_id"]):
                self.assertEqual(row["verdict"], row["gold"])
                self.assertEqual(row["judged_bola_objects"], row["expected_bola_objects"])


if __name__ == "__main__":
    unittest.main()
