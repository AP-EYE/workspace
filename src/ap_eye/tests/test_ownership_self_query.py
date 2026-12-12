"""#281: self-endpoint identity and request-query owners with a reviewed owner_only policy.

Synthetic events in the shape of #214 DVAPI traffic: the token was issued outside the logs, the
requester learns its own username from GET /api/profile, and GET /api/getNote names the owner only in
its query. No raw token or body leaves the summary.
"""
import json
import unittest
from unittest.mock import patch

from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import (analyze_stage2, catalog, input_facts, local_authorization_evidence,
                                 prepare_input)
from ap_eye.model.stage2_generation import REASONS, generation_schema
from ap_eye.tests.test_stage2_connector import CONFIG as MODEL_CONFIG
from ap_eye.tests.test_stage2_issue271 import answer
from ap_eye.screening.ownership import Ownership, load_ownership_from_json, response_owners, self_identity

CONFIG = {"owners": {"GET /api/getNote": {"query": "username", "owner_only": True}},
          "selves": {"GET /api/profile": {"user": "/user/username"}}}
TOKEN = "hmac:token-a"


def event(path, *, query=None, status=200, content=None, anchor=False, actor=TOKEN, t="2026-11-25T21:13:21Z"):
    return {"time": t, "method": "GET", "path": path, "query": query, "status": status, "actor": actor,
            "basis": "token", "anchor": anchor,
            "response": {"logged": "full", "bytes": 69, "content": content or {"status": "success"}}}


def session(owner, *, ownership=Ownership(CONFIG), profile=True):
    events = ([event("/api/profile", content={"user": {"id": 7, "username": "alice"}})] if profile else [])
    events.append(event("/api/getNote", query=f"username={owner}", anchor=True, t="2026-11-25T21:13:49Z",
                        content={"note": "Private record", "status": "success"}))
    return summarize_session(events, ownership=ownership)


def facts(summary):
    return input_facts(prepare_input({"status": "ok", "decision": "suspect"}, session=summary))


class RuleTests(unittest.TestCase):
    def test_owner_rule_needs_exactly_one_source(self):
        for bad in ({"owners": {"GET /a": {}}}, {"owners": {"GET /a": {"owner": "/x", "query": "u"}}},
                    {"owners": {"GET /a": {"query": "u", "owner_only": "yes"}}}, {"selves": {"GET /me": {}}},
                    {"selves": {"GET /me": {"user": "/id", "query_absent": "yes"}}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Ownership(bad)

    def test_query_owner_needs_success_and_one_value(self):
        rule = Ownership(CONFIG).owner_rule("GET", "/api/getNote")
        self.assertEqual(response_owners(event("/api/getNote", query="username=bob"), rule), (["bob"], "ok"))
        self.assertEqual(response_owners(event("/api/getNote", query="username=a&username=b"), rule), ([], "no_owner"))
        self.assertEqual(response_owners(event("/api/getNote", query="username=bob", status=401), rule), ([], "no_success"))

    def test_validated_config_round_trips_for_local_mcp_child(self):
        ownership = Ownership(CONFIG)
        restored = load_ownership_from_json(json.dumps(ownership.to_dict()))
        self.assertEqual((restored.revision, restored.to_dict()), (ownership.revision, CONFIG))

        queryless = {"selves": {"GET /api/cart": {"user": "/user_id", "query_absent": True}}}
        restored_queryless = load_ownership_from_json(json.dumps(Ownership(queryless).to_dict()))
        self.assertEqual(restored_queryless.to_dict(), queryless)

    def test_self_identity_needs_credential_and_success(self):
        rule = Ownership(CONFIG).self_rule("GET", "/api/profile")
        body = {"user": {"username": "alice"}}
        self.assertEqual(self_identity(event("/api/profile", content=body), rule), (TOKEN, "alice"))
        self.assertIsNone(self_identity(event("/api/profile", content=body, actor=None), rule))
        self.assertIsNone(self_identity(event("/api/profile", content=body, status=401), rule))

    def test_query_absent_self_rule_rejects_selected_or_unrecorded_query(self):
        rule = Ownership({"selves": {"GET /api/cart": {"user": "/user_id", "query_absent": True}}}).self_rule(
            "GET", "/api/cart")
        body = {"user_id": 7, "items": []}
        self.assertEqual(self_identity(event("/api/cart", query="", content=body), rule), (TOKEN, "7"))
        self.assertIsNone(self_identity(event("/api/cart", query="user_id=8", content=body), rule))
        self.assertIsNone(self_identity(event("/api/cart", query=None, content=body), rule))


class Stage2FactTests(unittest.TestCase):
    def test_foreign_owner_only_read_is_denied_and_decided_bola(self):
        summary = session("bob")
        self.assertNotIn("alice", json.dumps(summary))  # raw usernames stay out of the summary
        # #312: owners read at the reviewed object location also confirm the object.
        self.assertEqual(facts(summary), {"identity": "confirmed", "authorization": "denied", "object": "confirmed",
                                          "access": "returned"})
        prepared = prepare_input({"status": "ok", "decision": "suspect"}, session=summary)
        self.assertEqual(generation_schema(catalog(prepared), input_facts(prepared))["properties"]["decision"]["enum"],
                         ["BOLA"])
        run = analyze_stage2(prepared, config=MODEL_CONFIG, backend=Replies())
        self.assertEqual((run["model_calls"], run["result"]["model"], run["result"]["analysis"]["decision"]),
                         (0, "log-facts", "BOLA"))
        self.assertEqual(run["result"]["analysis"]["reason"], REASONS["denied_returned"])
        self.assertEqual(local_authorization_evidence(summary), {
            "identity_state": "confirmed",
            "object_relation": "other",
            "authorization_expected": "denied",
            "access_result": "returned",
        })

    def test_queryless_cart_can_establish_causal_vulnshop_identity(self):
        config = {
            "owners": {"GET /api/users/{id}": {"owner": "/user/id", "owner_only": True}},
            "selves": {"GET /api/cart": {"user": "/user_id", "query_absent": True}},
        }
        cart = event("/api/cart", query="", content={"user_id": 1, "items": []})
        read = event("/api/users/2", anchor=True, t="2026-11-25T21:13:49Z",
                     content={"user": {"id": 2, "username": "other"}})
        summary = summarize_session([cart, read], ownership=Ownership(config))
        self.assertEqual(local_authorization_evidence(summary), {
            "identity_state": "confirmed",
            "object_relation": "other",
            "authorization_expected": "denied",
            "access_result": "returned",
        })
        # A selectable cart response is not requester identity and leaves the read unresolved.
        cart["query"] = "user_id=2"
        unresolved = summarize_session([cart, read], ownership=Ownership(config))
        self.assertEqual(local_authorization_evidence(unresolved)["identity_state"], "unknown")

    def test_local_evidence_requires_causal_sequences_and_explicit_review_source(self):
        summary = summarize_session([event("/api/profile", content={"user": {"username": "alice"}}),
                                     event("/api/getNote", query="username=bob", anchor=True,
                                           content={"note": "private"})],
                                    ownership=Ownership(CONFIG))
        self.assertEqual(local_authorization_evidence(summary)["authorization_expected"], "denied")
        broken_seq = json.loads(json.dumps(summary))
        anchor = next(item for item in broken_seq["events"] if item.get("anchor"))
        anchor.pop("seq")
        self.assertEqual(local_authorization_evidence(broken_seq)["identity_state"], "unknown")
        unreviewed = json.loads(json.dumps(summary))
        anchor = next(item for item in unreviewed["events"] if item.get("anchor"))
        anchor["resp"].pop("owner_source")
        self.assertEqual(local_authorization_evidence(unreviewed)["authorization_expected"], "unknown")

        future_identity = json.loads(json.dumps(summary))
        actor = next(iter(future_identity["actors"].values()))
        actor["login_seq"] = anchor["seq"] + 1
        self.assertEqual(local_authorization_evidence(future_identity)["identity_state"], "unknown")
        actor["login_seq"] = True
        self.assertEqual(local_authorization_evidence(future_identity)["identity_state"], "unknown")

    def test_foreign_query_with_error_or_empty_body_is_not_returned(self):
        # #282 review: an error envelope or empty list at 2xx is not evidence that bob's object came back
        for content in ({"status": "error", "message": "No such note"}, []):
            with self.subTest(content=str(content)):
                events = [event("/api/profile", content={"user": {"id": 7, "username": "alice"}}),
                          event("/api/getNote", query="username=bob", anchor=True, t="2026-11-25T21:13:49Z")]
                events[1]["response"]["content"] = content
                found = facts(summarize_session(events, ownership=Ownership(CONFIG)))
                self.assertNotIn("access", found)

    def test_query_owner_rule_still_honours_reviewed_public_exception(self):
        # #282 review: the query branch returned owner_status=ok before checking visibility/public
        config = {**CONFIG, "owners": {"GET /api/getNote": {"query": "username", "owner_only": True,
                                                             "visibility": "/visibility", "public": ["PUBLIC"]}}}
        events = [event("/api/profile", content={"user": {"id": 7, "username": "alice"}}),
                  event("/api/getNote", query="username=bob", anchor=True, t="2026-11-25T21:13:49Z",
                        content={"owner": "bob", "visibility": "PUBLIC", "note": "Public note"})]
        self.assertNotIn("authorization", facts(summarize_session(events, ownership=Ownership(config))))
        events[1]["response"]["content"] = {"owner": "bob", "visibility": "PRIVATE", "note": "Private note"}
        self.assertEqual(facts(summarize_session(events, ownership=Ownership(config)))["authorization"], "denied")

    def test_own_note_is_allowed_and_never_offers_bola(self):
        summary = session("alice")
        self.assertEqual(facts(summary)["authorization"], "allowed")
        self.assertEqual(local_authorization_evidence(summary), {
            "identity_state": "confirmed",
            "object_relation": "self",
            "authorization_expected": "allowed",
            "access_result": "returned",
        })
        prepared = prepare_input({"status": "ok", "decision": "suspect"}, session=summary)
        self.assertNotIn("BOLA", generation_schema(catalog(prepared), input_facts(prepared))["properties"]["decision"]["enum"])
        run = analyze_stage2(prepared, config=MODEL_CONFIG, backend=Replies())  # #312: facts decide, no model call
        self.assertEqual((run["model_calls"], run["result"]["analysis"]["decision"]), (0, "정상"))

    def test_anonymous_block_is_recorded_without_inventing_identity_or_policy(self):
        summary = summarize_session([
            event("/api/getNote", query="username=bob", status=403, anchor=True, actor=None,
                  content={"status": "error"})
        ], ownership=Ownership(CONFIG))
        self.assertEqual(local_authorization_evidence(summary), {
            "identity_state": "anonymous",
            "object_relation": "unknown",
            "authorization_expected": "unknown",
            "access_result": "blocked",
        })

    def test_username_from_an_earlier_response_links_the_queried_object(self):
        # #214 #5: /api/user/{id} returned the username just before getNote?username= read it
        lookup = event("/api/user/bob", content={"user": {"username": "bob"}}, t="2026-11-25T21:13:30Z")
        note = event("/api/getNote", query="username=bob", anchor=True, t="2026-11-25T21:13:49Z")
        anchor = next(e for e in summarize_session([lookup, note], ownership=Ownership(CONFIG))["events"] if e.get("anchor"))
        self.assertEqual(anchor["from"], {"seq": 1, "field": "user.username"})

    def list_facts(self, owners):
        # #282 review: a reviewed owner_only list mixing the requester's and another user's objects
        config = {"owners": {"GET /api/notes": {"items": "/items", "owner": "/owner", "owner_only": True}},
                  "selves": CONFIG["selves"]}
        events = [event("/api/profile", content={"user": {"username": "alice"}}),
                  event("/api/notes", anchor=True, t="2026-11-25T21:13:49Z",
                        content={"items": [{"id": n, "owner": owner} for n, owner in enumerate(owners)]})]
        return facts(summarize_session(events, ownership=Ownership(config)))

    def test_list_with_any_foreign_object_is_denied_and_own_list_stays_undecided(self):
        self.assertEqual(self.list_facts(["alice", "bob"])["authorization"], "denied")
        self.assertNotIn("authorization", self.list_facts(["alice", "alice"]))

    def test_distinct_gateway_fingerprints_stay_distinct(self):
        # #282 review: gateway login user and response owner are both hmac fingerprints; they collapsed to "hmac"
        from ap_eye.collector.gateway import EVIDENCE_SCHEMA
        config = {"logins": {"POST /api/login": {"token": "/token", "user": "/user"}},
                  "owners": {"GET /api/doc": {"owner": "/owner", "owner_only": True}}}
        token, user_a, user_b = "hmac:0123456789abcdef", "hmac:aaaaaaaaaaaaaaaa", "hmac:bbbbbbbbbbbbbbbb"
        def evidence(login=None, owners=()):
            return {"schema": EVIDENCE_SCHEMA, "request": {"query_params": 0}, "response": {"objects": 1},
                    "owners": {"status": "ok" if owners else "not_configured", "ids": list(owners)}, "login": login}
        def doc(owner):
            login = {"time": "2026-11-25T21:13:20Z", "method": "POST", "path": "/api/login", "status": 200,
                     "basis": "login", "evidence": evidence({"token": token, "user": user_a})}
            read = {"time": "2026-11-25T21:13:49Z", "method": "GET", "path": "/api/doc", "status": 200, "actor": token,
                    "basis": "token", "anchor": True, "evidence": evidence(owners=[owner])}
            return summarize_session([login, read], ownership=Ownership(config))
        self.assertEqual(facts(doc(user_b))["authorization"], "denied")
        self.assertEqual(facts(doc(user_a))["authorization"], "allowed")
        self.assertNotIn("hmac:", json.dumps(doc(user_b)))

    def test_without_self_rule_or_policy_nothing_is_decided(self):
        self.assertNotIn("identity", facts(session("bob", profile=False)))
        no_policy = Ownership({"owners": {"GET /api/getNote": {"query": "username"}}, "selves": CONFIG["selves"]})
        self.assertNotIn("authorization", facts(session("bob", ownership=no_policy)))


class Replies:
    name = model = 'fake:test'

    def __init__(self, *texts):
        self.texts, self.calls = list(texts), []

    def generate(self, system, user):
        self.calls.append(system)
        return self.texts.pop(0)


class ConsistencyRetryTests(unittest.TestCase):
    """#1 under /8: the 4B cited the full BOLA basis but chose 보류."""

    def setUp(self):
        self.prepared = prepare_input({"status": "ok", "decision": "suspect"}, session=session("bob"))
        refs = {kind: [ref for ref, category in catalog(self.prepared).items() if category == kind]
                for kind in ("identity", "object", "authorization", "access")}
        states = {"identity": "confirmed", "object": "confirmed", "authorization": "denied", "access": "returned"}
        basis = {kind: {"state": state, "refs": refs[kind][:1]} for kind, state in states.items()}
        self.hold = answer(self.prepared, "보류", basis, REASONS["hold"])
        self.bola = answer(self.prepared, "BOLA", basis, REASONS["denied_returned"])

    def run_model(self, backend):
        # The model path only: since #312 the object fact completes the BOLA facts and skips the model, so these
        # retries use the pre-#312 facts (object left to the model).
        from ap_eye.model import stage2
        original = stage2.input_facts
        with patch("ap_eye.model.stage2.input_facts",
                   lambda prepared: {k: v for k, v in original(prepared).items() if k != "object"}):
            return analyze_stage2(self.prepared, config=MODEL_CONFIG, backend=backend)

    def test_inconsistent_hold_is_asked_once_more_with_a_note(self):
        backend = Replies(self.hold, self.bola)
        run = self.run_model(backend)
        self.assertEqual((run["model_calls"], run["result"]["analysis"]["decision"]), (2, "BOLA"))
        self.assertEqual([item["outcome"] for item in run["model_call_telemetry"]], ["retry", "accepted"])
        self.assertIn("BOLA 조합과 같은데 decision이 보류", backend.calls[1])

    def test_second_inconsistent_answer_is_an_error(self):
        run = self.run_model(Replies(self.hold, self.hold))
        self.assertEqual((run["model_calls"], run["result"]["status"], run["validation_error"]["path"]),
                         (2, "error", "$.decision"))

    def test_consistent_answer_is_not_retried(self):
        self.assertEqual(self.run_model(Replies(self.bola))["model_calls"], 1)


if __name__ == "__main__":
    unittest.main()


class DerivedGatewayEvidenceTests(unittest.TestCase):
    """The integrated gateway drops the body (logged=derived) but keeps owners read from the complete body."""

    def resp(self, config, owners, path='/api/users/2', query=None):
        from ap_eye.model.stage2 import _session_anchor
        from ap_eye.screening.ownership import EVIDENCE_SCHEMA
        anchor = {"time": "2026-12-04T00:00:00Z", "method": "GET", "path": path, "query": query, "status": 200,
                  "actor": TOKEN, "basis": "token", "anchor": True,
                  "response": {"logged": "derived", "bytes": 308},
                  "evidence": {"schema": EVIDENCE_SCHEMA, "owners": {"ids": owners, "status": "ok" if owners else "no_owner"}}}
        return _session_anchor(summarize_session([anchor], ownership=Ownership(config)))['resp']

    def test_owner_from_body_counts_as_returned_content(self):
        config = {"owners": {"GET /api/users/{id}": {"owner": "/user/id", "owner_only": True}}}
        self.assertEqual(self.resp(config, ["hmac:v5"]).get('content'), 'present')
        self.assertNotIn('content', self.resp(config, []))

    def test_query_owner_does_not_prove_content(self):
        self.assertNotIn('content', self.resp(CONFIG, [], path='/api/getNote', query='username=bob'))
