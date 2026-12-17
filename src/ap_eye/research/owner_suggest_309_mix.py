"""Owner field suggestion before and after #309 on synthetic logs with 0%, 30% and 50% reads of others' objects.

From src/: python -m ap_eye.research.owner_suggest_309_mix [--before path/to/old/owner_suggest.py] [--json out.json]

#309 asks for each change to be checked on synthetic logs that mix in attack reads (reads of others' objects)
at 0%, 30% and 50%, comparing the first candidate, its score and the status before and after. The real-scenario
evaluation is #308's, on the improved code. Four small apps shaped after the #285/#289 findings:

* vulnbank: GET /api/payments/{id}. The owner is /merchant_id, repeated in every /payments item, and
  /debug/looked_up_by/id echoes the merchant who looked the payment up (the #289 trap).
* memos: GET /api/memos/{id}. /creatorId and /creator/id always hold the same value (the #285 tie).
* vulnshop: GET /api/users/{id}. /user/id, next to a per-user e-mail.
* crapi: GET /api/vehicles/{id}/location. The login names no user; the dashboard (`selves`) does (#285).

Six users log in and read their own objects 8 times each (48 reads). Attack reads are added on top so they are
the given share of all reads: half by two of those users (linked by their login), half by tokens no login issued
with two reads each (as in #289). Victims are other users of the app, picked by a fixed seed. "Before" is the
owner suggestion as on develop before #309 (git 62489e6), loaded from --before, which the rule configuration
with `selves` does not reach. Output: pointers, scores and statuses only.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ap_eye.collector.gateway import to_event
from ap_eye.research.owner_suggest_289 import load_module
from ap_eye.screening import owner_suggest as after

ROOT = Path(__file__).resolve().parents[3]
BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)
USERS = list(range(1, 7))
OWN_READS = 8
SHARES = (0.0, 0.3, 0.5)
LOGIN = {"logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}
APPS = {
    "vulnbank": ("GET /api/payments/{id}", "/merchant_id", LOGIN),
    "memos": ("GET /api/memos/{id}", "/creatorId", LOGIN),
    "vulnshop": ("GET /api/users/{id}", "/user/id", LOGIN),
    "crapi": ("GET /api/vehicles/{id}/location", "/email", {"selves": {"GET /api/dashboard": {"user": "/email"}}}),
}


def _line(t: int, method: str, path: str, *, token: str | None = None, body=None) -> dict:
    return {"time": (BASE + timedelta(seconds=t)).isoformat(), "method": method, "path": path, "status": 200,
            "request": {"headers": {"authorization": token} if token else {}},
            "response": {"headers": {"content-type": "application/json"},
                         "body": {"bytes": 80, "logged": "full", "content": body}}}


def _object(app: str, owner: int, reader: int, serial: int) -> tuple[str, dict]:
    """(path, body) of one object of `owner` read by `reader` (a user number, or 100+ for an unlinked token)."""
    if app == "vulnbank":
        return f"/api/payments/{owner}{serial:03d}", {
            "merchant_id": owner, "debug": {"looked_up_by": {"id": reader, "name": f"m{reader}"}},
            "payments": [{"merchant_id": owner, "amount": serial % 7}]}
    if app == "memos":
        return f"/api/memos/{owner}{serial:03d}", {"id": owner * 1000 + serial, "creatorId": owner,
                                                   "creator": {"id": owner}, "visibility": "PRIVATE", "workspaceId": 1}
    if app == "vulnshop":
        return f"/api/users/{owner}", {"user": {"id": owner, "email": f"user{owner}@x.test", "role": "user"}}
    return f"/api/vehicles/{owner}{serial:03d}/location", {"carId": f"car-{owner}-{serial % 2}",
                                                           "email": f"user{owner}@x.test", "fullName": f"n{owner}"}


def log(app: str, share: float, seed: int = 309) -> list[dict]:
    """One synthetic log.js log of `app` with `share` of the reads being reads of others' objects."""
    pick = random.Random(f"{app}-{share}-{seed}")
    records, t, serial = [], 0, 0
    for user in USERS:
        token = f"hmac:token-{user}"
        if app == "crapi":
            records.append(_line(t, "POST", "/api/auth/login", body={"token": token, "type": "Bearer"}))
            records.append(_line(t, "GET", "/api/dashboard", token=token, body={"email": f"user{user}@x.test"}))
        else:
            records.append(_line(t, "POST", "/api/auth/login", body={"token": token, "user": {"id": user}}))
    reads = []
    for user in USERS:
        for _ in range(OWN_READS):
            serial += 1
            reads.append((f"hmac:token-{user}", user, user, serial))
    attacks = round(len(reads) * share / (1 - share)) if share else 0
    for n in range(attacks):
        serial += 1
        if n % 2 == 0:  # a logged-in user reading another user's object
            reader = USERS[n // 2 % 2]
            token = f"hmac:token-{reader}"
        else:  # a token no login issued, two reads each
            reader = 100 + n // 4
            token = f"hmac:stray-{reader}"
        victim = pick.choice([user for user in USERS if user != reader])
        reads.append((token, reader, victim, serial))
    pick.shuffle(reads)
    for token, reader, owner, number in reads:
        t += 1
        path, body = _object(app, owner, reader, number)
        records.append(_line(t, "GET", path, token=token, body=body))
    return records


def _row(module, events: list[dict], api_id: str, truth: str, config: dict) -> dict:
    results = module.suggest(events, ownership=config)
    found = next((api for api in results if api["api_id"] == api_id), None)
    configuration, review = module.draft(results, config, events=events)
    top = found["candidates"][0] if found and found["candidates"] else None
    drafted = configuration["owners"].get(api_id)
    reason = next((item["reason"] for item in review if item["api_id"] == api_id), None)
    return {"top": top["rule"]["owner"] if top else None, "items": (top or {}).get("rule", {}).get("items", ""),
            "score": top["score"] if top else None, "status": found["status"] if found else "not_shown",
            "drafted": (drafted or {}).get("owner"), "reason": reason,
            "correct": bool(top) and top["rule"]["owner"] == truth,
            "confident_wrong": drafted is not None and drafted.get("owner") != truth}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, help="owner_suggest.py before #309 (default: git show 62489e6)")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    before_path = args.before
    if before_path is None:
        before_path = ROOT / "src" / ".runtime" / "309" / "owner_suggest_before.py"
        before_path.parent.mkdir(parents=True, exist_ok=True)
        before_path.write_text(subprocess.run(["git", "show", "62489e6:src/ap_eye/screening/owner_suggest.py"], cwd=ROOT,
                                              capture_output=True, text=True, encoding="utf-8", check=True).stdout,
                               encoding="utf-8")
    before = load_module(before_path)
    rows = []
    for app, (api_id, truth, config) in APPS.items():
        for share in SHARES:
            events = [to_event(record) for record in log(app, share)]
            for name, module in (("before", before), ("after", after)):
                rows.append({"app": app, "attack_share": share, "code": name, "truth": truth,
                             **_row(module, events, api_id, truth, config)})
    header = ("app", "attack_share", "code", "truth", "top", "items", "score", "status", "drafted", "reason", "correct",
              "confident_wrong")
    print("\t".join(header))
    for row in rows:
        print("\t".join(str(row[key]) for key in header))
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
