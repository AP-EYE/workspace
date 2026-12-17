"""API 인벤토리 PostgreSQL 저장소. API ID 하나가 한 행이다.

접속 문자열은 인자나 ``AP_EYE_DATABASE_URL``로 받는다. 로컬 DB는 ``src/docker-compose.yml``로 띄운다.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SOURCES = ("openapi", "traffic")
CONNECT_TIMEOUT = 5  # 초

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


# 운영자가 화면(#73)에서 채우는 값. 수집·대조는 이 열을 건드리지 않는다
OPERATOR_SCHEMA = """
ALTER TABLE apis ADD COLUMN IF NOT EXISTS owner TEXT;
ALTER TABLE apis ADD COLUMN IF NOT EXISTS criticality TEXT;
ALTER TABLE apis ADD COLUMN IF NOT EXISTS sensitive_data TEXT[] NOT NULL DEFAULT '{}'
"""
CRITICALITY = ("high", "medium", "low")

# 변경 이력(#72). change: added, changed, removed(명세), observed(트래픽에서 처음 봄), gone(사라짐)
HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS api_changes (
    id     BIGSERIAL PRIMARY KEY,
    at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    api_id TEXT NOT NULL,
    change TEXT NOT NULL,
    source TEXT NOT NULL,
    detail JSONB
)
"""

# 마지막 관측 뒤 이만큼 지나면 사라짐으로 본다. 설정: AP_EYE_GONE_AFTER_DAYS
GONE_AFTER_DAYS = 30

# 사라짐은 한 번만 남긴다. 그 뒤 다시 관측되고 또 끊기면 새로 남긴다
GONE = """
INSERT INTO api_changes (at, api_id, change, source, detail)
SELECT %(now)s, a.api_id, 'gone', 'traffic', jsonb_build_object('last_seen', a.last_seen)
FROM apis a
WHERE a.last_seen < %(cutoff)s
  AND NOT EXISTS (SELECT 1 FROM api_changes c WHERE c.api_id = a.api_id AND c.change = 'gone' AND c.at >= a.last_seen)
RETURNING api_id
"""

# 대조(#71)할 때마다 출처로 다시 매긴다. 그 사이에 들어온 트래픽은 다음 대조 때 반영된다
STATUS = """
UPDATE apis SET status = CASE
    WHEN 'openapi' = ANY(sources) AND 'traffic' = ANY(sources) THEN 'both'
    WHEN 'openapi' = ANY(sources) THEN 'spec_only'
    ELSE 'traffic_only'
END
"""


def connect(dsn: str | None = None, *, initialize: bool = True) -> psycopg.Connection:
    dsn = dsn or os.environ.get("AP_EYE_DATABASE_URL")
    if not dsn:
        raise ValueError("no database: pass dsn or set AP_EYE_DATABASE_URL")
    # 제한이 없으면 꺼진 DB에 붙을 때 Windows에서 2분 넘게 멈춘다(실측 130초)
    conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True, connect_timeout=CONNECT_TIMEOUT)
    if initialize:
        conn.execute(SCHEMA)
        conn.execute(HISTORY_SCHEMA)
        conn.execute(OPERATOR_SCHEMA)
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


def annotate_api(conn: psycopg.Connection, key: str, *, owner: str = "", criticality: str = "",
                 sensitive_data: list[str] = ()) -> dict | None:
    """운영자 입력(소유자, 중요도, 민감 데이터 종류)을 저장한다. 빈 값은 지운다. 없는 API면 None."""
    if criticality and criticality not in CRITICALITY:
        raise ValueError(f"criticality must be one of {CRITICALITY}")
    kinds = sorted({kind.strip() for kind in sensitive_data if kind.strip()})
    conn.execute("UPDATE apis SET owner = %s, criticality = %s, sensitive_data = %s WHERE api_id = %s",
                 (owner.strip() or None, criticality or None, kinds, key))
    return get_api(conn, key)


def remove_source(conn: psycopg.Connection, key: str, source: str) -> None:
    """출처 하나를 뺀다. 남은 출처가 없으면 행을 지운다(이력은 api_changes에 남는다)."""
    conn.execute("UPDATE apis SET sources = array_remove(sources, %s) WHERE api_id = %s", (source, key))
    conn.execute("DELETE FROM apis WHERE api_id = %s AND cardinality(sources) = 0", (key,))


def record_change(conn: psycopg.Connection, key: str, change: str, source: str, detail: dict | None = None) -> None:
    conn.execute("INSERT INTO api_changes (api_id, change, source, detail) VALUES (%s, %s, %s, %s)",
                 (key, change, source, Jsonb(detail) if detail is not None else None))


def mark_gone(conn: psycopg.Connection, now: datetime | None = None, after_days: float | None = None) -> list[str]:
    """마지막 관측 뒤 after_days(기본 AP_EYE_GONE_AFTER_DAYS, 없으면 30일)가 지난 API를 사라짐으로 남긴다."""
    now = now or datetime.now(timezone.utc)
    days = after_days if after_days is not None else float(os.environ.get("AP_EYE_GONE_AFTER_DAYS", GONE_AFTER_DAYS))
    rows = conn.execute(GONE, {"now": now, "cutoff": now - timedelta(days=days)}).fetchall()
    return sorted(row["api_id"] for row in rows)


def list_changes(conn: psycopg.Connection, key: str | None = None) -> list[dict]:
    query = "SELECT api_id, change, source, detail, at FROM api_changes"
    rows = conn.execute(query + (" WHERE api_id = %s" if key else "") + " ORDER BY id", (key,) if key else ())
    return [{**row, "at": _utc(row["at"])} for row in rows]


def _utc(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _to_dict(row: dict) -> dict:
    return {**row, "first_seen": _utc(row["first_seen"]), "last_seen": _utc(row["last_seen"])}


def get_api(conn: psycopg.Connection, key: str) -> dict | None:
    row = conn.execute("SELECT * FROM apis WHERE api_id = %s", (key,)).fetchone()
    return _to_dict(row) if row else None


def list_apis(conn: psycopg.Connection) -> list[dict]:
    return [_to_dict(row) for row in conn.execute("SELECT * FROM apis ORDER BY api_id")]
