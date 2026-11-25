"""세션 흐름 기반 2차 LLM 입력·프롬프트·검증(#216)을 확인한다."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ap_eye.collector.session import group_session
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import (
    INPUT_VERSION,
    SESSION_INPUT_VERSION,
    analyze_stage2,
    catalog,
    prepare_input,
    prepare_session_input,
    render_stage2_prompt,
    session_refs,
)
from ap_eye.model.stage2_generation import REASONS
from ap_eye.model.stage2_session import main
from ap_eye.screening.stage2 import handoff_stage2
from ap_eye.tests.test_session_summary import BudgetAndCompactionTests, VulnShopSummaryTests
from ap_eye.tests.test_stage2_connector import Backend, CONFIG, FIRST


def _session_hold_response() -> str:
    body = {
        "schema_version": "ap-eye.stage2-analysis/4",
        "basis": {
            "identity": {"state": "confirmed", "refs": ["ev:session:identity"]},
            "object": {"state": "confirmed", "refs": ["ev:session:object"]},
            "authorization": {"state": "unknown", "refs": []},
            "access": {"state": "returned", "refs": ["ev:session:access"]},
        },
        "evidence": [
            {"ref": "ev:session:identity", "reason": "로그인(seq 3)에서 A1(user.id=2)로 확인됨"},
            {"ref": "ev:session:object", "reason": "정찰(seq 1) 목록에서 얻은 객체 3을 anchor(seq 5)에서 조회함"},
            {"ref": "ev:session:access", "reason": "anchor(seq 5)가 200으로 owner=jane 객체를 반환함"},
        ],
        "decision": "보류",
        "reason": REASONS["hold"],
        "confidence": -1,
        "context": {
            "refs": [],
            "limitations": ["정찰(seq 1)→로그인(seq 3)→객체 3 조회(seq 5) 흐름과 타인 소유(owner=jane)는 확인되나 공개·공유 허용 여부를 판단할 독립 정책 근거가 없다."],
            "suggested_checks": ["GET /api/users/{id} 정책이 소유자 전용인지 확인"],
        },
    }
    return json.dumps(body, ensure_ascii=False)


class Stage2SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        VulnShopSummaryTests.setUpClass()
        cls.events = VulnShopSummaryTests.events
        cls.summary = summarize_session(cls.events)

    def test_session_input_version_and_catalog_refs(self):
        prepared = prepare_input(FIRST, session=self.summary)
        self.assertEqual(prepared["schema_version"], SESSION_INPUT_VERSION)
        self.assertEqual(session_refs(self.summary), {
            "ev:session:flow": "observation",
            "ev:session:identity": "identity",
            "ev:session:object": "object",
            "ev:session:access": "access",
        })
        cat = catalog(prepared)
        self.assertEqual(cat["ev:observation:1"], "observation")
        self.assertEqual(cat["ev:session:flow"], "observation")
        self.assertEqual(cat["ev:session:identity"], "identity")
        self.assertEqual(cat["ev:session:object"], "object")
        self.assertEqual(cat["ev:session:access"], "access")
        self.assertNotIn("authorization", cat.values())

        # 세션 없이 호출하면 기존 /1 출력 모양을 그대로 유지한다
        plain = prepare_input(FIRST)
        self.assertEqual(plain["schema_version"], INPUT_VERSION)
        self.assertNotIn("session", plain)

    def test_500_plus_events_stay_within_32kb_in_stage2_input(self):
        big_events = BudgetAndCompactionTests()._big_session()
        self.assertGreater(len(big_events), 500)
        prepared = prepare_session_input(FIRST, events=big_events)
        size = len(json.dumps(prepared, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(size, 32768)
        self.assertEqual(prepared["schema_version"], SESSION_INPUT_VERSION)

    def test_prompt_contains_flow_terms_and_session_json(self):
        prepared = prepare_session_input(FIRST, events=self.events)
        system, user = render_stage2_prompt(prepared)
        for keyword in ("정찰", "인증", "객체 조회", "응답"):
            self.assertIn(keyword, system)
        user_payload = json.loads(user)
        self.assertEqual(user_payload["input"]["session"], prepared["session"])

    def test_analyze_and_handoff_accept_session_refs(self):
        backend = Backend(text=_session_hold_response())
        out = handoff_stage2(FIRST, analysis_id="req-anchor", session_events=self.events, config=CONFIG, backend=backend)
        self.assertEqual(out["model_calls"], 1)
        self.assertEqual(out["ai_explanation"]["status"], "ok")
        self.assertEqual(out["judgment"]["verdict"], "보류")
        self.assertEqual(out["judgment"]["evidence_refs"],
                         ["ev:session:identity", "ev:session:object", "ev:session:access"])

    def test_tampered_session_schema_version_fails_without_model_call(self):
        prepared = prepare_session_input(FIRST, events=self.events)
        prepared["session"]["schema_version"] = "ap-eye.session-summary/999"
        backend = Backend()
        run = analyze_stage2(prepared, config=CONFIG, backend=backend)
        self.assertEqual(run["model_calls"], 0)
        self.assertEqual(run["result"]["status"], "error")
        self.assertEqual(run["result"]["error_code"], "invalid_input")

        mismatch = prepare_input(FIRST)
        mismatch["session"] = self.summary  # /1에 session을 몰래 끼워 넣은 경우
        run2 = analyze_stage2(mismatch, config=CONFIG, backend=backend)
        self.assertEqual((run2["model_calls"], run2["result"]["error_code"]), (0, "invalid_input"))

    def test_cli_dry_run_and_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            first_path = Path(tmp) / "first.json"
            first_path.write_text(json.dumps(FIRST), encoding="utf-8")
            buf = io.StringIO()
            with patch("ap_eye.model.stage2_session.es_search", return_value=VulnShopSummaryTests.es), \
                 patch("sys.stdout", buf):
                code = main(["anchor", "--first-stage", str(first_path), "--dry-run"])
            self.assertEqual(code, 0)
            dry = json.loads(buf.getvalue())
            self.assertLessEqual(dry["input_bytes"], 32768)
            self.assertEqual(dry["schema_version"], SESSION_INPUT_VERSION)
            self.assertIn("정찰", dry["system"])

        buf2 = io.StringIO()
        with patch("ap_eye.model.stage2_session.es_search", return_value=VulnShopSummaryTests.es), \
             patch("ap_eye.model.stage2_session.handoff_stage2",
                   return_value={"ai_explanation": {"status": "ok"}, "model_calls": 1}) as mock_handoff, \
             patch("sys.stdout", buf2):
            code = main(["anchor"])
        self.assertEqual(code, 0)
        self.assertEqual(len(mock_handoff.call_args.kwargs["session_events"]), 5)


if __name__ == "__main__":
    unittest.main()
