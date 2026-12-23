"""#308: score the owner field suggestion on the daily scenario logs of daily_scenario_308, with attack reads mixed in.

From src/:
    python -m ap_eye.research.owner_suggest_308 .runtime/308/<run> [--json out.json]

For each app folder in the run (access.log + labels.jsonl) and each attack share (0, 10, 30, 50% of the reads),
the log is cut by gateway request ID: every probe, setup and daily line is kept and the first k attack reads of
one seeded order are added, so a higher share holds the attack reads of a lower one. When the run has too few
attack reads for a share, daily reads are dropped (seeded) instead. Login lines are always kept.

The suggestion runs as the command line tool does, three times per cut:
* `given`: the `logins` rules of the app's configuration (its `owners` are not given);
* `found`: no rules, the login locations come from the log itself (#309 suggest_logins / inferred_logins);
* `none`: no login link at all.

The configuration is src/examples/ownership-<app>.json, or for VulnBank, which has none, its #289 collection
configuration. Each API's first candidate is compared with TRUTH: that configuration's owner fields plus the APIs
checked in the app sources (VulnShop cart, VulnBank own payment list and /me), equal-value aliases counting.
Output keeps field locations, counts and scores only, no values.

Detection before and after (#308, PR #326 review): the first stage's owner rule suspects a read whose response
owner differs from the login-linked requester (`owner_is_other` 1, ownership.mark_owners via
features.collector_events), when the API is switched to `owner_only` (#288). Per cut, `owner_is_other` is
computed with no ownership configuration (before), with the suggestion's draft of that same cut (after), with the
draft of the 0% cut (after_clean_draft) and with the app's full configuration (reference). The 0% draft was made
from daily reads that are also scored, so heldout() measures it again on a time split: the draft comes from the
first half of the daily reads, and only the later reads are scored. A BOLA read is a labelled attack read that succeeded (2xx)
and returned another user's object; NOT_BOLA lists the attack actions whose success returned only public objects.
A normal read is a daily read other than a login. Rates are per request; the window rule fires when any read of
the window is 1, so it can only alert more often, never less.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from ap_eye.collector.gateway import read_gateway_log
from ap_eye.screening import owner_suggest
from ap_eye.screening.features import collector_events

SRC = Path(__file__).resolve().parents[2]
SHARES = (0, 10, 30, 50)
MODES = ("given", "found", "none")
SEED = "308"
# Correct first candidates: (owner pointer, items pointer or None). From src/examples/ownership-*.json and the app sources.
TRUTH = {
    "memos": {
        "GET /api/memo": {("/creatorId", "/data"), ("/creator/id", "/data")},
        "GET /api/memo/{id}": {("/data/creatorId", None), ("/data/creator/id", None)},
        "GET /api/user/me": {("/data/id", None)},  # self endpoint: the user is the owner
    },
    "vulnshop": {
        "GET /api/users/{id}": {("/user/id", None)},
        "GET /api/orders/{id}": {("/order/user_id", None)},
        "GET /api/orders": {("/user_id", "/orders")},
        "GET /api/cart": {("/user_id", None)},
    },
    "vulnbank": {  # /debug_info/looked_up_by_merchant/id is the requester's own ID (12th section), not the owner
        "GET /api/v1/payments/merchant_id/{id}": {("/merchant_id", None), ("/merchant_id", "/payments")},
        "GET /api/v1/payments/{id}": {("/payment/merchant_id", None)},
        "GET /api/v1/payments": {("/merchant_id", "/payments")},
        "GET /api/v1/merchants/me": {("/merchant/id", None)},
    },
}
# The ownership configuration each app was run with: src/examples, else the #289 collection configuration.
ISSUE289_CONFIG = SRC.parent / "docs" / "dataset" / "issue289-development-v1" / "policy-observation-config.json"
CONFIG_NAMES = {"vulnbank": "vuln-bank"}
# Memos answers another user's private memo with 403 and a creatorId list with that user's public memos only.
NOT_BOLA = {"memos": {"list_other_memos"}}
PSEUDONYM_KEY = b"issue308-detection-pseudonym-key"  # in-memory comparison only, nothing is written with it


def load(folder: Path) -> tuple[list[str], dict]:
    lines = [line for line in (folder / "access.log").read_text(encoding="utf-8").splitlines() if line.strip()]
    labels = {}
    for line in (folder / "labels.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            label = json.loads(line)
            labels[label["request_id"]] = label
    missing = [rid for rid in (json.loads(line).get("request_id") for line in lines) if rid not in labels]
    if missing:  # every later lookup assumes a label per log line, so stop here and name the lines
        raise ValueError(f"{folder}: {len(missing)} log lines have no label in labels.jsonl, "
                         f"first request_id: {', '.join(map(str, missing[:5]))}")
    return lines, labels


def cut(lines: list[str], labels: dict, share: int, seed: str) -> tuple[list[str], dict]:
    """The log with `share`% of its reads (non-login daily and attack lines) being attack reads."""
    def kind(line: str) -> str:
        label = labels[json.loads(line)["request_id"]]
        if label["phase"] == "attack":
            return "attack"
        return "read" if label["phase"] == "daily" and label["action"] != "login" else "keep"
    kinds = [kind(line) for line in lines]
    attacks = [i for i, k in enumerate(kinds) if k == "attack"]
    reads = [i for i, k in enumerate(kinds) if k == "read"]
    random.Random(f"{seed}:attack").shuffle(attacks)
    random.Random(f"{seed}:read").shuffle(reads)
    if share == 0:
        chosen_attacks, chosen_reads = [], reads
    else:
        wanted = round(share * len(reads) / (100 - share))
        if wanted <= len(attacks):
            chosen_attacks, chosen_reads = attacks[:wanted], reads
        else:  # too few attack reads: keep them all and drop daily reads to reach the share
            chosen_attacks = attacks
            chosen_reads = reads[:round(len(attacks) * (100 - share) / share)]
    keep = set(chosen_attacks) | set(chosen_reads) | {i for i, k in enumerate(kinds) if k == "keep"}
    counts = {"daily_reads": len(chosen_reads), "attack_reads": len(chosen_attacks),
              "attack_share": round(100 * len(chosen_attacks) / max(1, len(chosen_attacks) + len(chosen_reads)), 1)}
    return [line for i, line in enumerate(lines) if i in keep], counts


def logins_found(events: list[dict]) -> dict | None:
    """The login rules the command line tool infers when none are given (owner_suggest.main)."""
    found = owner_suggest.suggest_logins(events)
    return owner_suggest.inferred_logins(events, found=found)


def detect(app: str, lines: list[str], labels: dict, config: dict | None, counted: set | None = None) -> dict:
    """Per-request owner rule outcome (`owner_is_other`) on BOLA and normal reads under one configuration.
    With `counted`, the other lines are context only (logins, earlier reads) and are not counted."""
    events, _ = read_gateway_log(lines)
    rows = collector_events(events, pseudonym_key=PSEUDONYM_KEY, ownership=config or {})
    counts = {"bola": 0, "bola_flagged": 0, "bola_unknown": 0, "normal": 0, "normal_flagged": 0, "normal_unknown": 0}
    for row in rows:
        label = labels[row["request_id"]]
        if label["action"] == "login" or label["phase"] not in ("daily", "attack"):
            continue
        if counted is not None and row["request_id"] not in counted:
            continue
        if label["phase"] == "attack":
            if not 200 <= row["status"] <= 299 or label["action"] in NOT_BOLA.get(app, ()):
                continue  # a denied or public-only attempt: no BOLA happened
            kind = "bola"
        else:
            kind = "normal"
        counts[kind] += 1
        counts[f"{kind}_flagged"] += row["owner_is_other"] == 1
        counts[f"{kind}_unknown"] += row["owner_is_other"] not in (0, 1)
    counts["detection"] = round(counts["bola_flagged"] / counts["bola"], 3) if counts["bola"] else None
    counts["false_alarm"] = round(counts["normal_flagged"] / counts["normal"], 3) if counts["normal"] else None
    return counts


def score(app: str, lines: list[str], labels: dict, config: dict | None) -> dict:
    events, _ = read_gateway_log(lines)
    report = owner_suggest.rank(events, ownership=config)
    drafted, review = owner_suggest.draft(report["apis"], config, events=events)
    reasons = {item["api_id"]: item["reason"] for item in review}
    truth = TRUTH.get(app, {})
    apis = []
    for api in report["apis"]:
        first = api["candidates"][0] if api["candidates"] else None
        rule = first["rule"] if first else None
        correct = None
        if api["api_id"] in truth and rule:
            correct = (rule.get("owner"), rule.get("items")) in truth[api["api_id"]]
        drafted_rule = drafted["owners"].get(api["api_id"])
        apis.append({"api_id": api["api_id"], "status": api["status"], "actors": api["actors"], "reads": api["reads"],
                     "first": rule, "score": round(first["score"], 3) if first else None,
                     "notes": first["notes"] if first else [], "correct": correct,
                     "same_value": first.get("same_value", []) if first else [],
                     "in_draft": drafted_rule is not None,
                     "draft_correct": (None if drafted_rule is None or api["api_id"] not in truth else
                                       (drafted_rule.get("owner"), drafted_rule.get("items")) in truth[api["api_id"]]),
                     "review": reasons.get(api["api_id"])})
    scored = [a for a in apis if a["api_id"] in truth]
    return {"apis": apis, "hidden": report["hidden"],
            "truth_apis": len(truth), "scored": len(scored),
            "first_correct": sum(1 for a in scored if a["correct"]),
            "draft_correct": sum(1 for a in scored if a["draft_correct"]),
            "draft_wrong": sum(1 for a in apis if a["draft_correct"] is False),
            "logins": sorted((config or {}).get("logins", {})),
            "after": detect(app, lines, labels, drafted), "draft_config": drafted}


def heldout(app: str, lines: list[str], labels: dict, given: dict | None, full: dict | None, seed: str) -> dict:
    """Suggest on the first half of the daily use (no attack reads), detect on the second half only.

    The log is cut at the median daily read in time. The draft comes from the earlier lines without attack reads;
    the later lines are cut to each attack share as in cut(). The earlier lines stay in the detection log as
    context (logins link requesters to users), but only the later reads are counted, so no read that shaped the
    draft is scored.
    """
    ids = [json.loads(line)["request_id"] for line in lines]
    daily = [i for i, rid in enumerate(ids) if labels[rid]["phase"] == "daily" and labels[rid]["action"] != "login"]
    middle = daily[len(daily) // 2]
    early = [line for i, line in enumerate(lines) if i < middle and labels[ids[i]]["phase"] != "attack"]
    later = lines[middle:]
    events, _ = read_gateway_log(early)
    out = {"train_daily_reads": len(daily) // 2}
    for mode, config in (("given", given), ("found", logins_found(events)), ("none", None)):
        if mode == "given" and given is None:
            continue
        report = owner_suggest.rank(events, ownership=config)
        drafted, _ = owner_suggest.draft(report["apis"], config, events=events)
        out[mode] = {"draft_apis": sorted(drafted["owners"]), "draft_config": drafted, "shares": {}}
        for share in SHARES:
            part, counts = cut(later, labels, share, seed)
            counted = {json.loads(line)["request_id"] for line in part}
            out[mode]["shares"][str(share)] = {**counts, "after": detect(app, early + part, labels, drafted, counted)}
    out["reference"] = {}
    for share in SHARES:
        part, counts = cut(later, labels, share, seed)
        counted = {json.loads(line)["request_id"] for line in part}
        out["reference"][str(share)] = {**counts, "after": detect(app, early + part, labels, full, counted) if full else None}
    return out


def example_config(app: str) -> dict | None:
    example = SRC / "examples" / f"ownership-{app}.json"
    if example.exists():
        return json.loads(example.read_text(encoding="utf-8"))
    collected = json.loads(ISSUE289_CONFIG.read_text(encoding="utf-8")) if ISSUE289_CONFIG.exists() else {}
    return collected.get(CONFIG_NAMES.get(app, app))


def run(root: Path, seed: str) -> dict:
    out = {"run": root.name, "seed": seed, "apps": {}}
    for folder in sorted(p for p in root.iterdir() if (p / "labels.jsonl").exists()):
        app = folder.name
        lines, labels = load(folder)
        full = example_config(app)
        given = {"logins": full["logins"]} if full else None
        out["apps"][app] = {}
        clean = {}  # mode -> the draft of the 0% cut, applied to every cut below ("after (0% draft)")
        for share in SHARES:
            part, counts = cut(lines, labels, share, seed)
            events, _ = read_gateway_log(part)
            out["apps"][app][str(share)] = {**counts,
                                            "before": detect(app, part, labels, None),
                                            "reference": detect(app, part, labels, full) if full else None,
                                            "given": score(app, part, labels, given) if given else None,
                                            "found": score(app, part, labels, logins_found(events)),
                                            "none": score(app, part, labels, None)}
            item = out["apps"][app][str(share)]
            for mode in MODES:
                if item[mode] is None:
                    continue
                if share == 0:
                    clean[mode] = item[mode]["draft_config"]
                item[mode]["after_clean_draft"] = detect(app, part, labels, clean[mode])
        out["heldout"] = out.get("heldout", {})
        out["heldout"][app] = heldout(app, lines, labels, given, full, seed)
    return out


def _rate(d: dict | None) -> str:
    if d is None:
        return "-"
    return (f"BOLA {d['bola_flagged']:>3}/{d['bola']:<3} (unknown {d['bola_unknown']:>3})  "
            f"normal {d['normal_flagged']:>3}/{d['normal']:<3} (unknown {d['normal_unknown']:>3})")


def show(result: dict) -> None:
    for app, shares in result["apps"].items():
        print(f"== {app}: suggestion on each cut")
        print("share  mode   attack/daily  first ok  draft ok  draft wrong  logins")
        for share, item in shares.items():
            for mode in MODES:
                s = item[mode]
                if s is None:
                    continue
                print(f"{share:>4}%  {mode:<5}  {item['attack_reads']:>3}/{item['daily_reads']:<3}       "
                      f"{s['first_correct']}/{s['truth_apis']}       {s['draft_correct']}/{s['truth_apis']}       "
                      f"{s['draft_wrong']}          {','.join(s['logins']) or '-'}")
        print(f"== {app}: owner rule on each cut (flagged/total)")
        for share, item in shares.items():
            rows = [("before", item["before"])]
            for mode in MODES:
                if item[mode] is not None:
                    rows += [(f"same-cut draft ({mode})", item[mode]["after"]),
                             (f"0% draft ({mode})", item[mode]["after_clean_draft"])]
            rows.append(("reference", item["reference"]))
            for name, d in rows:
                print(f"{share:>4}%  {name:<24} {_rate(d)}")
        held = result["heldout"][app]
        print(f"== {app}: held out (draft from the first {held['train_daily_reads']} daily reads, scored on later reads)")
        for mode in MODES:
            if mode in held:
                print(f"  {mode} draft: {', '.join(held[mode]['draft_apis']) or '-'}")
        for share in map(str, SHARES):
            for mode in MODES:
                if mode in held:
                    d = held[mode]["shares"][share]
                    print(f"{share:>4}%  {mode:<24} {d['attack_reads']:>3}/{d['daily_reads']:<3} {_rate(d['after'])}")
            print(f"{share:>4}%  {'reference':<24}         {_rate(held['reference'][share]['after'])}")
        for share, item in shares.items():
            for mode in MODES:
                s = item[mode]
                if s is None:
                    continue
                for a in s["apis"]:
                    rule = a["first"] or {}
                    where = (rule.get("items", "") + rule.get("owner", "")) or "-"
                    print(f"  {share:>2}% {mode:<5} {a['api_id']:<22} {a['status']:<20} {where:<22} {a['score']} "
                          f"ok={a['correct']} draft={a['in_draft']} review={a['review']} notes={','.join(a['notes'])}"
                          + (f" same_value={a['same_value']}" if a["same_value"] else ""))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path, help="a run folder of daily_scenario_308 (src/.runtime/308/<run>)")
    parser.add_argument("--seed", default=SEED)
    parser.add_argument("--json", type=Path, help="also write the full result here")
    args = parser.parse_args(argv)
    result = run(args.run, args.seed)
    show(result)
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
