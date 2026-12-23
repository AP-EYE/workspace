"""#271: 대상 객체·반환/차단 근거를 2차 입력에 남기고, 익명 차단을 정상으로 판정한다.

#214 정답 6건에서 확인한 실패 형태를 합성 이벤트로 재현한다(토큰·본문 원문 없음).
"""
import json
import unittest
from unittest.mock import patch

from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.contract import Stage2ContractError, parse_stage2_analysis
from ap_eye.model.stage2 import analyze_stage2, catalog, input_facts, prepare_session_input, session_facts
from ap_eye.model.stage2_generation import REASONS, check_facts, generation_schema
from ap_eye.tests.test_stage2_connector import Backend, CONFIG, FIRST

TOKEN = "hmac:token-a"


DENIED = {"status": "error", "message": "Unauthorized"}


def note_event(*, status=200, actor=TOKEN, query="username=u9184d74399504d76899f", logged="full", size=69, content=None):
    response = {"logged": logged, "bytes": size}
    if content is not None:
        response["content"] = content
    return {"time": "2026-11-25T21:13:50Z", "method": "GET", "path": "/api/getNote", "query": query,
            "status": status, "actor": actor, "basis": "token" if actor else "ip", "anchor": True,
            "response": response}


def anchor(events):
    return next(item for item in summarize_session(events)["events"] if item.get("anchor"))


def answer(prepared, decision, basis, reason):
    refs = list(catalog(prepared))
    return json.dumps({
        "schema_version": "ap-eye.stage2-analysis/5",
        "evidence": [{"ref": ref, "reason": "합성 근거 설명"} for ref in refs],
        "basis": basis, "decision": decision, "reason": reason, "confidence": -1,
        "context": {"refs": [], "limitations": [] if decision != "보류" else ["근거 부족"], "suggested_checks": []},
    }, ensure_ascii=False)


ANONYMOUS_BLOCKED = {
    "identity": {"state": "anonymous", "refs": ["ev:session:identity"]},
    "object": {"state": "confirmed", "refs": ["ev:session:object"]},
    "authorization": {"state": "unknown", "refs": []},
    "access": {"state": "blocked", "refs": ["ev:session:access"]},
}


class ObjectAndAuthSummaryTests(unittest.TestCase):
    def test_user_referring_query_key_becomes_pseudonymous_object(self):
        item = anchor([note_event()])
        self.assertEqual(item["object"], "V1")
        self.assertNotIn("u9184", json.dumps(item))  # 원문 username은 남지 않는다

    def test_id_style_query_key_still_wins_and_unrelated_keys_are_ignored(self):
        self.assertEqual(anchor([note_event(query="sort=asc&page=2")]).get("object"), None)
        self.assertEqual(anchor([note_event(query="note_id=42&username=bob")])["object"], "V1")

    def test_auth_flag_records_presence_only(self):
        self.assertEqual(anchor([note_event()])["auth"], "present")
        self.assertEqual(anchor([note_event(actor=None)])["auth"], "none")


class AccessFactTests(unittest.TestCase):
    def facts(self, **kwargs):
        return session_facts(summarize_session([note_event(**kwargs)]))

    def test_2xx_with_fully_logged_body_is_returned(self):
        self.assertEqual(self.facts(content={"note": "PRIVATE-CONTENT"}), {"access": "returned"})
        self.assertEqual(self.facts(content=["PRIVATE-NOTE"]), {"access": "returned"})

    def test_2xx_without_body_record_stays_undecided(self):
        self.assertEqual(self.facts(logged="skipped"), {})
        self.assertEqual(self.facts(size=0), {})
        self.assertEqual(self.facts(size=0, logged="empty"), {})

    def test_2xx_empty_json_or_error_body_is_not_returned(self):
        # #274 리뷰: 직렬화 바이트가 있어도 빈 JSON·오류 봉투는 객체 반환 근거가 아니다
        for content in ([], {}, DENIED, {"status": "error", "message": "No such note"}):
            with self.subTest(content=str(content)):
                self.assertEqual(self.facts(size=2, content=content), {})
        self.assertEqual(self.facts(size=4), {})  # null 본문(content 없음)

    def test_401_without_content_is_blocked_and_anonymous_when_no_credentials(self):
        self.assertEqual(self.facts(status=401, actor=None, size=71, content=DENIED),
                         {"identity": "anonymous", "access": "blocked"})
        self.assertEqual(self.facts(status=403, content={"error": {"code": 403, "message": "Forbidden"}}),
                         {"access": "blocked"})
        self.assertEqual(self.facts(status=403, size=0), {"access": "blocked"})
        # #274 리뷰: 게이트웨이 body()가 본문 없을 때 만드는 실제 형식
        self.assertEqual(self.facts(status=403, actor=None, size=0, logged="empty"),
                         {"identity": "anonymous", "access": "blocked"})

    def test_403_whose_body_was_not_seen_whole_stays_undecided(self):
        # #274 리뷰: 요약 필드가 비었다고 본문 미반환을 확정하지 않는다
        for kwargs in ({"logged": "skipped", "size": 128}, {"content": {"note": "PRIVATE-CONTENT"}},
                       {"content": {"status": "error", "data": {"note": "PRIVATE-CONTENT"}}}, {"size": 71},
                       {"content": ["PRIVATE-NOTE"]}):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                self.assertEqual(self.facts(status=403, actor=None, **kwargs), {"identity": "anonymous"})

    def test_schema_pins_fact_states(self):
        prepared = prepare_session_input(FIRST, events=[note_event(status=401, actor=None, size=71, content=DENIED)])
        schema = generation_schema(catalog(prepared), input_facts(prepared))
        basis = schema["properties"]["basis"]["properties"]
        self.assertEqual([v["properties"]["state"]["const"] for v in basis["access"]["anyOf"]], ["blocked"])
        self.assertEqual([v["properties"]["state"]["const"] for v in basis["identity"]["anyOf"]], ["anonymous"])
        # 두 조건이 모두 로그 사실이면 남은 판단이 없으므로 정상만 허용한다
        self.assertEqual(schema["properties"]["decision"]["enum"], ["정상"])
        self.assertEqual(schema["properties"]["reason"]["enum"], [REASONS["anonymous_blocked"]])

    def test_without_facts_anonymous_is_never_offered_and_decisions_stay_hold(self):
        prepared = prepare_session_input(FIRST, events=[note_event()])
        schema = generation_schema(catalog(prepared))
        states = [v["properties"]["state"]["const"] for v in schema["properties"]["basis"]["properties"]["identity"]["anyOf"]]
        self.assertNotIn("anonymous", states)
        self.assertEqual(schema["properties"]["decision"]["enum"], ["보류"])  # authorization 근거 없음


class AnonymousBlockedDecisionTests(unittest.TestCase):
    def setUp(self):
        self.prepared = prepare_session_input(FIRST, events=[note_event(status=401, actor=None, size=71, content=DENIED)])

    def test_anonymous_blocked_is_normal_without_authorization_evidence(self):
        text = answer(self.prepared, "정상", ANONYMOUS_BLOCKED, REASONS["anonymous_blocked"])
        run = analyze_stage2(self.prepared, config=CONFIG, backend=Backend(text=text))
        self.assertEqual(run["result"]["status"], "ok")
        self.assertEqual(run["result"]["analysis"]["decision"], "정상")

    def test_fact_decision_skips_the_model(self):
        # #312: anonymous+blocked is decided by log facts alone; the backend is never called.
        stages = []
        run = analyze_stage2(self.prepared, config=CONFIG, backend=Backend(text="not json"), on_stage=stages.append)
        self.assertEqual(stages, ["rules"])
        self.assertEqual((run["model_calls"], run["result"]["status"], run["result"]["model"]), (0, "ok", "log-facts"))
        analysis = run["result"]["analysis"]
        self.assertEqual((analysis["decision"], analysis["reason"]), ("정상", REASONS["anonymous_blocked"]))
        self.assertEqual({kind: item["state"] for kind, item in analysis["basis"].items()},
                         {"identity": "anonymous", "object": "unknown", "authorization": "unknown", "access": "blocked"})

    def test_answer_contradicting_a_log_fact_is_rejected(self):
        basis = {**ANONYMOUS_BLOCKED, "access": {"state": "unknown", "refs": []}}
        text = answer(self.prepared, "보류", basis, REASONS["hold"])
        with patch("ap_eye.model.stage2.fact_analysis", return_value=None):  # model path guard (#271)
            run = analyze_stage2(self.prepared, config=CONFIG, backend=Backend(text=text))
        self.assertEqual((run["result"]["status"], run["result"]["error_code"]), ("error", "invalid_stage2_analysis"))

    def test_hold_is_rejected_when_facts_already_decide(self):
        # #214 #6: 4B가 anonymous+blocked를 쓰고도 보류를 골랐다
        text = answer(self.prepared, "보류", ANONYMOUS_BLOCKED, REASONS["hold"])
        with patch("ap_eye.model.stage2.fact_analysis", return_value=None):  # model path guard (#271)
            run = analyze_stage2(self.prepared, config=CONFIG, backend=Backend(text=text))
        self.assertEqual((run["result"]["status"], run["result"]["error_code"]), ("error", "invalid_stage2_analysis"))

    def test_anonymous_returned_is_not_normal(self):
        cat = catalog(self.prepared)
        basis = {**ANONYMOUS_BLOCKED, "access": {"state": "returned", "refs": ["ev:session:access"]}}
        with self.assertRaises(Stage2ContractError):
            parse_stage2_analysis(answer(self.prepared, "정상", basis, REASONS["anonymous_blocked"]), evidence_catalog=cat)

    def test_check_facts_passes_matching_answer(self):
        value = json.loads(answer(self.prepared, "정상", ANONYMOUS_BLOCKED, REASONS["anonymous_blocked"]))
        self.assertIs(check_facts(value, input_facts(self.prepared)), value)


if __name__ == "__main__":
    unittest.main()
