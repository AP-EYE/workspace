"""#235: owner field suggestions rank the real owner first and never print values."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from ap_eye.collector.gateway import to_event
from ap_eye.screening.owner_suggest import draft, main, suggest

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
        configuration, review = draft(results)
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
        _, review = draft(results)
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
        self.assertIn("review: GET /api/users/{id} (insufficient_traffic)\n", err.getvalue())  # no candidates: no arrow

    def test_without_login_rules_the_review_lines_carry_the_candidates(self):
        """PR #265 review: main() prints the arrow and list-item pointers (/data[]/...) when candidates exist."""
        with tempfile.TemporaryDirectory() as folder:
            log, out = os.path.join(folder, "access.log"), os.path.join(folder, "draft.json")
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(r) + "\n" for r in vulnshop() + memos()))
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
        one = [line(t, "GET", "/api/users/5", token=USERS[5], body=profile(5)) for t in range(12)]
        api = run(one)["GET /api/users/{id}"]
        self.assertEqual((api["status"], api["actors"], api["reads"], api["candidates"]),
                         ("insufficient_traffic", 1, 12, []))
        few = [line(t, "GET", f"/api/users/{u}", token=USERS[u], body=profile(u)) for t in range(3) for u in (5, 6)]
        self.assertEqual(run(few)["GET /api/users/{id}"]["status"], "insufficient_traffic")  # 6 < 10 reads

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
        records = [line(t, "GET", paths[u], token=USERS[u], body=profile(u)) for t in range(4) for u in USERS]
        result = suggest([to_event(r) for r in records], ownership=LOGINS)
        self.assertEqual([api["api_id"] for api in result], ["GET /api/phones/{id}", "GET /api/users/{id}"])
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
        results = suggest([to_event(r) for r in records], ownership=LOGINS)
        return {api["api_id"]: api for api in results}, draft(results, LOGINS)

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
        """Each name read mostly by its own user, the same structure, no name in the body."""
        apis, (configuration, review) = self.results(LOGIN_LINES + by_name(4, lambda u: {"user": {"id": u}}))
        self.assertEqual(list(apis), ["GET /api/users/{id}"])
        self.assertEqual(configuration["owners"], {"GET /api/users/{id}": {"owner": "/user/id"}})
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
        _, (configuration, review) = self.results(LOGIN_LINES + numeric + me(1))
        self.assertEqual(configuration["owners"], {})
        covers = {r["api_id"]: (r["reason"], r.get("covers")) for r in review}
        self.assertEqual(covers["GET /api/users/{id}"], ("covers_other_api", ["GET /api/users/me"]))
        # with its own confident rule, /api/users/me goes first and the wider rule is fine
        _, (configuration, review) = self.results(LOGIN_LINES + numeric + me(4))
        self.assertEqual(review, [])
        self.assertEqual(list(configuration["owners"].items()),
                         [("GET /api/users/me", {"owner": "/account/ownerId"}), ("GET /api/users/{id}", {"owner": "/user/id"})])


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
