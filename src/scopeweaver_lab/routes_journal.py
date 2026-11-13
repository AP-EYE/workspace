"""Write-ahead identities for attempts that may never produce a terminal row."""

import json
from datetime import datetime, timezone

from .lab import save


def attempt_path(output, row):
    base = output.parent if output.name == "runs" else output
    return base / "attempts" / f"{row['mode']}-{row['repeat']}-{row['case_id']}-{row['route']}.json"


def begin_attempt(output, row):
    path = attempt_path(output, row)
    path.parent.mkdir(parents=True, exist_ok=True)
    value = {k: row[k] for k in ("run_id", "mode", "repeat", "case_id", "route")}
    value.update(state="started", started_at=datetime.now(timezone.utc).isoformat())
    # Exclusive create: a crash cannot silently renew an old attempt's budget.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
    return value


def finish_attempt(output, row):
    path = attempt_path(output, row)
    value = json.loads(path.read_text(encoding="utf-8"))
    if value["run_id"] != row["run_id"]:
        raise ValueError("Attempt identity changed")
    value.update(state="failed" if row.get("failure") else "terminal",
                 failure=row.get("failure"), finished_at=datetime.now(timezone.utc).isoformat())
    save(path, value)
