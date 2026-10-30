"""API 인벤토리 PostgreSQL 저장소. API ID 하나가 한 행이다.

접속 문자열은 인자나 ``AP_EYE_DATABASE_URL``로 받는다. 로컬 DB는 ``src/docker-compose.yml``로 띄운다.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SOURCES = ("openapi", "traffic")

SCHEMA = """
CREATE TABLE IF NOT EXISTS apis (
    api_id     TEXT PRIMARY KEY,
    host       TEXT NOT NULL DEFAULT '',
    method     TEXT NOT NULL,
    path       TEXT NOT NULL,
    schema     JSONB,
    sources    TEXT[] NOT NULL,
    first_seen TIMESTAMPTZ,
    last_seen  TIMESTAMPTZ,
    status     TEXT
)
"""

# 한 문장으로 처리해, 수집기 여러 개가 동시에 써도 서로의 출처·관측 시각을 덮어쓰지 않는다.
# LEAST/GREATEST는 NULL을 건너뛰므로, 명세에만 있는 행은 트래픽이 올 때까지 관측 시각이 비어 있다.
UPSERT = """
INSERT INTO apis (api_id, host, method, path, schema, sources, first_seen, last_seen)
VALUES (%(api_id)s, %(host)s, %(method)s, %(path)s, %(schema)s, ARRAY[%(source)s], %(seen_at)s, %(seen_at)s)
ON CONFLICT (api_id) DO UPDATE SET
    schema     = COALESCE(EXCLUDED.schema, apis.schema),
    sources    = ARRAY(SELECT DISTINCT unnest(apis.sources || EXCLUDED.sources) ORDER BY 1),
    first_seen = LEAST(apis.first_seen, EXCLUDED.first_seen),
    last_seen  = GREATEST(apis.last_seen, EXCLUDED.last_seen)
"""


# 대조(#71)할 때마다 출처로 다시 매긴다. 그 사이에 들어온 트래픽은 다음 대조 때 반영된다
STATUS = """
UPDATE apis SET status = CASE
    WHEN 'openapi' = ANY(sources) AND 'traffic' = ANY(sources) THEN 'both'
    WHEN 'openapi' = ANY(sources) THEN 'spec_only'
    ELSE 'traffic_only'
END
"""


def connect(dsn: str | None = None) -> psycopg.Connection:
    dsn = dsn or os.environ.get("AP_EYE_DATABASE_URL")
    if not dsn:
        raise ValueError("no database: pass dsn or set AP_EYE_DATABASE_URL")
    conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True)
    conn.execute(SCHEMA)
    return conn


def api_id(method: str, path: str, host: str = "") -> str:
    # ponytail: 호스트를 알 때만 붙인다. 단일 호스트에서는 파이프라인과 같은 "GET /path"를 유지한다
    return f"{method.upper()} {host}{path}"


def parse_time(value: str) -> datetime:
    """시간대가 있는 ISO 8601만 받는다. 시간대 없는 값은 DB가 시간대를 추측하게 되므로 거부한다."""
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError(f"timestamp has no timezone: {value}")
    return moment


def upsert_api(conn: psycopg.Connection, method: str, path: str, source: str, *,
               host: str = "", schema: dict | None = None, seen_at: str | None = None) -> str:
    """API 하나를 추가하거나 갱신한다. 출처는 합치고, 관측 구간은 넓히고, 스키마가 없으면 기존 값을 둔다."""
    if source not in SOURCES:
        raise ValueError(f"unknown source: {source}")
    key = api_id(method, path, host)
    conn.execute(UPSERT, {
        "api_id": key, "host": host, "method": method.upper(), "path": path,
        "schema": Jsonb(schema) if schema else None, "source": source,
        "seen_at": parse_time(seen_at) if seen_at else None,
    })
    return key


def refresh_status(conn: psycopg.Connection) -> None:
    """모든 행의 status를 출처로 다시 매긴다: spec_only, traffic_only, both."""
    conn.execute(STATUS)


def _utc(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _to_dict(row: dict) -> dict:
    return {**row, "first_seen": _utc(row["first_seen"]), "last_seen": _utc(row["last_seen"])}


def get_api(conn: psycopg.Connection, key: str) -> dict | None:
    row = conn.execute("SELECT * FROM apis WHERE api_id = %s", (key,)).fetchone()
    return _to_dict(row) if row else None


def list_apis(conn: psycopg.Connection) -> list[dict]:
    return [_to_dict(row) for row in conn.execute("SELECT * FROM apis ORDER BY api_id")]
