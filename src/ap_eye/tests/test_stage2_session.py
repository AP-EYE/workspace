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
from ap_eye.tests.test_collector_session import JOHN
from ap_eye.tests.test_session_summary import BudgetAndCompactionTests, VulnShopSummaryTests
from ap_eye.tests.test_stage2_connector import Backend, CONFIG, FIRST


def _session_hold_response() -> str:
    body = {
        "schema_version": "ap-eye.stage2-analysis/5",
        "basis": {
            "identity": {"state": "confirmed", "refs": ["ev:session:identity"]},
            "object": {"state": "confirmed", "refs": ["ev:session:object"]},
            "authorization": {"state": "unknown", "refs": []},
            "access": {"state": "returned", "refs": ["ev:session:access"]},
        },
        "evidence": [
            {"ref": "ev:session:identity", "reason": "로그인(seq 3)에서 A1(user.id=V3)로 확인됨"},
            {"ref": "ev:session:object", "reason": "정찰(seq 1) 목록에서 얻은 객체 V2를 anchor(seq 5)에서 조회함"},
            {"ref": "ev:session:access", "reason": "anchor(seq 5)가 200으로 owner=V5 객체를 반환함"},
        ],
        "decision": "보류",
        "reason": REASONS["hold"],
        "confidence": -1,
        "context": {
            "refs": [],
            "limitations": ["정찰(seq 1)→로그인(seq 3)→객체 V2 조회(seq 5) 흐름과 다른 소유자(owner=V5)는 확인되나 공개·공유 허용 여부를 판단할 독립 정책 근거가 없다."],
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
            "ev:session:relations": "observation",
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

    def test_no_login_and_no_body_omits_identity_and_access_refs(self):
        """PR #248 리뷰: 로그인 기록 없고 응답 본문도 미수집이면 identity·access 근거를 주지 않는다."""
        events = [{
            "time": "2026-11-22T01:15:00Z", "method": "GET", "path": "/api/users/3",
            "status": 200, "actor": JOHN, "basis": "token", "anchor": True,
            "response": {"logged": "skipped", "bytes": 120},
        }]
        prepared = prepare_session_input(FIRST, events=events)
        cat = catalog(prepared)
        self.assertIn("ev:session:flow", cat)
        self.assertIn("ev:session:object", cat)
        self.assertNotIn("ev:session:identity", cat)
        self.assertNotIn("ev:session:access", cat)

        # 모델이 없는 identity/access 근거를 인용해 확정하려 하면 검증에서 거절된다
        bad = analyze_stage2(prepared, config=CONFIG, backend=Backend(text=_session_hold_response()))
        self.assertEqual((bad["result"]["status"], bad["result"]["error_code"]), ("error", "unknown_stage2_reference"))

        # identity·access를 unknown으로 둔 보류 응답만 통과한다
        ok_body = {
            "schema_version": "ap-eye.stage2-analysis/5",
            "basis": {
                "identity": {"state": "unknown", "refs": []},
                "object": {"state": "confirmed", "refs": ["ev:session:object"]},
                "authorization": {"state": "unknown", "refs": []},
                "access": {"state": "unknown", "refs": []},
            },
            "evidence": [{"ref": "ev:session:object", "reason": "anchor(seq 1)가 객체 V1을 조회함"}],
            "decision": "보류",
            "reason": REASONS["hold"],
            "confidence": -1,
            "context": {
                "refs": [],
                "limitations": ["로그인 기록이 없어 요청자 신원이 미확인이고, 응답 본문이 수집되지 않아 반환 여부도 미확인이다."],
                "suggested_checks": ["로그인 이벤트와 응답 본문 수집 여부 확인"],
            },
        }
        good = analyze_stage2(prepared, config=CONFIG, backend=Backend(text=json.dumps(ok_body, ensure_ascii=False)))
        self.assertEqual(good["result"]["status"], "ok")
        self.assertEqual(good["result"]["analysis"]["basis"]["identity"]["state"], "unknown")
        self.assertEqual(good["result"]["analysis"]["basis"]["access"]["state"], "unknown")

    def test_blocked_403_provides_access_and_role_only_login_omits_identity(self):
        events = [
            {
                "time": "2026-11-22T01:10:00Z", "method": "POST", "path": "/api/auth/login",
                "status": 200, "basis": "login",
                "response": {"logged": "full", "content": {"token": JOHN, "role": "user"}},
            },
            {
                "time": "2026-11-22T01:11:00Z", "method": "GET", "path": "/api/users/3",
                "status": 403, "actor": JOHN, "basis": "token", "anchor": True,
                "response": {"logged": "full", "bytes": 21, "content": {"error": "Forbidden"}},
            },
        ]
        prepared = prepare_session_input(FIRST, events=events)
        cat = catalog(prepared)
        self.assertNotIn("ev:session:identity", cat)  # role만 있고 사용자 식별자가 없다
        self.assertEqual(cat["ev:session:access"], "access")  # 403 차단 근거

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
