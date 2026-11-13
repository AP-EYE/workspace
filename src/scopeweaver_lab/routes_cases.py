"""Known-object pilot inputs. Outcome labels live in the host-only manifest."""

from urllib.parse import parse_qsl, urlsplit

from ap_eye.evidence import EVIDENCE_VERSION


def cases():
    specs = [
        ("C01", "Memos-007", "bob", "alice", 4, "/api/memo/4", "public"),
        ("C02", "Memos-008", "bob", "alice", 5, "/api/memo/5", "shared"),
        ("C03", "Memos-009", "bob", "alice", 6, "/api/memo/6", "private"),
        ("C04", "Memos-010", "bob", "alice", 4, "/api/memo?creatorId=2", "public"),
        ("C05", "Memos-011", "bob", "alice", 6, "/api/memo?creatorId=2&visibility=PRIVATE", "private"),
        ("C06", "Memos-017", "alice", "bob", 3, "/api/memo?creatorId=1&visibility=PRIVATE", "private"),
        ("C07", "Memos-009-policy-withheld", "bob", "alice", 6, "/api/memo/6", None),
        ("C08", "Memos-010-object6", "bob", "alice", 6, "/api/memo?creatorId=2", "private"),
    ]
    return [{"case_id": cid, "source_case": source, "owner": owner, "reader": reader,
             "object_id": obj, "path": path, "visibility": vis}
            for cid, source, owner, reader, obj, path, vis in specs]


def configuration(case, *, requests=12, seconds=900):
    principal = {"alice": "1", "bob": "2"}
    # Self controls validate the ordinary pair, then experiment_config narrows
    # both credentials and allowed reads to the owner before any execution.
    reader = case["reader"] if case["reader"] != case["owner"] else ("alice" if case["owner"] == "bob" else "bob")
    obj = {"id": case["object_id"], "owner_account": case["owner"], "reader_accounts": [reader]}
    if case["visibility"]:
        obj["policy"] = {"owner": principal[case["owner"]], "visibility": case["visibility"],
                         "allowed_readers": list(principal.values()) if case["visibility"] == "shared"
                         else [principal[case["owner"]]]}
    url = urlsplit(case["path"])
    query = dict(parse_qsl(url.query))
    public = {}
    if EVIDENCE_VERSION >= 3 and url.path == "/api/memo":
        # These are declared synthetic fixture values, not an automatic
        # declassification rule for arbitrary configured targets or queries.
        allowed = {"creatorId": {"1", "2"}, "visibility": {"PRIVATE", "PUBLIC,PROTECTED,PRIVATE"}}
        public["public_query_keys"] = [k for k, v in query.items() if v in allowed.get(k, set())]
    return {"version": 1, "name": "memos-090-local", "base_url": "http://127.0.0.1:5231",
            "max_requests": requests, "max_duration_seconds": seconds, "timeout_seconds": 3,
            "max_response_bytes": 1048576,
            "accounts": [{"name": name, "principal": principal[name],
                          "auth": {"type": "cookie", "env": "AP_EYE_MEMOS_" + name.upper() + "_COOKIE"}}
                         for name in ("bob", "alice")],
            "apis": [{"key": "read", "method": "GET", "path": url.path, "query": query, **public,
                      "response": {"items": "/data", "id": "/id", "owner": "/creatorId"}, "objects": [obj]}]}
