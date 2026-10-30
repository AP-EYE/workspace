"""운영 화면(#80) 계정·세션·감사 이력. 표는 인벤토리와 같은 PostgreSQL에 둔다.

비밀번호는 표준 라이브러리 scrypt로 해시하고, 세션 토큰은 해시만 저장한다(DB가 새도 세션을 쓸 수 없게).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

ROLES = {"viewer": 1, "analyst": 2, "admin": 3}  # 숫자가 클수록 권한이 넓다
SESSION_HOURS = 12
MIN_PASSWORD = 10
SCRYPT = {"n": 2**14, "r": 8, "p": 1}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'analyst', 'viewer')),
    disabled      BOOLEAN NOT NULL DEFAULT false,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id       BIGSERIAL PRIMARY KEY,
    at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    username TEXT,
    action   TEXT NOT NULL,
    target   TEXT,
    result   TEXT NOT NULL,
    detail   JSONB
);
CREATE TABLE IF NOT EXISTS ops_records (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    username TEXT NOT NULL,
    payload JSONB NOT NULL,
    at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


def ensure_schema(conn) -> None:
    conn.execute(SCHEMA)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p))
    except ValueError:
        return False
    return hmac.compare_digest(actual.hex(), digest)


def create_user(conn, username: str, password: str, role: str) -> None:
    if role not in ROLES:
        raise ValueError(f"role must be one of {sorted(ROLES)}")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"password must be at least {MIN_PASSWORD} characters")
    if not username.strip():
        raise ValueError("username is empty")
    conn.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)",
                 (username.strip(), hash_password(password), role))


# 없는 계정도 같은 시간이 걸리게 이 해시와 비교한다(계정 존재 여부를 응답 시간으로 알 수 없게)
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def authenticate(conn, username: str, password: str) -> dict | None:
    row = conn.execute("SELECT username, password_hash, role, disabled FROM users WHERE username = %s",
                       (username,)).fetchone()
    ok = verify_password(password, row["password_hash"] if row else _DUMMY_HASH)
    if not row or not ok or row["disabled"]:
        return None
    return {"username": row["username"], "role": row["role"]}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, username: str) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)
    conn.execute("INSERT INTO sessions (token_hash, username, expires_at) VALUES (%s, %s, %s)",
                 (_token_hash(token), username, expires))
    return token


def session_user(conn, token: str | None) -> dict | None:
    """유효한 세션의 사용자. 만료됐거나 계정이 꺼졌으면 None."""
    if not token:
        return None
    row = conn.execute(
        "SELECT u.username, u.role FROM sessions s JOIN users u USING (username) "
        "WHERE s.token_hash = %s AND s.expires_at > now() AND NOT u.disabled", (_token_hash(token),)).fetchone()
    return dict(row) if row else None


def end_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_token_hash(token),))


def allowed(user: dict | None, role: str) -> bool:
    return bool(user) and ROLES[user["role"]] >= ROLES[role]


def audit(conn, username: str | None, action: str, result: str, target: str | None = None, detail: dict | None = None) -> None:
    conn.execute("INSERT INTO audit_log (username, action, target, result, detail) VALUES (%s, %s, %s, %s, %s)",
                 (username, action, target, result, Jsonb(detail) if detail is not None else None))


def list_audit(conn, limit: int = 100) -> list[dict]:
    rows = conn.execute("SELECT at, username, action, target, result, detail FROM audit_log ORDER BY id DESC LIMIT %s", (limit,))
    return [{**row, "at": row["at"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")} for row in rows]
