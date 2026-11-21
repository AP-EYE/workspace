"""Immutable ARTEX HTTP attempt events, separate from scanner judgments."""

from __future__ import annotations

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect


KIND = "artex_request_event"


def append(dsn: str, run_id: str, username: str, event: dict) -> None:
    """Commit each phase before allowing the next step of the HTTP request."""
    phase = event["phase"]
    if phase not in {"attempt_started", "response_received", "transport_error"}:
        raise ValueError("invalid request event phase")
    payload = {**event, "run_id": run_id}
    key = f"{run_id}:request:{event['correlation_id']}:{phase}"
    with connect(dsn) as conn:
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,%s,%s,%s)",
                     (key, KIND, username, Jsonb(payload)))


def list_for_run(conn, run_id: str) -> list[dict]:
    return [row["payload"] for row in conn.execute(
        "SELECT payload FROM ops_records WHERE kind=%s AND payload->>'run_id'=%s "
        "ORDER BY at,id", (KIND, run_id))]
