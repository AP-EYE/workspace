"""Per-request boundary. No proxy, redirect, cookie jar or automatic retry."""

from __future__ import annotations

import http.client
import json
import os
import socket
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone

from ..targets import TargetConfig, identifier


class ScopeDenied(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"SCAN_GUARD_DENY reason={reason}")


def deny(reason: str) -> None:
    print(f"SCAN_GUARD_DENY reason={reason}", flush=True)
    raise ScopeDenied(reason)


class ScanBoundary:
    def __init__(self, config: TargetConfig, *, approved: bool = False,
                 environ: Mapping[str, str] | None = None, on_request_event=None):
        if not approved:
            deny("approval_required")
        self.config = config
        self._lock = threading.Lock()
        self._requests = 0
        self._cancelled = threading.Event()
        self._next_request = 0.0
        self._deadline = time.monotonic() + config.max_duration_seconds
        self.on_request_event = on_request_event
        environment = os.environ if environ is None else environ
        self._headers = {}
        self._secrets = []
        credentials = set()
        for account in config.accounts:
            secret = environment.get(account.auth_env)
            if (not secret or not isinstance(secret, str) or len(secret) > 8192
                    or any(ord(c) < 32 or ord(c) > 126 for c in secret)):
                raise ValueError(f"Missing or invalid credential environment variable: {account.auth_env}")
            if secret in credentials:
                raise ValueError("Distinct test accounts must not use the same credential")
            credentials.add(secret)
            self._secrets.append(secret)
            if account.auth_type == "cookie":
                self._headers[account.name] = {"Cookie": secret}
                self._secrets.extend(part.split("=", 1)[1].strip() for part in secret.split(";")
                                     if "=" in part and part.split("=", 1)[1].strip())
            elif account.auth_type == "merchant_api_key":
                self._headers[account.name] = {"X-Merchant-Api-Key": secret}
            else:
                scheme = "Bearer" if account.auth_type == "bearer" else "Token"
                self._headers[account.name] = {"Authorization": f"{scheme} {secret}"}

    @property
    def requests_sent(self) -> int:
        return self._requests

    @property
    def remaining_seconds(self) -> float:
        """The same deadline used by read(); inspecting it never renews it."""
        return max(0.0, self._deadline - time.monotonic())

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        # Wake rate-limit waits immediately, then drain the current request.
        self._cancelled.set()
        with self._lock:
            pass

    def read(self, api_key: str, object_id: str | int, account: str, *, method: str = "GET") -> dict:
        """Callers select approved entries, never arbitrary URLs or headers."""
        with self._lock:
            if self._cancelled.is_set():
                deny("run_cancelled")
            wait = max(0, self._next_request - time.monotonic())
            if self._cancelled.wait(min(wait, self.remaining_seconds)):
                deny("run_cancelled")
            api = next((a for a in self.config.apis if a.key == api_key), None)
            if method != "GET":
                deny("method_not_allowed")
            try:
                key = identifier(object_id)
            except ValueError:
                deny("target_out_of_scope")
            obj = next((o for o in api.objects if identifier(o.object_id) == key), None) if api else None
            if obj is None:
                deny("target_out_of_scope")
            if account not in (obj.owner_account, *obj.reader_accounts):
                deny("account_not_approved")
            if self._requests >= self.config.max_requests:
                deny("request_budget_exceeded")
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                deny("time_budget_exceeded")
            correlation_id = uuid.uuid4().hex
            request_event = {
                "version": "artex-request-event/1", "correlation_id": correlation_id,
                "api_key": api.key, "api_id": api.api_id,
                "object_id": self.redact(obj.object_id), "owner_account": obj.owner_account,
                "account": account, "method": "GET",
                "path": self.redact(api.request_path(obj.object_id).split("?", 1)[0]),
            }
            # Persistence errors here must stop admission, never be translated into
            # a target transport error by the HTTP exception handler below.
            if self.on_request_event is not None:
                self.on_request_event({**request_event, "phase": "attempt_started",
                                       "at": datetime.now(timezone.utc).isoformat()})
            self._next_request = time.monotonic() + self.config.request_interval_ms / 1000
            self._requests += 1  # Failed transport attempts consume the budget too.
            connection_type = http.client.HTTPSConnection if self.config.https else http.client.HTTPConnection
            connection = connection_type(self.config.host, self.config.port,
                                         timeout=min(self.config.timeout_seconds, remaining))
            active_socket = [None]
            def abort() -> None:
                sock = connection.sock or active_socket[0]
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
            deadline_timer = threading.Timer(remaining, abort)
            deadline_timer.daemon = True
            deadline_timer.start()
            result = {"account": account, "status": None, "body": None, "error": None,
                      "correlation_id": correlation_id}
            try:
                connection.request("GET", api.request_path(obj.object_id),
                                   headers={**self._headers[account], "Accept": "application/json",
                                            "X-Request-ID": correlation_id})
                active_socket[0] = connection.sock
                response = connection.getresponse()
                result["status"] = response.status
                if 300 <= response.status < 400:
                    result["error"] = "redirect_blocked"
                elif response.status == 200:
                    raw = response.read(self.config.max_response_bytes + 1)
                    if len(raw) > self.config.max_response_bytes:
                        result["error"] = "response_too_large"
                    else:
                        try:
                            result["body"] = json.loads(raw)
                        except (ValueError, UnicodeError, RecursionError):
                            result["error"] = "invalid_json"
                if time.monotonic() > self._deadline:
                    result.update(body=None, error="time_budget_exceeded")
            except (OSError, http.client.HTTPException):
                # Exception text can include URLs or reflected credentials.
                result.update(body=None, error="transport_error")
            finally:
                deadline_timer.cancel()
                connection.close()
            if self.on_request_event is not None:
                self.on_request_event({**request_event,
                                       "phase": "transport_error" if result["error"] == "transport_error"
                                       else "response_received",
                                       "at": datetime.now(timezone.utc).isoformat(),
                                       "http_status": result["status"], "result_error": result["error"]})
            return result

    def redact(self, value: object) -> object:
        if isinstance(value, str):
            for secret in sorted(set(self._secrets), key=len, reverse=True):
                value = value.replace(secret, "[REDACTED]")
            return value
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, dict):
            return {key: self.redact(item) for key, item in value.items()}
        return value
