"""#235: owner field suggestions rank the real owner first and never print values."""
import contextlib
import io
import json
import os
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from ap_eye.collector.gateway import to_event
from ap_eye.inventory.traffic import normalize_path, spec_templates
from ap_eye.screening.owner_suggest import (MIN_ACTORS, MIN_COVERAGE, MIN_PER_ACTOR, draft, fixed_first,
                                            inferred_logins, main, rank, suggest, suggest_logins)
from ap_eye.screening.ownership import Ownership, pointer_value, response_owners

BASE = datetime(2026, 11, 25, tzinfo=timezone.utc)
LOGINS = {"logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}
USERS = {5: "hmac:alice-token", 6: "hmac:bob-token", 7: "hmac:carol-token"}


def line(t, method, path, *, token=None, body=None, status=200):
    """A raw gateway log record (what log.js writes, one JSON object per line)."""
    response = {"headers": {"content-type": "application/json"}, "body": {"bytes": 80, "logged": "full"}}
    if body is not None:
        response["body"]["content"] = body
    return {"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path,
            "status": status, "request": {"headers": {"authorization": token} if token else {}},
            "response": response}


def profile(user):  # VulnShop GET /api/users/:id
    return {"user": {"id": user, "email": f"user{user}@x.test", "role": "user", "workspaceId": 1}}


def vulnshop(logins=True):
    """Each user logs in and mostly reads their own profile; alice once reads bob's."""
    records, t = [], 0
    for user, token in USERS.items():
        if logins:
            records.append(line(t, "POST", "/api/auth/login",
                                body={"message": "ok", "token": token, "user": {"id": user}}))
        for _ in range(4):
            t += 1
            records.append(line(t, "GET", f"/api/users/{user}", token=token, body=profile(user)))
    records.append(line(t + 1, "GET", "/api/users/6", token=USERS[5], body=profile(6)))
    return records


def memos():
    """Memos GET /api/memo lists the requester's memos: {"data": [{id, creatorId, ...}]}."""
    records, memo = [], 100
    for t in range(4):
        for user, token in USERS.items():
            data = []
            for _ in range(2):
                memo += 1
                data.append({"id": memo, "creatorId": user, "visibility": "PRIVATE",
                             "workspaceId": 1, "createdTs": 1700000000 + memo})
            records.append(line(10 * t + user, "GET", "/api/memo", token=token, body={"data": data}))
    return records


def run(records, config=LOGINS):
    return {api["api_id"]: api for api in suggest([to_event(r) for r in records], ownership=config)}


def suggest_all(records, config=None):
    """Every candidate of the only API, not just the top ones."""
    with patch("ap_eye.screening.owner_suggest.TOP", 99):
        (api,) = suggest([to_event(r) for r in records], ownership=config)
    return api["candidates"]


class RankingTests(unittest.TestCase):
    def test_vulnshop_owner_is_first_with_login_match(self):
        api = run(vulnshop())["GET /api/users/{id}"]
        self.assertEqual(api["status"], "ok")
        first = api["candidates"][0]
        self.assertEqual(first["rule"], {"owner": "/user/id"})
        self.assertGreater(first["signals"]["login_match"], 0.9)  # 12 of 13 reads are the own profile
        self.assertIn("equals_path_id", first["notes"])  # a user object: the object ID is the owner

    def test_vulnshop_without_logins_still_ranks_owner_first(self):
        api = run(vulnshop(logins=False), config=None)["GET /api/users/{id}"]
        first = api["candidates"][0]
        self.assertEqual(first["rule"], {"owner": "/user/id"})
        self.assertEqual(first["signals"]["login_match"], -1)
        self.assertIn("no_login_link", first["notes"])
        # email follows every user just as well; only the ID shape puts it second
        self.assertEqual(api["candidates"][1]["rule"], {"owner": "/user/email"})

    def test_memos_list_owner_is_first(self):
        api = run(memos(), config=None)["GET /api/memo"]
        first, second = api["candidates"][:2]
        self.assertEqual(first["rule"], {"owner": "/creatorId", "items": "/data"})
        self.assertGreaterEqual(first["score"] - second["score"], 0.3)

    def test_values_that_change_every_item_are_not_distinct_owners(self):
        """Memo IDs and timestamps differ between requesters too, but only because they always differ."""
        api = run(memos(), config=None)["GET /api/memo"]
        ranked = {c["rule"]["owner"]: c for c in suggest_all(memos())}
        for unique in ("/id", "/createdTs"):
            self.assertLess(ranked[unique]["signals"]["distinctness"], 0.2)
            self.assertNotIn(unique, [c["rule"]["owner"] for c in api["candidates"]])

    def test_shared_workspace_field_is_flagged_and_not_first(self):
        api = run(memos(), config=None)["GET /api/memo"]
        rules = {c["rule"]["owner"]: c for c in api["candidates"]}
        self.assertNotEqual(api["candidates"][0]["rule"]["owner"], "/workspaceId")
        for shared in ("/workspaceId", "/visibility"):
            if shared in rules:
                self.assertIn("same_for_all_requesters", rules[shared]["notes"])
                self.assertEqual(rules[shared]["signals"]["distinctness"], 0)

    def test_own_workspace_per_user_needs_the_login_signal(self):
        """When every user has their own workspace, patterns alone cannot tell it from the owner;
        both stay on the list for a person, and the login match separates them."""
        def body(u):
            return {"user": {"id": u, "workspaceId": 50 + u}}
        records = [line(0, "POST", "/api/auth/login", body={"token": t, "user": {"id": u}}) for u, t in USERS.items()]
        records += [line(1 + i, "GET", f"/api/users/{u}", token=USERS[u], body=body(u)) for i in range(4) for u in USERS]
        blind = {c["rule"]["owner"]: c for c in run(records, config=None)["GET /api/users/{id}"]["candidates"]}
        self.assertEqual(blind["/user/id"]["score"], blind["/user/workspaceId"]["score"])
        self.assertIn("close_to_next", blind["/user/workspaceId"]["notes"])
        linked = run(records)["GET /api/users/{id}"]["candidates"]
        self.assertEqual(linked[0]["rule"], {"owner": "/user/id"})
        self.assertEqual(linked[1]["signals"]["login_match"], 0)

    def test_only_earlier_logins_link_a_requester(self):
        records = [r for r in vulnshop() if r["method"] == "GET"]
        late = [line(999, "POST", "/api/auth/login", body={"token": t, "user": {"id": u}}) for u, t in USERS.items()]
        first = run(records + late)["GET /api/users/{id}"]["candidates"][0]
        self.assertEqual(first["signals"]["login_match"], -1)


class DraftTests(unittest.TestCase):
    """#235: --draft writes only confident APIs as a configuration for a person to check, never overwriting."""

    def test_confident_apis_go_into_the_draft_and_the_rest_are_listed(self):
        records = vulnshop() + memos()
        with tempfile.TemporaryDirectory() as folder:
            log, out = os.path.join(folder, "access.log"), os.path.join(folder, "draft.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in records))
            config = os.path.join(folder, "logins.json")
            with open(config, "w", encoding="utf-8") as handle:
                json.dump(LOGINS, handle)
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(main([log, "--config", config, "--draft", out]), 0)
            with open(out, encoding="utf-8") as handle:
                written = json.load(handle)
            self.assertEqual(written["logins"], LOGINS["logins"])  # a complete configuration
            for api_id, rule in written["owners"].items():
                self.assertIn(api_id, ("GET /api/users/{id}", "GET /api/memo"))
            self.assertEqual(written["owners"].get("GET /api/memo"), {"owner": "/creatorId", "items": "/data"})
            self.assertIn("check before use", err.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([log, "--draft", out]), 2)  # an existing file is never overwritten
            with open(out, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), written)

    def test_low_confidence_and_ties_are_left_for_review(self):
        from ap_eye.screening.owner_suggest import draft
        results = [{"api_id": "GET /a", "status": "ok", "candidates": [{"rule": {"owner": "/x"}, "score": 0.9, "notes": []}]},
                   {"api_id": "GET /b", "status": "ok", "candidates": [{"rule": {"owner": "/y"}, "score": 0.85, "notes": ["close_to_next"]}]},
                   {"api_id": "GET /c", "status": "low_confidence", "candidates": [{"rule": {"owner": "/z"}, "score": 0.6, "notes": []}]},
                   {"api_id": "GET /d", "status": "insufficient_traffic", "candidates": []},
                   # PR #265 review: without a login link a per-user number can outscore the owner ID.
                   {"api_id": "GET /e", "status": "ok", "candidates": [{"rule": {"owner": "/card"}, "score": 0.9, "notes": ["no_login_link"]}]}]
        configuration, review = draft(results, events=None)  # the reasons alone, no log to check against
        self.assertEqual(configuration, {"owners": {"GET /a": {"owner": "/x"}}, "logins": {}})
        self.assertEqual([(r["api_id"], r["reason"]) for r in review],
                         [("GET /b", "close_to_next"), ("GET /c", "low_confidence"), ("GET /d", "insufficient_traffic"),
                          ("GET /e", "no_login_link")])

    def test_review_lines_show_the_top_candidates(self):
        """A person deciding a low-confidence API sees its top candidates (up to three) without reading the full output."""
        from ap_eye.screening.owner_suggest import draft
        results = [{"api_id": "GET /api/memo", "status": "low_confidence",
                    "candidates": [{"rule": {"owner": "/creatorId", "items": "/data"}, "score": 0.755, "notes": []},
                                   {"rule": {"owner": "/workspaceId", "items": "/data"}, "score": 0.391, "notes": []},
                                   {"rule": {"owner": "/id", "items": "/data"}, "score": 0.1, "notes": []}]}]
        _, review = draft(results, events=None)
        self.assertEqual(review[0]["candidates"], [{"rule": {"owner": "/creatorId", "items": "/data"}, "score": 0.755},
                                                   {"rule": {"owner": "/workspaceId", "items": "/data"}, "score": 0.391},
                                                   {"rule": {"owner": "/id", "items": "/data"}, "score": 0.1}])
        records = vulnshop()
        with tempfile.TemporaryDirectory() as folder:
            log, out = os.path.join(folder, "access.log"), os.path.join(folder, "draft.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in records[:3]))  # too little traffic
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                main([log, "--draft", out])
        # too little traffic and no spec: the path is counted, not named (#292 4th review)
        self.assertIn("hidden: 1 path(s), 2 read(s) without a spec template", err.getvalue())
        self.assertIn("1 with too little traffic, 0 with a segment equal to a user's name", err.getvalue())
        self.assertNotIn("review:", err.getvalue())

    def test_without_login_rules_the_review_lines_carry_the_candidates(self):
        """PR #265 review: main() prints the arrow and list-item pointers (/data[]/...) when candidates exist.
        The log has no login either, so none can be inferred (#309)."""
        with tempfile.TemporaryDirectory() as folder:
            log, out = os.path.join(folder, "access.log"), os.path.join(folder, "draft.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in vulnshop(logins=False) + memos()))
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(main([log, "--draft", out]), 0)  # no --config: no login link anywhere
            with open(out, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"owners": {}, "logins": {}})
        lines = err.getvalue().splitlines()
        self.assertIn("draft: 0 API(s) written to " + out + "; check before use", lines)
        self.assertIn("review: GET /api/memo (no_login_link) -> /data[]/creatorId 1.000, /data[]/workspaceId 0.600, "
                      "/data[]/visibility 0.500", lines)
        self.assertTrue(any(line.startswith("review: GET /api/users/{id} (no_login_link) -> /user/id ") for line in lines))


class CookieLoginTests(unittest.TestCase):
    """#233: Memos logs in with a session cookie; the login match (S3) now works there too."""

    def test_memos_cookie_login_gives_the_login_match(self):
        records, memo = [], 100
        for user in USERS:
            session = f"hmac:session-{user}"
            records.append({**line(user, "POST", "/api/auth/signin", body={"data": {"id": user}}),
                            "response": {"headers": {"content-type": "application/json",
                                                     "set-cookie": {"memos_session": session}},
                                         "body": {"bytes": 40, "logged": "full", "content": {"data": {"id": user}}}}})
        for t in range(4):
            for user in USERS:
                data = []
                for _ in range(2):
                    memo += 1
                    data.append({"id": memo, "creatorId": user, "visibility": "PRIVATE", "workspaceId": 1})
                read = line(10 + 10 * t + user, "GET", "/api/memo", body={"data": data})
                read["request"]["headers"] = {"cookie": {"memos_session": f"hmac:session-{user}"}}
                records.append(read)
        config = {"logins": {"POST /api/auth/signin": {"cookie": "memos_session", "user": "/data/id"}}}
        top = run(records, config)["GET /api/memo"]["candidates"][0]
        self.assertEqual(top["rule"], {"owner": "/creatorId", "items": "/data"})
        self.assertEqual(top["signals"]["login_match"], 1.0)
        self.assertNotIn("no_login_link", top["notes"])


class TrafficAndInputTests(unittest.TestCase):
    def test_reads_of_others_objects_are_low_confidence(self):
        """Like platform_demo/local_target.py: everyone reads bob's records, so no pattern fits an owner."""
        records = [line(10 * i + u, "GET", f"/api/records/{r}", token=USERS[u],
                        body={"id": r, "owner": "bob", "value": "synthetic-only"})
                   for i in range(2) for u in (5, 6) for r in (2, 3, 4)]
        api = run(records)["GET /api/records/{id}"]
        self.assertEqual(api["status"], "low_confidence")
        self.assertLess(api["candidates"][0]["score"], 0.8)

    def test_too_few_requesters_or_reads_is_not_suggested(self):
        """Without a spec such an API is counted, not named (#292 4th review); with one it shows as too little."""
        one = [line(t, "GET", "/api/users/5", token=USERS[5], body=profile(5)) for t in range(12)]
        few = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body=profile(u)) for t in range(3) for u in (5, 6)]
        for records, reads in ((one, 12), (few, 6)):  # one requester; 6 < 10 reads
            report = rank([to_event(r) for r in records], ownership=LOGINS)
            self.assertEqual(report, {"apis": [], "hidden": {"paths": 1, "reads": reads, "named_paths": 0}})
        templates = spec_templates([{"method": "GET", "path": "/api/users/{id}"}])
        api, = suggest([to_event(r) for r in one], ownership=LOGINS, templates=templates)
        self.assertEqual((api["api_id"], api["status"], api["actors"], api["reads"], api["candidates"]),
                         ("GET /api/users/{id}", "insufficient_traffic", 1, 12, []))

    def test_ignored_reads(self):
        records = vulnshop()
        noise = [line(500, "GET", "/api/users/5", body=profile(5)),  # anonymous
                 line(501, "GET", "/api/users/6", token=USERS[5], body={"error": "no"}, status=403),
                 line(502, "PUT", "/api/users/5", token=USERS[5], body=profile(5))]
        self.assertEqual(run(records + noise)["GET /api/users/{id}"]["reads"], 13)
        self.assertNotIn("PUT /api/users/{id}", run(records + noise))

    def test_masked_secrets_are_never_candidates(self):
        body = lambda u: {"user": {"id": u, "session": "hmac:0123456789abcdef", "apiKey": "***"}}
        records = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body=body(u)) for t in range(4) for u in USERS]
        owners = [c["rule"]["owner"] for c in run(records)["GET /api/users/{id}"]["candidates"]]
        self.assertEqual(owners, ["/user/id"])

    def test_output_has_no_values_and_no_null(self):
        result = suggest([to_event(r) for r in vulnshop() + memos()], ownership=LOGINS)
        text = json.dumps(result)
        for secret in ("alice-token", "user5@x.test", "1700000101", "PRIVATE"):
            self.assertNotIn(secret, text)
        self.assertNotIn("null", text)

    def test_personal_path_segments_become_id_in_the_api_name(self):
        """#292 review: without a spec template an e-mail in the path stayed in api_id (and in owners keys)."""
        paths = {5: "/api/users/user5@x.test", 6: "/api/users/user6%40x.test", 7: "/api/phones/010-1234-5678"}
        records = [line(t, "GET", paths[u], token=USERS[u], body=profile(u)) for t in range(6) for u in USERS]
        report = rank([to_event(r) for r in records], ownership=LOGINS)
        result = report["apis"]
        self.assertEqual([api["api_id"] for api in result], ["GET /api/users/{id}"])
        self.assertEqual(report["hidden"], {"paths": 1, "reads": 6, "named_paths": 0})  # the phone path: one requester
        text = json.dumps(result)
        for raw in ("user5", "user6", "x.test", "1234"):
            self.assertNotIn(raw, text)
        # Fixed segments and spec templates are kept as they are.
        fixed = [line(t, "GET", "/api/users/me", token=USERS[u], body=profile(u)) for t in range(4) for u in USERS]
        self.assertIn("GET /api/users/me", run(fixed))


class PathValueTests(unittest.TestCase):
    """#292 review: a username in a path (DVAPI /api/user/<name>) must not become an API name."""

    def test_segment_that_the_response_carries_becomes_id(self):
        names = {5: "alice", 6: "bob", 7: "carol"}
        records = [line(t, "GET", f"/api/user/{names[u]}", token=USERS[u], body={"user": {"username": names[u], "id": u}})
                   for t in range(4) for u in USERS]
        # a probe for a missing user gets no matching value back, but sits in the same place
        records.append(line(20, "GET", "/api/user/ghost_probe", token=USERS[5], body={"error": "not found"}))
        records += [line(30 + t, "GET", "/api/memo", token=USERS[u], body={"data": [{"creatorId": u}]})
                    for t in range(4) for u in USERS]
        result = suggest([to_event(r) for r in records], ownership=LOGINS)
        self.assertEqual([api["api_id"] for api in result], ["GET /api/memo", "GET /api/user/{id}"])
        text = json.dumps(result)
        for raw in ("alice", "bob", "carol", "ghost_probe"):
            self.assertNotIn(raw, text)
        # the probe's error body is another structure: left out of the API, by count only
        self.assertEqual(result[1]["hidden_paths"], 1)
        self.assertEqual(result[1]["reads"], 12)

    def test_fixed_part_next_to_numeric_ids_stays(self):
        records = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body=profile(u)) for t in range(4) for u in USERS]
        records += [line(40 + t, "GET", "/api/users/me", token=USERS[u], body=profile(u)) for t in range(4) for u in USERS]
        self.assertEqual(sorted(run(records)), ["GET /api/users/me", "GET /api/users/{id}"])


LOGIN_LINES = [line(-10 + i, "POST", "/api/auth/login", body={"token": token, "user": {"id": user}})
               for i, (user, token) in enumerate(USERS.items())]
NAMES = {5: "alice", 6: "bob", 7: "carol"}


def by_name(rounds, body):
    return [line(t, "GET", f"/api/users/{NAMES[u]}", token=USERS[u], body=body(u)) for t in range(rounds) for u in USERS]


def me(rounds, body=lambda u: {"account": {"ownerId": u, "plan": "free"}}):
    return [line(100 + t, "GET", "/api/users/me", token=USERS[u], body=body(u)) for t in range(rounds) for u in USERS]


class GroupingTests(unittest.TestCase):
    """#292 3rd review: one place in the path is not enough to be one API, and names must not show."""

    def results(self, records):
        events = [to_event(r) for r in records]
        results = suggest(events, ownership=LOGINS)
        return {api["api_id"]: api for api in results}, draft(results, LOGINS, events=events)

    def test_a_path_of_another_structure_is_not_folded_in(self):
        named = lambda u: {"user": {"username": NAMES[u], "id": u}}
        for rounds in (4, 1):  # /me as often as the names (folding lost every candidate) and less often (/user/id won)
            with self.subTest(me_rounds=rounds):
                apis, (configuration, review) = self.results(LOGIN_LINES + by_name(4, named) + me(rounds))
                self.assertEqual(list(apis), ["GET /api/users/{id}"])
                api = apis["GET /api/users/{id}"]
                self.assertEqual((api["reads"], api["hidden_paths"]), (12, 1))
                self.assertEqual(api["candidates"][0]["rule"], {"owner": "/user/id"})
                # the rule would still read /api/users/me, so it is not drafted as confident
                self.assertEqual(configuration["owners"], {})
                self.assertEqual([(r["api_id"], r["reason"], r["hidden_paths"]) for r in review],
                                 [("GET /api/users/{id}", "mixed_paths", 1)])
                text = json.dumps([apis, review])
                for raw in ("alice", "bob", "carol", "users/me"):
                    self.assertNotIn(raw, text)

    def test_names_the_response_does_not_carry_become_id(self):
        """Each name read mostly by its own user, the same structure, no name in the body.

        Only a guess joined the names into one API, so the candidate goes to a person (#292 4th review)."""
        apis, (configuration, review) = self.results(LOGIN_LINES + by_name(4, lambda u: {"user": {"id": u}}))
        self.assertEqual(list(apis), ["GET /api/users/{id}"])
        self.assertTrue(apis["GET /api/users/{id}"]["inferred"])
        self.assertEqual(configuration["owners"], {})
        self.assertEqual([(r["api_id"], r["reason"], r["candidates"][0]["rule"]) for r in review],
                         [("GET /api/users/{id}", "inferred_path", {"owner": "/user/id"})])
        for raw in ("alice", "bob", "carol"):
            self.assertNotIn(raw, json.dumps([apis, review]))

    def test_route_words_read_by_everyone_stay(self):
        """Same structure, but every requester reads both: fixed routes, not values."""
        body = lambda u: {"data": [{"id": 100 + u, "creatorId": u}]}
        records = [line(10 * t + u, "GET", path, token=USERS[u], body=body(u))
                   for t in range(4) for u in USERS for path in ("/api/memo", "/api/note")]
        apis, _ = self.results(records)
        self.assertEqual(sorted(apis), ["GET /api/memo", "GET /api/note"])

    def test_a_rule_that_also_reads_another_api_goes_to_review(self):
        numeric = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body=profile(u)) for t in range(4) for u in USERS]
        shared = me(4, lambda u: {"account": {"ownerId": 1, "plan": "free"}})  # shown, but no owner pattern
        _, (configuration, review) = self.results(LOGIN_LINES + numeric + shared)
        self.assertEqual(configuration["owners"], {})
        covers = {r["api_id"]: (r["reason"], r.get("covers")) for r in review}
        self.assertEqual(covers["GET /api/users/{id}"], ("covers_other_api", ["GET /api/users/me"]))
        # /api/users/me read too little to be named: the log check still finds the rule reads no owner there
        apis, (configuration, review) = self.results(LOGIN_LINES + numeric + me(1))
        self.assertEqual((list(apis), configuration["owners"]), (["GET /api/users/{id}"], {}))
        self.assertEqual([(r["api_id"], r["reason"], r["failed_paths"]) for r in review],
                         [("GET /api/users/{id}", "fails_on_paths", 1)])
        self.assertNotIn("users/me", json.dumps([apis, review]))
        # with its own confident rule, /api/users/me goes first and the wider rule is fine
        _, (configuration, review) = self.results(LOGIN_LINES + numeric + me(4))
        self.assertEqual(review, [])
        self.assertEqual(list(configuration["owners"].items()),
                         [("GET /api/users/me", {"owner": "/account/ownerId"}), ("GET /api/users/{id}", {"owner": "/user/id"})])


COMMON = {"success": "yes", "version": "v1", "plan": "free", "region": "kr"}


def suggest_and_draft(records, config=LOGINS):
    """What the dashboard gets: the ranked APIs, hidden paths, and the draft checked against the same log."""
    events = [to_event(r) for r in records]
    report = rank(events, ownership=config)
    configuration, review = draft(report["apis"], config, events=events)
    return report, configuration, review


def owner_results(configuration, records):
    """Each read's owner status when the draft is applied by the first stage's own code, by raw path.

    Every successful GET of a known requester with a kept body counts, a list body too: that is where the
    first stage compares the owner with the requester (mark_owners)."""
    ownership = Ownership(configuration)
    found: dict = {}
    for event in (to_event(r) for r in records):
        rule = ownership.owner_rule(event["method"], event["path"])
        body = (event.get("response") or {}).get("content")
        if (rule is None or event["method"] != "GET" or not 200 <= event["status"] <= 299 or body is None
                or not event.get("actor")):
            continue
        try:
            if rule.items and pointer_value(body, rule.items) == []:
                continue  # an empty list names no owner, right or wrong
        except LookupError:
            pass
        found.setdefault(event["path"], []).append(response_owners(event, rule)[1])
    return found


def foreign_reads(configuration, records):
    """Reads of a known requester that a draft rule applies to but that belong to another API (another
    observed path than its own): there a wrong owner would be compared with the requester."""
    ownership = Ownership(configuration)
    keys = list(configuration["owners"])
    out = []
    for event in (to_event(r) for r in records):
        if event["method"] != "GET" or not 200 <= event["status"] <= 299 or not event.get("actor"):
            continue
        hit = next((key for key, (_, pattern, _) in zip(keys, ownership.owners) if pattern.match(event["path"])), None)
        if hit is not None and normalize_path(event["path"], (), "GET") != hit.partition(" ")[2]:
            out.append((hit, event["path"]))
    return out


class FourthReviewTests(unittest.TestCase):
    """#292 4th review: a draft rule must read the owner on every path it applies to, and no name shows."""

    def test_paths_with_another_owner_field_are_not_drafted(self):
        """Names answering /id and /me answering /ownerId share four fields, so they looked like one API."""
        records = (LOGIN_LINES + by_name(4, lambda u: {**COMMON, "id": u})
                   + me(1, lambda u: {**COMMON, "ownerId": u}))
        report, configuration, review = suggest_and_draft(records)
        for path, statuses in owner_results(configuration, records).items():
            with self.subTest(path=path):
                self.assertGreaterEqual(statuses.count("ok"), 0.8 * len(statuses))
        self.assertNotIn({"owner": "/id"}, configuration["owners"].values())
        reasons = {r["api_id"]: r["reason"] for r in review}
        self.assertTrue(reasons, "the folded API goes to a person")
        text = json.dumps([report, configuration, review])
        for raw in ("alice", "bob", "carol"):
            self.assertNotIn(raw, text)

    def test_a_candidate_missing_on_some_paths_says_how_many(self):
        records = (LOGIN_LINES + by_name(4, lambda u: {**COMMON, "id": u})
                   + me(1, lambda u: {**COMMON, "ownerId": u}))
        report, _, review = suggest_and_draft(records)
        candidates = {c["rule"]["owner"]: c for api in report["apis"] for c in api["candidates"]}
        self.assertIn("missing_on_paths", candidates["/id"]["notes"])
        self.assertEqual(candidates["/id"]["missing_paths"], 1)  # /api/users/me
        self.assertEqual([(r["reason"], r["missing_paths"]) for r in review], [("missing_on_paths", 1)])

    def test_a_wide_rule_over_a_hidden_path_goes_to_review(self):
        """Self-review: hiding a low-traffic /me took it out of covers_other_api. /me answering another `id`
        reads a wrong owner, not none, so only the log check that the rule reads another API's path finds it."""
        numeric = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body={"id": u, "plan": "free"})
                   for t in range(4) for u in USERS]
        other = me(2, lambda u: {"id": 900 + u, "plan": "free"})
        records = LOGIN_LINES + numeric + other
        report, configuration, review = suggest_and_draft(records)
        self.assertEqual([a["api_id"] for a in report["apis"]], ["GET /api/users/{id}"])  # /me is hidden
        self.assertEqual(configuration["owners"], {})
        self.assertEqual([(r["reason"], r["covers"], r["covered_paths"]) for r in review],
                         [("covers_other_api", [], 1)])
        self.assertNotIn("users/me", json.dumps([report, review]))

    def test_a_name_the_log_shows_as_an_identity_never_shows(self):
        """Residual of the traffic bar: alice and bob each read /api/users/alice five times (it answers a numeric
        id only). Their login responses carry "username", so the segment is a user's name whatever the traffic."""
        named_logins = [line(-10 + i, "POST", "/api/auth/login",
                             body={"token": t, "user": {"id": u, "user_name": NAMES[u]}})
                        for i, (u, t) in enumerate(USERS.items())]
        reads = [line(50 + t, "GET", path, token=USERS[r], body={"id": 5, "plan": "free"})
                 for t in range(5) for r in (5, 6) for path in ("/api/users/alice", "/api/users/al%69ce")]
        memo = [line(80 + t, "GET", "/api/memo", token=USERS[u], body={"data": [{"creatorId": u}]})
                for t in range(4) for u in USERS]
        report, configuration, review = suggest_and_draft(named_logins + reads + memo)
        text = json.dumps([report, configuration, review])
        self.assertNotIn("alice", text)
        self.assertNotIn("al%69ce", text)
        self.assertEqual(report["hidden"], {"paths": 2, "reads": 20, "named_paths": 2})
        self.assertEqual([api["api_id"] for api in report["apis"]], ["GET /api/memo"])  # no user is called "memo"
        # Exact field names only: "alice" as a file name does not make the path a user's. Without an identity
        # in the log the reads still show: the documented residual.
        files = [line(90 + t, "GET", "/api/files", token=USERS[u], body={"data": [{"filename": "alice"}]})
                 for t in range(4) for u in USERS]
        plain, _, _ = suggest_and_draft(LOGIN_LINES + reads[::2] + memo + files)
        self.assertIn("GET /api/users/alice", [api["api_id"] for api in plain["apis"]])

    def test_an_anonymous_read_of_another_path_keeps_a_good_rule(self):
        """Self-review: one anonymous 200 on /api/users/me, read correctly, sent the rule to review."""
        records = vulnshop() + [line(900, "GET", "/api/users/me", body={"user": {"id": 5}})]
        _, configuration, review = suggest_and_draft(records)
        self.assertEqual(configuration["owners"], {"GET /api/users/{id}": {"owner": "/user/id"}})
        self.assertEqual(review, [])

    def test_list_bodies_are_checked_and_anonymous_reads_are_not(self):
        """Self-review: the gateway applies a rule to a JSON array body too. An anonymous read is never compared
        with a requester (mark_owners), so even 12 of them that read no owner keep a good rule, and so does
        one anonymous probe of another path (pre-push review)."""
        numeric = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body=profile(u)) for t in range(4) for u in USERS]
        listing = [line(100 + t, "GET", "/api/users/all", token=USERS[u], body=[profile(5), profile(6)])
                   for t in range(4) for u in USERS]
        _, configuration, review = suggest_and_draft(LOGIN_LINES + numeric + listing)
        self.assertEqual(configuration["owners"], {})
        self.assertEqual([(r["api_id"], r["reason"]) for r in review], [("GET /api/users/{id}", "fails_on_paths")])
        anonymous = [line(200 + t, "GET", "/api/users/guest", body={"account": {"ownerId": 0}}) for t in range(12)]
        probe = [line(300, "GET", "/api/users/health", body={"status": "up"})]
        for extra in (anonymous, probe):
            with self.subTest(path=extra[0]["path"]):
                _, configuration, review = suggest_and_draft(LOGIN_LINES + numeric + extra)
                self.assertEqual(configuration["owners"], {"GET /api/users/{id}": {"owner": "/user/id"}})
                self.assertEqual(review, [])

    def test_only_user_records_name_users(self):
        """Pre-push review: {"name": "api"} in a health check hid every API, a tag {"name": "memo"} hid
        /api/memo. A name counts only inside an object with a user field; /api itself is never a name; case
        and spaces do not matter."""
        noise = [line(400, "GET", "/health", token=USERS[5], body={"name": "api", "status": "up"}),
                 line(401, "GET", "/api/tags", token=USERS[5], body={"data": [{"name": "memo", "slug": "memo"}]}),
                 line(402, "GET", "/api/me", token=USERS[5], body={"user": {"login": " API "}})]  # a user called api
        report, configuration, _ = suggest_and_draft(vulnshop() + memos() + noise)
        self.assertEqual([api["api_id"] for api in report["apis"]], ["GET /api/memo", "GET /api/users/{id}"])
        self.assertIn("GET /api/memo", configuration["owners"])
        # ... but a user record names its user, whatever the case in the path
        alice = [line(500, "GET", "/api/me", token=USERS[5], body={"id": 5, "email": "a@x.test", "name": "alice"})]
        reads = [line(510 + t, "GET", "/api/users/Alice", token=USERS[r], body={"id": 5}) for t in range(5) for r in (5, 6)]
        report, _, _ = suggest_and_draft(LOGIN_LINES + alice + reads)
        self.assertNotIn("lice", json.dumps(report))
        self.assertEqual(report["hidden"]["named_paths"], 1)

    def test_names_read_by_one_requester_never_show(self):
        """One requester (an attacker sweeping names, or a single user) gives no sign that a segment is fixed."""
        sweep = [line(10 * t + i, "GET", f"/api/users/{name}", token=USERS[5], body={"id": 50 + i})
                 for t in range(4) for i, name in enumerate(("alice", "bob", "carol"))]
        single = [line(t, "GET", "/api/users/alice", token=USERS[5], body={"id": 5}) for t in range(12)]
        for label, records in (("sweep", sweep), ("single", single)):
            with self.subTest(label):
                report, configuration, review = suggest_and_draft(LOGIN_LINES + records)
                text = json.dumps([report, configuration, review])
                for raw in ("alice", "bob", "carol"):
                    self.assertNotIn(raw, text)
                self.assertEqual(report["hidden"]["reads"], len(records))
        # the command line prints nothing of them either
        with tempfile.TemporaryDirectory() as folder:
            log, out = os.path.join(folder, "access.log"), os.path.join(folder, "draft.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in LOGIN_LINES + sweep))
            printed, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(err):
                self.assertEqual(main([log, "--draft", out]), 0)
            with open(out, encoding="utf-8") as handle:
                written = handle.read()
        for raw in ("alice", "bob", "carol"):
            self.assertNotIn(raw, printed.getvalue() + err.getvalue() + written)


def payments(*, attacks: bool, linked_attacker: bool = False):
    """VulnBank-like GET /api/payments/{id}: `merchant_id` names the owner, `debug/looked_up_by/id` echoes the
    merchant who looked the payment up (#309). Users log in and read their own payments; attackers read
    other merchants' payments with one or two reads each, from tokens no login in the log issued (as in #289)."""
    records, t = [], 0
    users = {5: "hmac:alice-token", 6: "hmac:bob-token", 7: "hmac:carol-token", 8: "hmac:dave-token"}

    def payment(owner, looker):
        return {"id": 1000 + owner, "merchant_id": owner, "amount": 10,
                "debug": {"looked_up_by": {"id": looker, "name": f"m{looker}"}}}
    for user, token in users.items():
        records.append(line(t, "POST", "/api/auth/login", body={"message": "ok", "token": token, "user": {"id": user}}))
        for _ in range(4):
            t += 1
            records.append(line(t, "GET", f"/api/payments/{user}", token=token, body=payment(user, user)))
    if attacks:
        for attacker in range(20, 26):  # merchants 20..25 attack; victims 30.. never log in
            token = f"hmac:attacker-{attacker}"
            if linked_attacker:
                records.append(line(t, "POST", "/api/auth/login",
                                    body={"message": "ok", "token": token, "user": {"id": attacker}}))
            for victim in (30 + attacker, 40 + attacker):
                t += 1
                records.append(line(t, "GET", f"/api/payments/{victim}", token=token, body=payment(victim, attacker)))
    return records


class EchoTests(unittest.TestCase):
    """#309: a field echoing the requester's own ID must not be suggested as the owner."""
    API = "GET /api/payments/{id}"
    ECHO = {"owner": "/debug/looked_up_by/id"}

    def candidates(self, records):
        with patch("ap_eye.screening.owner_suggest.TOP", 99):
            return {c["rule"]["owner"]: c for c in run(records)[self.API]["candidates"]}

    def test_with_attacks_the_echo_is_marked_and_the_owner_comes_first(self):
        for linked in (False, True):
            api = run(payments(attacks=True, linked_attacker=linked))[self.API]
            ranked = self.candidates(payments(attacks=True, linked_attacker=linked))
            self.assertIn("echoes_requester", ranked["/debug/looked_up_by/id"]["notes"], linked)
            self.assertNotIn("echoes_requester", ranked["/merchant_id"]["notes"], linked)
            self.assertEqual(api["candidates"][0]["rule"], {"owner": "/merchant_id"}, linked)
            # the echo's login match stays perfect; only its place changes
            self.assertEqual(ranked["/debug/looked_up_by/id"]["signals"]["login_match"], 1.0)

    def test_an_echo_is_never_drafted(self):
        events = [to_event(r) for r in payments(attacks=True)]
        configuration, review = draft(suggest(events, ownership=LOGINS), LOGINS, events=events)
        self.assertNotEqual(configuration["owners"].get(self.API), self.ECHO)
        only_echo = [{"api_id": self.API, "status": "ok", "hidden_paths": 0, "inferred": False,
                      "candidates": [{"rule": self.ECHO, "score": 0.99, "notes": ["echoes_requester"], "missing_paths": 0}]}]
        configuration, review = draft(only_echo, LOGINS, events=None)
        self.assertNotIn(self.API, configuration["owners"])
        self.assertEqual(review[0]["reason"], "echoes_requester")

    def test_own_reads_only_cannot_tell_them_apart(self):
        """Documented limit: without a read of someone else's object the two fields never disagree, so they are
        one candidate (_same_value) shown at the shallower pointer, the echo listed beside it."""
        ranked = self.candidates(payments(attacks=False))
        self.assertNotIn("echoes_requester", ranked["/merchant_id"]["notes"])
        self.assertEqual(ranked["/merchant_id"]["same_value"], [{"owner": "/debug/looked_up_by/id"}])
        self.assertNotIn("/debug/looked_up_by/id", ranked)

    def test_one_victim_read_again_and_again_decides_nothing(self):
        records = payments(attacks=False)
        t = 100
        for _ in range(6):  # one attacker keeps reading the same victim: both fields keep their usual values
            t += 1
            records.append(line(t, "GET", "/api/payments/30", token="hmac:attacker-20",
                                body={"id": 1030, "merchant_id": 30, "amount": 10,
                                      "debug": {"looked_up_by": {"id": 20, "name": "m20"}}}))
        ranked = self.candidates(records)
        self.assertNotIn("echoes_requester", ranked["/debug/looked_up_by/id"]["notes"])

    def test_an_echo_at_the_top_is_compared_with_the_owner_inside_a_list(self):
        """#326 review: the requester's ID at the top of the response, the owner's inside a list. The two were
        never compared, so the echo was drafted (1.0) and every read of someone else's notes looked like one's own."""
        api_id, echo = "GET /api/notes/{id}", {"owner": "/requester/id"}
        for linked in (False, True):
            records = [{**record, "path": record["path"].replace("/payments/", "/notes/")}
                       for record in payments(attacks=True, linked_attacker=linked)]
            for record in records:
                body = record["response"]["body"].get("content")
                if record["method"] == "GET":
                    owner, looker = body["merchant_id"], body["debug"]["looked_up_by"]["id"]
                    record["response"]["body"]["content"] = {
                        "requester": {"id": looker}, "data": [{"id": owner * 10 + k, "owner_id": owner} for k in range(2)]}
            events = [to_event(r) for r in records]
            for config in (LOGINS, inferred_logins(events)):
                with self.subTest(linked=linked, config=config), patch("ap_eye.screening.owner_suggest.TOP", 99):
                    results = suggest(events, ownership=config)
                    ranked = {c["rule"]["owner"]: c for c in results[0]["candidates"]}
                    self.assertIn("echoes_requester", ranked["/requester/id"]["notes"])
                    self.assertNotIn("echoes_requester", ranked["/owner_id"]["notes"])
                    self.assertEqual(results[0]["candidates"][-1]["rule"], echo)
                    configuration, _ = draft(results, config, events=events)
                    self.assertNotEqual(configuration["owners"].get(api_id), echo)

    def test_items_of_one_response_count_as_one_disagreeing_read(self):
        """#326 review: three foreign editors in one response counted as three disagreeing reads, so /ownerId was
        called an echo and /edits[]/editorId went into the draft."""
        records, t = [], 0
        for user, token in USERS.items():
            records.append(line(t, "POST", "/api/auth/login", body={"token": token, "user": {"id": user}}))
            for k in range(4):
                t += 1
                records.append(line(t, "GET", f"/api/docs/{user * 10 + k}", token=token,
                                    body={"id": user * 10 + k, "ownerId": user, "edits": [{"editorId": user}]}))
        records.append(line(t + 1, "GET", "/api/docs/50", token=USERS[5], body={
            "id": 50, "ownerId": 5, "edits": [{"editorId": 6}, {"editorId": 7}, {"editorId": 6}]}))
        events = [to_event(r) for r in records]
        with patch("ap_eye.screening.owner_suggest.TOP", 99):
            results = suggest(events, ownership=LOGINS)
        ranked = {c["rule"]["owner"]: c for c in results[0]["candidates"]}
        self.assertNotIn("echoes_requester", ranked["/ownerId"]["notes"])
        configuration, _ = draft(results, LOGINS, events=events)
        self.assertEqual(configuration["owners"].get("GET /api/docs/{id}"), {"owner": "/ownerId"})

    def test_the_field_an_echo_was_told_apart_from_goes_to_review(self):
        """#326 review: one foreign editor in each of three responses looks just like VulnBank's echo (the owner keeps
        the requester, the other field does not). The log cannot tell which, so neither side is drafted."""
        records, t = [], 0
        for user, token in USERS.items():
            records.append(line(t, "POST", "/api/auth/login", body={"token": token, "user": {"id": user}}))
            for k in range(4):
                t += 1
                records.append(line(t, "GET", f"/api/docs/{user * 10 + k}", token=token,
                                    body={"id": user * 10 + k, "ownerId": user, "edits": [{"editorId": user}]}))
        for n, (user, other) in enumerate(((5, 6), (6, 7), (7, 5))):
            t += 1
            records.append(line(t, "GET", f"/api/docs/{90 + n}", token=USERS[user],
                                body={"id": 90 + n, "ownerId": user, "edits": [{"editorId": other}]}))
        for records, api_id, rival in ((records, "GET /api/docs/{id}", "/editorId"),
                                       (payments(attacks=True), self.API, "/merchant_id")):
            events = [to_event(r) for r in records]
            results = suggest(events, ownership=LOGINS)
            with self.subTest(api_id):
                self.assertEqual(results[0]["candidates"][0]["rule"]["owner"], rival)
                self.assertIn("against_echo", results[0]["candidates"][0]["notes"])
                configuration, review = draft(results, LOGINS, events=events)
                self.assertNotIn(api_id, configuration["owners"])
                (item,) = [item for item in review if item["api_id"] == api_id]
                self.assertEqual(item["reason"], "against_echo")
                self.assertEqual(item["echoes"], results[0]["echoes"])  # named for the person, even past TOP
                self.assertTrue(item["echoes"])

    def test_echo_detection_is_independent_of_json_field_order(self):
        records = [{**record, "path": record["path"].replace("/payments/", "/notes/")}
                   for record in payments(attacks=True, linked_attacker=True)]
        for record in records:
            body = record["response"]["body"].get("content")
            if record["method"] == "GET":
                owner, looker = body["merchant_id"], body["debug"]["looked_up_by"]["id"]
                record["response"]["body"]["content"] = {
                    "requester": {"id": looker}, "data": [{"id": owner * 10, "owner_id": owner}],
                }
        reversed_records = json.loads(json.dumps(records))
        for record in reversed_records:
            body = record["response"]["body"].get("content")
            if isinstance(body, dict):
                record["response"]["body"]["content"] = dict(reversed(list(body.items())))
        self.assertEqual(suggest_all(records, LOGINS), suggest_all(reversed_records, LOGINS))


class SameValueTests(unittest.TestCase):
    """#309: Memos answers /creatorId and /creator/id with the same value; they were a tie (close_to_next)."""

    def memos_twice(self, nested=lambda user: {"id": user}):
        records = memos()
        for record in records:
            for memo in record["response"]["body"]["content"]["data"]:
                memo["creator"] = nested(memo["creatorId"])
        return LOGIN_LINES + records

    def test_equal_fields_are_one_candidate_and_no_tie(self):
        api = run(self.memos_twice())["GET /api/memo"]
        first = api["candidates"][0]
        self.assertEqual(first["rule"], {"owner": "/creatorId", "items": "/data"})
        self.assertEqual(first["same_value"], [{"owner": "/creator/id", "items": "/data"}])
        self.assertNotIn("close_to_next", first["notes"])
        self.assertNotIn("/creator/id", [c["rule"]["owner"] for c in api["candidates"]])
        events = [to_event(r) for r in self.memos_twice()]
        configuration, _ = draft(suggest(events, ownership=LOGINS), LOGINS, events=events)
        self.assertEqual(configuration["owners"]["GET /api/memo"], {"owner": "/creatorId", "items": "/data"})

    def test_one_different_value_keeps_them_apart(self):
        records = self.memos_twice()
        records[-1]["response"]["body"]["content"]["data"][0]["creator"]["id"] = 999
        ranked = {c["rule"]["owner"]: c for c in suggest_all(records, LOGINS)}
        self.assertIn("/creator/id", ranked)
        self.assertEqual(ranked["/creatorId"]["same_value"], [])

    def test_a_field_missing_where_the_other_is_present_keeps_them_apart(self):
        records = self.memos_twice()
        del records[-1]["response"]["body"]["content"]["data"][0]["creator"]
        self.assertEqual({c["rule"]["owner"]: c for c in suggest_all(records, LOGINS)}["/creatorId"]["same_value"], [])


class SameValueAcrossListTests(unittest.TestCase):
    """#289 VulnBank: /merchant_id at the top and /payments[]/merchant_id in every item tied (close_to_next)."""
    API = "GET /api/merchants/{id}/payments"

    def merchants(self, other_in_list=False):
        records = list(LOGIN_LINES)
        for t in range(4):
            for user, token in USERS.items():
                payments = [{"id": 100 * user + n, "merchant_id": user, "amount": n} for n in range(2)]
                if other_in_list and t == 3 and user == 5:
                    payments[1]["merchant_id"] = 6
                records.append(line(10 * t + user, "GET", f"/api/merchants/{user}/payments", token=token,
                                    body={"merchant_id": user, "payments": payments}))
        return records

    def test_a_list_field_equal_to_the_top_field_goes_under_it(self):
        api = run(self.merchants())[self.API]
        first = api["candidates"][0]
        self.assertEqual(first["rule"], {"owner": "/merchant_id"})
        self.assertEqual(first["same_value"], [{"owner": "/merchant_id", "items": "/payments"}])
        self.assertNotIn("close_to_next", first["notes"])
        self.assertNotIn({"owner": "/merchant_id", "items": "/payments"}, [c["rule"] for c in api["candidates"]])

    def test_one_item_of_another_owner_keeps_them_apart(self):
        rules = [c["rule"] for c in suggest_all(self.merchants(other_in_list=True), LOGINS)]
        self.assertIn({"owner": "/merchant_id", "items": "/payments"}, rules)

    def test_sparse_top_field_does_not_absorb_the_list_candidate(self):
        records = self.merchants()
        reads = [record for record in records if record["method"] == "GET"]
        for record in reads[:3]:
            record["response"]["body"]["content"] = {"payments": []}
        rules = [c["rule"] for c in suggest_all(records, LOGINS)]
        self.assertIn({"owner": "/merchant_id", "items": "/payments"}, rules)
        self.assertNotIn({"owner": "/merchant_id"}, rules)


class OthersOwnedTests(unittest.TestCase):
    """#309: user IDs that are mostly not the requester's mean others' objects are read (a board, public profiles)."""
    API = "GET /api/posts/{id}"

    def board(self, logins=True):
        """Each user reads the posts of the other two; a post names its author and the author's phone."""
        records = list(LOGIN_LINES) if logins else []
        t = 0
        for _ in range(2):
            for user, token in USERS.items():
                for author in USERS:
                    if author == user:
                        continue
                    t += 1
                    records.append(line(t, "GET", f"/api/posts/{100 * author + t}", token=token,
                                        body={"id": 100 * author + t, "authorId": author, "phone": f"010-555-{author:04d}",
                                              "title": "hello"}))
        return records

    def test_a_board_is_marked_and_sent_to_review(self):
        api = run(self.board())[self.API]
        self.assertEqual(api["others_owned"], [{"owner": "/authorId"}])
        ranked = {c["rule"]["owner"]: c for c in suggest_all(self.board(), LOGINS)}
        self.assertEqual(ranked["/authorId"]["signals"]["user_id"], 1.0)
        self.assertEqual(ranked["/authorId"]["signals"]["login_match"], 0.0)
        self.assertIn("user_id_of_others", ranked["/authorId"]["notes"])
        self.assertEqual(ranked["/phone"]["signals"]["user_id"], 0.0)  # a per-user number, not a user ID
        events = [to_event(r) for r in self.board()]
        configuration, review = draft(suggest(events, ownership=LOGINS), LOGINS, events=events)
        self.assertNotIn(self.API, configuration["owners"])
        (item,) = [r for r in review if r["api_id"] == self.API]
        self.assertEqual((item["reason"], item["others_owned"]), ("reads_others", [{"owner": "/authorId"}]))
        dumped = json.dumps(suggest(events, ownership=LOGINS))
        self.assertNotIn("010-555", dumped)

    def test_own_reads_are_not_marked(self):
        api = run(vulnshop())["GET /api/users/{id}"]
        self.assertEqual(api["others_owned"], [])
        self.assertGreater(api["candidates"][0]["signals"]["user_id"], 0.9)

    def test_a_field_of_others_next_to_the_own_owner_is_not_marked(self):
        """Memos-like: /creatorId is the requester's, /lastEditorId names another user; the API is not a board."""
        records = list(LOGIN_LINES) + memos()
        for record in records:
            for memo in (record["response"]["body"].get("content") or {}).get("data", []):
                memo["lastEditorId"] = 5 if memo["creatorId"] != 5 else 6
        api = run(records)["GET /api/memo"]
        self.assertEqual(api["others_owned"], [])
        self.assertEqual(api["candidates"][0]["rule"], {"owner": "/creatorId", "items": "/data"})

    def test_without_logins_there_is_no_user_id_signal(self):
        api = run(self.board(logins=False), config=None)[self.API]
        self.assertEqual(api["others_owned"], [])
        self.assertTrue(all(c["signals"]["user_id"] == -1 for c in api["candidates"]))


class SelfEndpointTests(unittest.TestCase):
    """#309: crAPI's login response names no user; its dashboard (a self endpoint, #282 `selves`) does."""
    SELVES = {"selves": {"GET /identity/api/v2/user/dashboard": {"user": "/email"}}}
    API = "GET /identity/api/v2/vehicle/{id}/location"

    def crapi(self):
        records, t = [], 0
        for user, token in USERS.items():
            email = f"user{user}@crapi.test"
            records.append(line(t, "POST", "/identity/api/auth/login", body={"token": token, "type": "Bearer"}))
            records.append(line(t, "GET", "/identity/api/v2/user/dashboard", token=token, body={"email": email, "name": f"n{user}"}))
            for car in range(4):
                t += 1
                records.append(line(t, "GET", f"/identity/api/v2/vehicle/{100 * user + car}/location", token=token,
                                    body={"carId": f"car-{100 * user + car}", "email": email, "fullName": f"n{user}"}))
        return records

    def test_the_self_endpoint_links_the_requester(self):
        first = run(self.crapi(), config=self.SELVES)[self.API]["candidates"][0]
        self.assertEqual(first["rule"], {"owner": "/email"})
        self.assertEqual(first["signals"]["login_match"], 1.0)

    def test_without_it_there_is_no_login_link(self):
        first = run(self.crapi(), config=None)[self.API]["candidates"][0]
        self.assertIn("no_login_link", first["notes"])


def memos_cookie():
    """Memos signs in with a session cookie; the sign-in response names the user at /data/id."""
    records, memo = [], 100
    for user in USERS:
        records.append({**line(user, "POST", "/api/auth/signin", body={"data": {"id": user}}),
                        "response": {"headers": {"content-type": "application/json",
                                                 "set-cookie": {"memos_session": f"hmac:session-{user}"}},
                                     "body": {"bytes": 40, "logged": "full", "content": {"data": {"id": user}}}}})
    for t in range(4):
        for user in USERS:
            data = []
            for _ in range(2):
                memo += 1
                data.append({"id": memo, "creatorId": user, "visibility": "PRIVATE", "workspaceId": 1})
            read = line(10 + 10 * t + user, "GET", "/api/memo", body={"data": data})
            read["request"]["headers"] = {"cookie": {"memos_session": f"hmac:session-{user}"}}
            records.append(read)
    return records


class LoginSuggestTests(unittest.TestCase):
    """#309: the login location is read from the log when nobody wrote the `logins` rules."""

    def logins(self, records):
        return suggest_logins([to_event(r) for r in records])

    def test_a_token_login_and_its_user_id_are_found(self):
        (found,) = self.logins(vulnshop())
        self.assertEqual(found["route"], "POST /api/auth/login")
        self.assertEqual(found["rule"], {"token": "/token", "user": "/user/id"})
        self.assertEqual(found["logins"], 3)
        # "ok" is the same for everyone and names nobody
        self.assertNotIn("/message", [c["user"] for c in found["user_candidates"]])
        self.assertEqual(inferred_logins([to_event(r) for r in vulnshop()]), LOGINS)

    def test_a_cookie_login_is_found(self):
        (found,) = self.logins(memos_cookie())
        self.assertEqual(found["rule"], {"cookie": "memos_session", "user": "/data/id"})
        top = run(memos_cookie(), config={"logins": {found["route"]: found["rule"]}})["GET /api/memo"]["candidates"][0]
        self.assertEqual(top["signals"]["login_match"], 1.0)

    def test_personal_post_path_segments_are_normalized(self):
        records, t = [], 0
        for user, token in USERS.items():
            records.append(line(t, "POST", f"/api/auth/user{user}@x.test",
                                body={"token": token, "user": {"id": user}}))
            for _ in range(4):
                t += 1
                records.append(line(t, "GET", f"/api/users/{user}", token=token, body=profile(user)))
        (found,) = self.logins(records)
        self.assertEqual(found["route"], "POST /api/auth/{id}")
        self.assertNotIn("@x.test", json.dumps(found))

    def test_a_user_name_in_the_login_path_is_hidden(self):
        """#326 review: POST /api/auth/staff5test answering "username": "staff5test" showed the name as the route."""
        records, t = [], 0
        for user, name in ((5, "staff5test"), (6, "staff6test")):
            for n in range(2):  # each logs in twice
                token = f"{USERS[user]}-{n}"
                records.append(line(t, "POST", f"/api/auth/{name}", body={"token": token, "username": name, "id": user}))
                for _ in range(4):
                    t += 1
                    records.append(line(t, "GET", f"/api/users/{user}", token=token,
                                        body={"user": {"id": user, "username": name}}))
        (found,) = self.logins(records)
        self.assertEqual(found["route"], "POST /api/auth/{id}")
        self.assertEqual(found["rule"], {"token": "/token", "user": "/id"})
        self.assertNotIn("staff", json.dumps(found))

    def login_paths(self, paths, *, name=False):
        """Each (user, path) logs in twice; the response names the user only when `name` is set."""
        records, t = [], 0
        for user, path in paths:
            for n in range(2):
                token = f"{USERS[user]}-{path}-{n}"
                extra = {"username": f"staff{user}test"} if name else {}
                records.append(line(t, "POST", path, body={"token": token, "id": user, **extra}))
                for _ in range(4):
                    t += 1
                    records.append(line(t, "GET", f"/api/users/{user}", token=token, body={"user": {"id": user}}))
        return self.logins(records)

    def test_a_login_path_that_changes_with_the_user_is_hidden_without_a_name_in_any_response(self):
        (found,) = self.login_paths([(5, "/api/auth/staff5test"), (6, "/api/auth/staff6test")])
        self.assertEqual(found["route"], "POST /api/auth/{id}")
        self.assertEqual(found["rule"], {"token": "/token", "user": "/id"})
        self.assertNotIn("staff", json.dumps(found))

    def test_login_route_words_used_by_several_users_stay(self):
        found = self.login_paths([(5, "/api/auth/local"), (6, "/api/auth/local"),
                                  (5, "/api/auth/google"), (6, "/api/auth/google")])
        self.assertEqual(sorted(item["route"] for item in found), ["POST /api/auth/google", "POST /api/auth/local"])

    def test_one_users_logins_are_not_shown(self):
        """Nothing in one user's logins tells their name in the path from a route word, and no user ID is found."""
        self.assertEqual(self.login_paths([(5, "/api/auth/staff5test")]), [])
        self.assertEqual(self.login_paths([(5, "/api/auth/login")]), [])

    def test_a_login_naming_no_user_is_not_shown(self):
        """A token and a login time only: nothing stays the same per path, and no rule could be made of the route."""
        records, t = [], 0
        for user in (5, 6):
            for n in range(2):
                token, t = f"{USERS[user]}-{n}", t + 1
                records.append(line(t, "POST", f"/api/auth/staff{user}test",
                                    body={"token": token, "loginAt": f"2026-12-17T10:0{t % 10}:00Z"}))
                for _ in range(4):
                    t += 1
                    records.append(line(t, "GET", f"/api/users/{user}", token=token, body={"user": {"id": user}}))
        self.assertEqual(self.logins(records), [])

    def test_inferred_logins_come_in_the_order_a_save_keeps(self):
        """#326 review: /api/auth/{id} (more logins) came before /api/auth/local and read its logins until a save
        put the fixed route first, so the suggestions changed after the save."""
        records, t = [], 0
        for user in (1, 2, 3):
            for n in range(3):
                token, t = f"hmac:a{user}-{n}", t + 1
                records.append(line(t, "POST", f"/api/auth/{user}", body={"jwt": token, "account": {"id": user}}))
                for k in range(2):
                    t += 1
                    records.append(line(t, "GET", f"/api/orders/{user}{k}", token=token,
                                        body={"id": user * 100 + k, "buyer": user}))
        for user in (5, 6):
            token, t = f"hmac:b{user}", t + 1
            records.append(line(t, "POST", "/api/auth/local", body={"token": token, "user": {"id": user}}))
            for k in range(4):
                t += 1
                records.append(line(t, "GET", f"/api/orders/{user}{k}", token=token,
                                    body={"id": user * 100 + k, "buyer": user}))
        events = [to_event(r) for r in records]
        self.assertEqual([item["route"] for item in suggest_logins(events)][:2],
                         ["POST /api/auth/{id}", "POST /api/auth/local"])  # most logins first, as shown
        inferred = inferred_logins(events)
        self.assertEqual(list(inferred["logins"]), ["POST /api/auth/local", "POST /api/auth/{id}"])
        saved = {"logins": fixed_first(inferred["logins"])}
        self.assertEqual(suggest(events, ownership=inferred), suggest(events, ownership=saved))

    def test_too_few_logins_or_unused_credentials_suggest_nothing(self):
        one = [r for r in vulnshop() if r["method"] == "GET" or r["response"]["body"]["content"]["user"]["id"] == 5]
        self.assertEqual(self.logins(one), [])  # one login is not a pattern
        unused = [r for r in vulnshop() if r["method"] == "POST"]
        self.assertEqual(self.logins(unused), [])  # no later request carried the token
        self.assertIsNone(inferred_logins([to_event(r) for r in unused]))

    def several(self, extra):
        """Logins answering the user's ID and other per-user fields, all of which come back in the user's records."""
        records, t = [], 0
        for user, token in USERS.items():
            fields = {"id": user, **extra(user)}
            records.append(line(t, "POST", "/api/auth/login", body={"token": token, "user": fields}))
            for _ in range(4):
                t += 1
                records.append(line(t, "GET", f"/api/accounts/{user}", token=token,
                                    body={"account": {**fields, "balance": 10}}))
        return records

    def test_an_id_shaped_field_goes_before_an_email_or_a_time(self):
        """#289 VulnBank: /merchant/created_at came back as often as /merchant/id and was picked by name order."""
        (found,) = self.logins(self.several(lambda u: {"created_at": f"2026-12-0{u}T10:00:00Z",
                                                       "email": f"user{u}@x.test"}))
        self.assertEqual(found["rule"]["user"], "/user/id")
        self.assertFalse(found["user_ambiguous"])
        self.assertEqual({c["user"]: c["id_shape"] for c in found["user_candidates"]},
                         {"/user/id": 1.0, "/user/email": 0.5, "/user/created_at": 0.5})

    def test_two_id_shaped_fields_are_left_to_a_person(self):
        records = self.several(lambda u: {"account_no": 9000 + u})
        (found,) = self.logins(records)
        self.assertNotIn("user", found["rule"])
        self.assertTrue(found["user_ambiguous"])
        self.assertEqual({c["user"] for c in found["user_candidates"]}, {"/user/id", "/user/account_no"})
        self.assertIsNone(inferred_logins([to_event(r) for r in records]))

    def test_unix_times_go_after_the_user_id(self):
        """#377: an update time, a creation time years before the login and a time in milliseconds are all read
        as times, so the user ID is picked alone (the Memos shape is the next test)."""
        now = int(BASE.timestamp())
        records = self.several(lambda u: {"createdTs": now - 3 * 365 * 86400 - u, "updatedTs": now - u,
                                          "loginMs": (now - u) * 1000})
        (found,) = self.logins(records)
        self.assertEqual(found["rule"]["user"], "/user/id")
        self.assertFalse(found["user_ambiguous"])
        self.assertEqual({c["user"]: c["id_shape"] for c in found["user_candidates"]},
                         {"/user/id": 1.0, "/user/createdTs": 0.5, "/user/loginMs": 0.5})  # TOP 3, by name
        self.assertEqual(inferred_logins([to_event(r) for r in records])["logins"],
                         {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}})

    def test_memos_sign_in_picks_the_user_id_over_its_times(self):
        """#377, the #308 Memos log's shape: a cookie sign-in answering /data/id, /data/createdTs, /data/updatedTs
        (Unix seconds a few seconds before the log line), all three back in /api/user/me."""
        records, t = [], 0
        for user in USERS:
            for n in range(2):  # each signs in twice; updatedTs moves, createdTs stays
                t += 1
                data = {"id": user, "createdTs": int(BASE.timestamp()) - 100 + user,
                        "updatedTs": int((BASE + timedelta(seconds=t)).timestamp()) - 2, "role": "USER"}
                cookie = f"hmac:session-{user}-{n}"
                records.append({**line(t, "POST", "/api/auth/signin", body={"data": data}),
                                "response": {"headers": {"content-type": "application/json",
                                                         "set-cookie": {"memos_session": cookie}},
                                             "body": {"bytes": 90, "logged": "full", "content": {"data": data}}}})
                for _ in range(3):
                    t += 1
                    read = line(t, "GET", "/api/user/me", body={"data": data})
                    read["request"]["headers"] = {"cookie": {"memos_session": cookie}}
                    records.append(read)
        (found,) = self.logins(records)
        self.assertEqual(found["route"], "POST /api/auth/signin")
        self.assertEqual(found["rule"], {"cookie": "memos_session", "user": "/data/id"})
        self.assertFalse(found["user_ambiguous"])
        self.assertEqual(found["user_candidates"][0], {"user": "/data/id", "share": 1.0, "id_shape": 1.0})

    def test_numbers_outside_the_unix_time_range_stay_id_shaped(self):
        """Small serial numbers, snowflake-like IDs, ten-digit numbers past the log time and zero-led digits."""
        now = int(BASE.timestamp())
        for other in (lambda u: 999_999_000 + u, lambda u: 1_234_567_890_123_456_789 + u,
                      lambda u: now + 2 * 86400 + u, lambda u: f"0{now - u}"):
            (found,) = self.logins(self.several(lambda u: {"account_no": other(u)}))
            self.assertTrue(found["user_ambiguous"], other(5))
            self.assertEqual({c["id_shape"] for c in found["user_candidates"]}, {1.0})

    def test_a_user_id_in_the_unix_time_range_is_still_picked_alone(self):
        """A ten-digit user ID that reads as a time is not lost when nothing else comes back as often."""
        (found,) = self.logins(self.several(lambda u: {"id": 1_600_000_000 + u}))
        self.assertEqual(found["rule"]["user"], "/user/id")
        self.assertFalse(found["user_ambiguous"])

    def test_the_output_keeps_no_values(self):
        dumped = json.dumps(self.logins(vulnshop()) + self.logins(memos_cookie()))
        for raw in ("hmac:alice-token", "hmac:session-5", "user5@x.test"):
            self.assertNotIn(raw, dumped)

    def test_main_uses_the_logins_of_the_log_and_says_so(self):
        with tempfile.TemporaryDirectory() as folder:
            log, out = os.path.join(folder, "access.log"), os.path.join(folder, "draft.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in vulnshop() + memos()))
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(main([log, "--draft", out]), 0)
            with open(out, encoding="utf-8") as handle:
                written = json.load(handle)
        self.assertIn("logins found in the log (check before use)", err.getvalue())
        self.assertEqual(written["logins"], LOGINS["logins"])
        self.assertEqual(written["owners"].get("GET /api/users/{id}"), {"owner": "/user/id"})


class InvariantTests(unittest.TestCase):
    """Seeded random logs instead of one example per review: the two rules must hold for every one of them.

    1. A path segment read by fewer than MIN_ACTORS requesters with MIN_PER_ACTOR reads each never shows,
       nor does one that a response of the log carries as a user's identity (here a login's "username").
    2. Every rule in the draft, applied by the first stage's own code to the same log, reads an owner on
       at least MIN_COVERAGE of the reads of every path it applies to (list bodies and anonymous reads too),
       and reads no path of another API (where it would read a wrong owner, not none).
    """

    CASES = 1000  # with the log check off in draft(), about 50 of these break rule 2

    def logs(self):
        rng = random.Random(292)
        letters = "bdfghjkmnpqrstvwxz"
        for case in range(self.CASES):
            users = list(USERS)[: rng.choice((2, 3))]
            records = list(LOGIN_LINES) if rng.random() < 0.8 else []
            readers: dict = {}  # name -> {requester: reads}, the ground truth for rule 1
            announced: set = set()  # names a profile response carries as an identity
            common = dict(list(COMMON.items())[: rng.randint(0, 4)])
            owner_field = rng.choice(("id", "ownerId"))
            me_field = rng.choice(("id", "ownerId", "account"))
            with_name = rng.random() < 0.3
            t = 0
            for n in range(rng.randint(0, 4)):
                name = "zq" + "".join(rng.choice(letters) for _ in range(6))
                holder = rng.choice(users)
                for requester in users:
                    reads = rng.choice((0, 0, 1, 3, 4, 5)) if requester != holder else rng.choice((0, 2, 4, 6))
                    for _ in range(reads):
                        t += 1
                        body = {**common, owner_field: holder, **({"username": name} if with_name else {})}
                        if rng.random() < 0.05:
                            body = {"error": "not found"}
                        records.append(line(t, "GET", f"/api/users/{name}", token=USERS[requester], body=body))
                    if reads:
                        readers.setdefault(name, {})[requester] = reads
                if rng.random() < 0.4:  # the holder's profile elsewhere in the log names them
                    t += 1
                    records.append(line(t, "GET", "/api/profile", token=USERS[holder],
                                        body={"profile": {"user_name": name, "id": holder}}))
                    announced.add(name)
            # numeric IDs: one API by normalize_path, so a wide rule can reach the draft; some objects may keep
            # their owner elsewhere, and the rule must then stay out of it
            odd = rng.choice([None, None] + users)
            for holder in users if rng.random() < 0.6 else []:
                for requester in users:
                    for _ in range(rng.choice((3, 4, 5)) if requester == holder else rng.choice((0, 0, 0, 1))):
                        t += 1
                        body = ({**common, "profile": {"ownerId": holder}} if holder == odd
                                else {**common, owner_field: holder})
                        records.append(line(t, "GET", f"/api/users/{100 + holder}", token=USERS[requester], body=body))
            for requester in users:
                for _ in range(rng.choice((0, 1, 2, 4))):
                    t += 1
                    body = ({**common, "account": {"ownerId": requester}} if me_field == "account"
                            else {**common, me_field: requester if rng.random() < 0.5 else 900 + requester})
                    records.append(line(t, "GET", "/api/users/me", token=USERS[requester], body=body))
            if rng.random() < 0.2:  # a JSON array body and anonymous reads in the same place
                for requester in users:
                    t += 1
                    records.append(line(t, "GET", "/api/users/all", token=USERS[requester],
                                        body=[{owner_field: u} for u in users]))
            if rng.random() < 0.2:
                for _ in range(rng.choice((1, 3, 6))):
                    t += 1
                    records.append(line(t, "GET", "/api/users/guest", body={"guest": True}))
            if rng.random() < 0.5:
                for requester in users:
                    for _ in range(rng.choice((2, 4))):
                        t += 1
                        records.append(line(t, "GET", "/api/memo", token=USERS[requester],
                                            body={"data": [{"id": 1000 + t, "creatorId": requester}]}))
            yield case, records, readers, announced

    def test_rules_hold_on_random_logs(self):
        for case, records, readers, announced in self.logs():
            with self.subTest(case=case):
                report, configuration, review = suggest_and_draft(records)
                text = json.dumps([report, configuration, review])
                for name, reads in readers.items():
                    qualified = sum(1 for count in reads.values() if count >= MIN_PER_ACTOR)
                    if qualified < MIN_ACTORS or name in announced:
                        self.assertNotIn(name, text)
                for path, statuses in owner_results(configuration, records).items():
                    good = sum(1 for status in statuses if status in ("ok", "public"))
                    self.assertGreaterEqual(good, MIN_COVERAGE * len(statuses), f"{path}: {statuses}")
                self.assertEqual(foreign_reads(configuration, records), [])


class CliTests(unittest.TestCase):
    def test_cli_reads_a_gateway_log(self):
        with tempfile.TemporaryDirectory() as folder:
            log, config = os.path.join(folder, "access.log"), os.path.join(folder, "ownership.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("\n".join(json.dumps(r) for r in vulnshop()) + "\nnot json\n")
            with open(config, "w", encoding="utf-8") as handle:
                json.dump(LOGINS, handle)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main([log, "--config", config]), 0)
        result = {api["api_id"]: api for api in json.loads(out.getvalue())}
        self.assertEqual(result["GET /api/users/{id}"]["candidates"][0]["rule"], {"owner": "/user/id"})


if __name__ == "__main__":
    unittest.main()
