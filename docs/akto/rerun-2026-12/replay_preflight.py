"""Check whether selected #289 GET cases still reproduce on local test apps.

This is a preflight, not an Akto or AP-EYE detector run. Original credentials
and HTTP bodies remain in memory; output contains statuses, raw response hash
equality flags, and changed JSON field paths. Never point --base outside loopback.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


KINDS = (
    "confirmed_exposure",
    "allowed_owner_read",
    "allowed_public_read",
    "allowed_cross_user_public_profile",
    "allowed_owner_public_profile",
    "blocked",
)
CURRENT_AUTH_FORMAT = {"crapi": "bearer", "dvapi": "direct",
                       "vuln-bank": "bearer", "vulnshop": "bearer"}
SAFE_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
SECRET_FIELD = re.compile(
    r"(password|passwd|pwd|secret|token|apikey|session|sessionid|cookie|"
    r"authorization|pin|pincode|vin|creditcard|flag|stack)\Z"
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(NoRedirect())


def records(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def old_login_token(event: dict):
    body = event["response"]["body"].get("content")
    body = body if isinstance(body, dict) else {}
    for field in ("token", "api_key"):
        if isinstance(body.get(field), str):
            yield "body", field, body[field]
    header = event["response"]["headers"].get("authorization")
    if isinstance(header, str):
        yield "header", "authorization", header


def match_auth(old_auth: str, token: str) -> str | None:
    if old_auth == token:
        return "direct"
    if old_auth == "Bearer " + token:
        return "bearer"
    return None


def get_response(req: Request):
    try:
        response = OPENER.open(req, timeout=20)
    except HTTPError as error:
        response = error
    with response:
        body = response.read()
        body_sha256 = hashlib.sha256(body).hexdigest()
        headers = {key.lower(): value for key, value in response.headers.items()}
        try:
            parsed = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            parsed = None
        return response.status, headers, parsed, body_sha256


def fixture_passwords(root: Path, app: str, extra_states: list[Path]):
    passwords = {}
    ambiguous = set()
    for path in [*(root / app).glob("*/private/state.json"), *extra_states]:
        state = json.loads(path.read_text(encoding="utf-8"))
        for account in state.get("accounts", {}).values():
            password = account.get("password")
            if not isinstance(password, str):
                continue
            for key in ("email", "username"):
                value = account.get(key)
                if not isinstance(value, str):
                    continue
                identity = (key, value)
                if identity in passwords and passwords[identity] != password:
                    ambiguous.add(identity)
                passwords[identity] = password
    for identity in ambiguous:
        del passwords[identity]
    return passwords


def refreshed_auth(base: str, login: dict, source: str, field: str, app: str,
                   passwords: dict):
    payload = login["request"]["body"].get("content")
    if not isinstance(payload, dict):
        return None, "login_payload_missing"
    key = "email" if isinstance(payload.get("email"), str) else "username"
    password = passwords.get((key, payload.get(key)))
    if not password:
        return None, "fixture_credentials_missing"
    payload = dict(payload, password=password)
    req = Request(base + login["path"], data=json.dumps(payload).encode("utf-8"),
                  headers={"Content-Type": "application/json"}, method="POST")
    try:
        status, headers, body, _ = get_response(req)
    except (OSError, URLError, ValueError):
        return None, "login_request_failed"
    if status not in (200, 201):
        return None, "login_http_" + str(status)
    token = (body or {}).get(field) if source == "body" and isinstance(body, dict) else headers.get(field)
    if not isinstance(token, str) or not token:
        return None, "fresh_token_missing"
    return ("Bearer " + token if CURRENT_AUTH_FORMAT[app] == "bearer" else token), "login_succeeded"


def changed_paths(before, after, path="$", limit=30):
    if type(before) is not type(after):
        return [path + ":type"]
    if isinstance(before, dict):
        output = []
        for key in sorted(before.keys() | after.keys()):
            name = path + "." + (key if isinstance(key, str) and SAFE_FIELD.fullmatch(key)
                                  else "<redacted-key>")
            if key not in before or key not in after:
                output.append(name + ":missing")
            else:
                output.extend(changed_paths(before[key], after[key], name, limit))
            if len(output) >= limit:
                return output[:limit]
        return output
    if isinstance(before, list):
        output = [path + ":length"] if len(before) != len(after) else []
        for left, right in zip(before[:limit], after[:limit]):
            output.extend(changed_paths(left, right, path + "[]", limit))
            if len(output) >= limit:
                return output[:limit]
        return output
    return [path + ":value"] if before != after else []


def without_secret_values(node):
    """Ignore values deliberately masked by the #289 gateway, retaining keys."""
    if isinstance(node, dict):
        return {key: ("<masked>" if SECRET_FIELD.search(key.lower().replace("-", "").replace("_", ""))
                      else without_secret_values(value))
                for key, value in node.items()}
    if isinstance(node, list):
        return [without_secret_values(value) for value in node]
    return node


def selected_cases(dataset: Path, app: str, all_scored: bool = False):
    inputs = {row["request_id"] for row in records(dataset / "development-input.jsonl.gz")
              if row["app"] == app and row["method"] == "GET"}
    chosen = {}
    for row in records(dataset / "development-truth.jsonl.gz"):
        if row["app"] == app and row["request_id"] in inputs and row["truth_status"] in KINDS:
            if all_scored:
                chosen[row["request_id"]] = row["truth_status"]
            else:
                chosen.setdefault(row["truth_status"], row["request_id"])
    return chosen


def preflight(dataset: Path, raw: Path, fixtures: Path, extra_states: list[Path],
              app: str, base: str, all_scored: bool = False):
    chosen = selected_cases(dataset, app, all_scored)
    source_hashes = {row["request_id"]: row.get("response_sha256")
                     for row in records(dataset / "development-truth.jsonl.gz")
                     if row["app"] == app}
    passwords = fixture_passwords(fixtures, app, extra_states)
    wanted = set(chosen) if all_scored else set(chosen.values())
    events = {}
    logins = []
    for row in records(raw / app / "access.log"):
        rid = row["request"]["headers"].get("x-request-id")
        if rid in wanted:
            events[rid] = row
        if "login" in row["path"].lower() and row["status"] in (200, 201):
            logins.append(row)
    old_auths = {event["request"]["headers"].get("authorization") for event in events.values()}
    old_auths.discard(None)
    login_by_auth = {auth: [] for auth in old_auths}
    for event in logins:
        for source, field, token in old_login_token(event):
            for auth in old_auths:
                if (style := match_auth(auth, token)) is not None:
                    login_by_auth[auth].append((event, source, field, style))
    results = []
    auth_cache = {}
    for key, value in chosen.items():
        kind, rid = (value, key) if all_scored else (key, value)
        original = events.get(rid)
        result = {"app": app, "truth_status": kind, "request_id": rid}
        if original is None:
            result["state"] = "source_missing"
            results.append(result)
            continue
        old_auth = original["request"]["headers"].get("authorization")
        if isinstance(old_auth, str):
            candidates = login_by_auth.get(old_auth, [])
            principals = {((row["request"]["body"].get("content") or {}).get("email") or
                           (row["request"]["body"].get("content") or {}).get("username"), source, field)
                          for row, source, field, _ in candidates}
            if not candidates or len(principals) != 1 or next(iter(principals))[0] is None:
                result["state"] = "login_link_" + ("missing" if not candidates else "ambiguous")
                results.append(result)
                continue
            login, source, field, _ = candidates[0]
            if old_auth not in auth_cache:
                auth_cache[old_auth] = refreshed_auth(base, login, source, field, app, passwords)
            auth, reason = auth_cache[old_auth]
        else:
            auth, reason = None, "anonymous"
        result["auth_refresh"] = reason
        if isinstance(old_auth, str) and not auth:
            result["state"] = "login_failed"
            results.append(result)
            continue
        path = original["path"]
        if original["method"] != "GET" or not path.startswith("/") or path.startswith("//"):
            result["state"] = "invalid_source_path"
            results.append(result)
            continue
        url = base + path + ("?" + original["query"] if original.get("query") else "")
        headers = {"Accept": "application/json"}
        if auth:
            headers["Authorization"] = auth
        req = Request(url, headers=headers, method="GET")
        try:
            status, _, body, body_sha256 = get_response(req)
        except (OSError, URLError, ValueError):
            result["state"] = "replay_failed"
            results.append(result)
            continue
        source_body = original["response"]["body"].get("content")
        if not isinstance(source_body, dict) or not isinstance(body, dict):
            result.update(state="non_json_object_response", recorded_status=original["status"],
                          current_status=status, status_equal=(original["status"] == status))
            results.append(result)
            continue
        source_comparable = without_secret_values(source_body)
        current_comparable = without_secret_values(body)
        result.update(state="replayed", recorded_status=original["status"], current_status=status,
                      status_equal=(original["status"] == status),
                      raw_sha256_equal=(body_sha256 == source_hashes[rid]) if source_hashes.get(rid) else None,
                      nonsecret_json_equal=(source_comparable == current_comparable),
                      changed_nonsecret_json_paths=changed_paths(source_comparable, current_comparable))
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--extra-state", type=Path, action="append", default=[],
                        help="additional private development account state (never included in output)")
    parser.add_argument("--app", required=True, choices=("crapi", "dvapi", "vuln-bank", "vulnshop"))
    parser.add_argument("--all-scored", action="store_true", help="check every scored GET case")
    parser.add_argument("--base", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    u = urlsplit(args.base)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or u.path or u.query or u.fragment:
        parser.error("--base must be a loopback HTTP origin")
    current = preflight(args.dataset, args.raw, args.fixtures, args.extra_state, args.app,
                        args.base.rstrip("/"), args.all_scored)
    result = {"schema": "ap-eye.issue335.replay-preflight/1", "app": args.app,
              "observed_at": datetime.now(timezone.utc).isoformat(),
              "meaning": "Source-case replay check; not a detector result or accuracy score",
              "cases": current}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    from collections import Counter
    print(json.dumps({"app": args.app, "case_count": len(result["cases"]),
                      "states": dict(Counter(x["state"] for x in result["cases"])),
                      "status_equal": sum(x.get("status_equal") is True for x in result["cases"]),
                      "nonsecret_json_equal": sum(x.get("nonsecret_json_equal") is True for x in result["cases"]),
                      "raw_sha256_equal": sum(x.get("raw_sha256_equal") is True for x in result["cases"]),
                      "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
