"""SQLite store for the API inventory: one row per API ID."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

SOURCES = ("openapi", "traffic")

SCHEMA = """
CREATE TABLE IF NOT EXISTS apis (
    api_id     TEXT PRIMARY KEY,
    host       TEXT NOT NULL DEFAULT '',
    method     TEXT NOT NULL,
    path       TEXT NOT NULL,
    schema     TEXT,
    sources    TEXT NOT NULL,
    first_seen TEXT,
    last_seen  TEXT,
    status     TEXT
)
"""


def connect(path: str = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    return conn


def api_id(method: str, path: str, host: str = "") -> str:
    # ponytail: host only appears when known, so single-host IDs stay "GET /path" like the pipeline uses
    return f"{method.upper()} {host}{path}"


def to_utc(value: str) -> str:
    """ISO 8601 with a timezone -> ``YYYY-MM-DDTHH:MM:SSZ``, so stored text order is time order."""
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError(f"timestamp has no timezone: {value}")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def upsert_api(conn: sqlite3.Connection, method: str, path: str, source: str, *,
               host: str = "", schema: dict | None = None, seen_at: str | None = None) -> str:
    """Add or update one API. ``seen_at`` is ISO 8601 with a timezone; it is stored in UTC."""
    if source not in SOURCES:
        raise ValueError(f"unknown source: {source}")
    if seen_at is not None:
        seen_at = to_utc(seen_at)
    key = api_id(method, path, host)
    with conn:
        row = conn.execute("SELECT * FROM apis WHERE api_id = ?", (key,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO apis (api_id, host, method, path, schema, sources, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (key, host, method.upper(), path, json.dumps(schema) if schema else None, json.dumps([source]), seen_at, seen_at),
            )
            return key
        sources = sorted(set(json.loads(row["sources"])) | {source})
        seen = [value for value in (row["first_seen"], row["last_seen"], seen_at) if value]
        conn.execute(
            "UPDATE apis SET schema = ?, sources = ?, first_seen = ?, last_seen = ? WHERE api_id = ?",
            (json.dumps(schema) if schema else row["schema"], json.dumps(sources),
             min(seen) if seen else None, max(seen) if seen else None, key),
        )
    return key


def _to_dict(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["schema"] = json.loads(item["schema"]) if item["schema"] else None
    item["sources"] = json.loads(item["sources"])
    return item


def get_api(conn: sqlite3.Connection, key: str) -> dict | None:
    row = conn.execute("SELECT * FROM apis WHERE api_id = ?", (key,)).fetchone()
    return _to_dict(row) if row else None


def list_apis(conn: sqlite3.Connection) -> list[dict]:
    return [_to_dict(row) for row in conn.execute("SELECT * FROM apis ORDER BY api_id")]
