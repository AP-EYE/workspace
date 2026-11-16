"""Host-controlled, persistent call budget at the isolated model ingress.

The Worker can reach the inference proxy, never the budget control database.
Admitted upstream attempts (including failures) consume the same run budget.
This counts calls, not tokens, and does not cancel an already admitted call.
"""

import http.client
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


DEFAULT_MAX_LLM_CALLS = 10_000
BUDGET_PATH = Path("/work/model-budget.sqlite3")
INFERENCE_PATHS = frozenset({"/v1/chat/completions", "/v1/completions", "/completion",
                             "/v1/embeddings", "/embeddings", "/embedding"})
READ_PATHS = frozenset({"/health", "/v1/models"})


def validate_limit(value):
    if type(value) is not int or not 1 <= value <= 1_000_000_000:
        raise ValueError("max_llm_calls must be an integer in 1..1000000000")
    return value


class ModelCallBudget:
    def __init__(self, path=BUDGET_PATH):
        self.path = str(path)
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY, max_calls INTEGER NOT NULL,
                admitted INTEGER NOT NULL DEFAULT 0, denied INTEGER NOT NULL DEFAULT 0,
                denied_limit INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS current_run (singleton INTEGER PRIMARY KEY CHECK(singleton=1), run_id TEXT)")

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def arm(self, run_id, max_calls=DEFAULT_MAX_LLM_CALLS, *, enabled=True):
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{24}", run_id):
            raise ValueError("Expected a host-generated run ID")
        validate_limit(max_calls)
        if type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Even the host cannot reset/reopen an old run by reusing its ID.
            if db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone():
                raise ValueError("Model budget already exists for this run")
            db.execute("UPDATE runs SET active=0")
            db.execute("INSERT INTO runs(run_id,max_calls,active) VALUES(?,?,?)", (run_id, max_calls, int(enabled)))
            db.execute("INSERT OR REPLACE INTO current_run VALUES(1,?)", (run_id,))
        return self.snapshot(run_id)

    def admit(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT r.run_id,r.max_calls,r.admitted,r.active FROM runs r
                JOIN current_run c ON c.run_id=r.run_id WHERE c.singleton=1""").fetchone()
            if row is None:
                return False, "llm_run_not_active"
            run_id, limit, admitted, active = row
            allowed = bool(active) and admitted < limit
            column = "admitted" if allowed else "denied"
            db.execute(f"UPDATE runs SET {column}={column}+1 WHERE run_id=?", (run_id,))
            if active and not allowed:
                db.execute("UPDATE runs SET denied_limit=denied_limit+1 WHERE run_id=?", (run_id,))
            return allowed, None if allowed else ("llm_call_budget_exceeded" if active else "llm_run_not_active")

    def close(self, run_id):
        with self.connect() as db:
            if db.execute("UPDATE runs SET active=0 WHERE run_id=?", (run_id,)).rowcount != 1:
                raise ValueError("Unknown model budget")
        return self.snapshot(run_id)

    def snapshot(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT max_calls,admitted,denied,active,denied_limit FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown model budget")
        return {"run_id": run_id, "max_calls": row[0], "admitted_calls": row[1],
                "denied_calls": row[2], "active": bool(row[3]), "limit_denials": row[4],
                "counting": "upstream_attempts_including_failures; not token accounting"}


def make_handler(budget, *, upstream_port=11434):
    class ModelProxy(BaseHTTPRequestHandler):
        def reply(self, status, raw, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def reject(self, status, code):
            self.reply(status, json.dumps({"error": {"code": code, "message": code}}).encode())

        def forward(self):
            self.connection.settimeout(10)
            is_inference = self.command == "POST" and self.path in INFERENCE_PATHS
            if not is_inference and not (self.command == "GET" and self.path in READ_PATHS):
                self.reject(403, "model_endpoint_not_allowed")
                return
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
                self.reject(400, "invalid_model_request")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 4 * 1024 * 1024 or (is_inference and length == 0) or (not is_inference and length):
                    raise ValueError
                body = self.rfile.read(length) if length else None
                if length and len(body) != length:
                    raise ValueError
            except (ValueError, OSError):
                self.reject(400, "invalid_model_request")
                return
            if is_inference:
                try:
                    allowed, reason = budget.admit()
                except sqlite3.Error:
                    self.reject(503, "model_budget_unavailable")
                    return
                if not allowed:
                    self.reject(429 if reason == "llm_call_budget_exceeded" else 409, reason)
                    return
            upstream = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=600)
            try:
                upstream.request(self.command, self.path, body, {"Content-Type": "application/json"})
                response = upstream.getresponse()
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ValueError("oversized model response")
                self.reply(response.status, raw, response.getheader("Content-Type", "application/json"))
            except (OSError, http.client.HTTPException, ValueError):
                self.reject(502, "model_upstream_failed")
            finally:
                upstream.close()

        do_POST = do_GET = do_PUT = do_PATCH = do_DELETE = forward

        def log_message(self, *_):
            pass  # Never log prompts, responses or authentication values.

    return ModelProxy


def start_model_proxy():
    server = ThreadingHTTPServer(("127.0.0.1", 11435), make_handler(ModelCallBudget()))
    threading.Thread(target=server.serve_forever, daemon=True, name="model-call-budget").start()
    return server
