"""실측 대조(#96): 10/06에 기록한 Memos 0.9.0 응답 36건을 실제 판정 경로로 재생해 정답과 비교한다.

판정 함수 단위 테스트(`test_verdict`)와 달리 `docs/dataset/validation-2026-10-06/cases.jsonl`과
`src/examples/memos-local.json`을 읽는다. 재생 방법은 `replay_memos_cases.py` 설명 참고.
"""

import unittest

from ap_eye.tests.replay_memos_cases import replay


class RecordedMemosReplayTests(unittest.TestCase):
    def test_recorded_memos_responses_match_gold_per_request_and_per_memo(self) -> None:
        rows = replay()
        self.assertEqual(len(rows), 36)
        for row in rows:
            with self.subTest(case=row["case_id"]):
                self.assertEqual(row["verdict"], row["gold"])
                self.assertEqual(row["judged_bola_objects"], row["expected_bola_objects"])


if __name__ == "__main__":
    unittest.main()
