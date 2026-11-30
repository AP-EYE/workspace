"""#281: self-endpoint identity and request-query owners with a reviewed owner_only policy.

Synthetic events in the shape of #214 DVAPI traffic: the token was issued outside the logs, the
requester learns its own username from GET /api/profile, and GET /api/getNote names the owner only in
its query. No raw token or body leaves the summary.
"""
import json
import unittest

from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import catalog, input_facts, prepare_input
from ap_eye.model.stage2_generation import generation_schema
from ap_eye.screening.ownership import Ownership, response_owners, self_identity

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
                    {"owners": {"GET /a": {"query": "u", "owner_only": "yes"}}}, {"selves": {"GET /me": {}}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Ownership(bad)

    def test_query_owner_needs_success_and_one_value(self):
        rule = Ownership(CONFIG).owner_rule("GET", "/api/getNote")
        self.assertEqual(response_owners(event("/api/getNote", query="username=bob"), rule), (["bob"], "ok"))
        self.assertEqual(response_owners(event("/api/getNote", query="username=a&username=b"), rule), ([], "no_owner"))
        self.assertEqual(response_owners(event("/api/getNote", query="username=bob", status=401), rule), ([], "no_success"))

    def test_self_identity_needs_credential_and_success(self):
        rule = Ownership(CONFIG).self_rule("GET", "/api/profile")
        body = {"user": {"username": "alice"}}
        self.assertEqual(self_identity(event("/api/profile", content=body), rule), (TOKEN, "alice"))
        self.assertIsNone(self_identity(event("/api/profile", content=body, actor=None), rule))
        self.assertIsNone(self_identity(event("/api/profile", content=body, status=401), rule))


class Stage2FactTests(unittest.TestCase):
    def test_foreign_owner_only_read_is_denied_and_offers_bola(self):
        summary = session("bob")
        self.assertNotIn("alice", json.dumps(summary))  # raw usernames stay out of the summary
        self.assertEqual(facts(summary), {"identity": "confirmed", "authorization": "denied", "access": "returned"})
        prepared = prepare_input({"status": "ok", "decision": "suspect"}, session=summary)
        self.assertEqual(generation_schema(catalog(prepared), input_facts(prepared))["properties"]["decision"]["enum"],
                         ["보류", "BOLA"])

    def test_own_note_is_allowed_and_never_offers_bola(self):
        summary = session("alice")
        self.assertEqual(facts(summary)["authorization"], "allowed")
        prepared = prepare_input({"status": "ok", "decision": "suspect"}, session=summary)
        self.assertNotIn("BOLA", generation_schema(catalog(prepared), input_facts(prepared))["properties"]["decision"]["enum"])

    def test_username_from_an_earlier_response_links_the_queried_object(self):
        # #214 #5: /api/user/{id} returned the username just before getNote?username= read it
        lookup = event("/api/user/bob", content={"user": {"username": "bob"}}, t="2026-11-25T21:13:30Z")
        note = event("/api/getNote", query="username=bob", anchor=True, t="2026-11-25T21:13:49Z")
        anchor = next(e for e in summarize_session([lookup, note], ownership=Ownership(CONFIG))["events"] if e.get("anchor"))
        self.assertEqual(anchor["from"], {"seq": 1, "field": "user.username"})

    def test_without_self_rule_or_policy_nothing_is_decided(self):
        self.assertNotIn("identity", facts(session("bob", profile=False)))
        no_policy = Ownership({"owners": {"GET /api/getNote": {"query": "username"}}, "selves": CONFIG["selves"]})
        self.assertNotIn("authorization", facts(session("bob", ownership=no_policy)))


if __name__ == "__main__":
    unittest.main()
