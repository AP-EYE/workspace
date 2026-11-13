"""One operator-approved run, shared by every call to the local GET adapter."""

from __future__ import annotations

import hashlib
import hmac
import re
import threading
from collections.abc import Mapping

from ..evidence import LEGACY_EVIDENCE_VERSION, failure_response, interpret_response, serialize_evidence
from ..guard import ScanBoundary, ScopeDenied
from ..targets import TargetConfig, identifier


ADAPTER_VERSION = "1"
_NAME = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}\Z")


def valid_selection(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != {"api_key", "object_id", "account"}:
        return False
    if any(not isinstance(value[key], str) or not _NAME.fullmatch(value[key])
           for key in ("api_key", "account")):
        return False
    return type(value["object_id"]) in (str, int) and bool(_ID.fullmatch(str(value["object_id"])))


class ApprovedReadRun:
    """Construct only in a trusted controller after approval of this exact config.

    The controller supplies a fresh random caller token for each approval. It is
    a server-side tool header, never a model parameter or target credential.
    There is no HTTP start/reset/finish API. Terminal runs cannot be restarted.
    """

    def __init__(self, config: TargetConfig, *, approved: bool = False, caller_token: str,
                 environ: Mapping[str, str] | None = None, llm_used: bool | None = None):
        if not isinstance(caller_token, str) or not _TOKEN.fullmatch(caller_token):
            raise ValueError("A fresh random adapter caller token is required")
        if llm_used is not None and type(llm_used) is not bool:
            raise ValueError("Caller model use must be true, false or unknown")
        self._boundary = ScanBoundary(config, approved=approved, environ=environ)
        self.config = config
        self._token_digest = hashlib.sha256(caller_token.encode("ascii")).digest()
        self._calls = threading.Lock()
        self._lifecycle = threading.Lock()
        self._status, self._stop_reason = "running", None
        self._execution = {"evidence_version": LEGACY_EVIDENCE_VERSION, "scanner": "get_adapter",
                           "adapter_version": ADAPTER_VERSION, "llm_used": llm_used}

    def authorized(self, token: str) -> bool:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return False
        return hmac.compare_digest(hashlib.sha256(token.encode("ascii")).digest(), self._token_digest)

    def _refresh(self) -> None:
        # Called with _lifecycle held. Only the boundary owns the deadline.
        if self._status in {"running", "stopping"} and self._boundary.remaining_seconds <= 0:
            self._status, self._stop_reason = "failed", "time_budget_exceeded"

    def snapshot(self) -> dict:
        with self._lifecycle:
            self._refresh()
            return {"status": self._status, "stop_reason": self._stop_reason,
                    "requests_sent": self._boundary.requests_sent}

    def _stop(self, status: str, reason: str | None) -> None:
        # Revoke queued/new calls before waiting for the one admitted call.
        with self._lifecycle:
            self._refresh()
            if self._status in {"running", "stopping"}:
                self._status, self._stop_reason = status, reason

    def finish(self) -> None:
        """Trusted controller ended the run; this does not assert test coverage."""
        self._stop("stopping", None)
        with self._calls:
            with self._lifecycle:
                self._refresh()
                if self._status == "stopping":
                    self._status = "completed"

    def cancel(self) -> None:
        """Revoke admission and drain the in-flight, boundary-limited request."""
        self._stop("failed", "cancelled")
        with self._calls:
            pass

    def fail(self) -> None:
        self._stop("failed", "controller_failed")
        with self._calls:
            pass

    def _reply(self, status: int, *, error: str | None = None,
               evidence: dict | None = None, context: dict | None = None) -> tuple[int, dict]:
        return status, {"execution": dict(self._execution), "run": self.snapshot(),
                        "context": context, "evidence": evidence, "error": error}

    def execute(self, selection: object) -> tuple[int, dict]:
        """Return adapter HTTP status plus public evidence, never raw responses.

        Python callers are trusted; the HTTP handler authenticates before this.
        A second call (including a retry) consumes the same boundary budget.
        """
        if not valid_selection(selection):
            return self._reply(400, error="invalid_request")
        account = next((a for a in self.config.accounts if a.name == selection["account"]), None)
        if account is None:
            # Do not manufacture evidence tied to an unapproved account name.
            return self._reply(403, error="account_not_approved")
        with self._calls:
            api = next((a for a in self.config.apis if a.key == selection["api_key"]), None)
            obj = next((o for o in api.objects
                        if identifier(o.object_id) == identifier(selection["object_id"])), None) if api else None
            context = self._boundary.redact({"api_key": api.key, "api_id": api.api_id,
                                             "record_id": obj.object_id}) if obj else None
            current = self.snapshot()
            if current["status"] != "running":
                reason = current["stop_reason"]
                source = "guard" if reason in {"time_budget_exceeded", "request_budget_exceeded"} else "adapter"
                row = failure_response(account, source=source, reason=reason if source == "guard" else "unavailable")
                return self._reply(409, error="run_not_running", context=context,
                                   evidence=serialize_evidence(row, account=account, redact=self._boundary.redact))
            try:
                # Sole target network path. No caller URL/header/method is accepted.
                raw = self._boundary.read(selection["api_key"], selection["object_id"], account.name)
                row = interpret_response(raw, api, obj.object_id)
                evidence = serialize_evidence(row, account=account, redact=self._boundary.redact)
                return self._reply(200, context=context, evidence=evidence)
            except ScopeDenied as denied:
                if denied.reason in {"request_budget_exceeded", "time_budget_exceeded"}:
                    self._stop("failed", denied.reason)
                row = failure_response(account, source="guard", reason=denied.reason)
                return self._reply(409 if self.snapshot()["status"] != "running" else 403,
                                   error=row["error"], context=context,
                                   evidence=serialize_evidence(row, account=account, redact=self._boundary.redact))
            except Exception:
                # Do not emit exception text, credentials or raw target content.
                self._stop("failed", "adapter_error")
                row = failure_response(account, source="adapter", reason="invalid_response")
                return self._reply(503, error="adapter_invalid_response", context=context,
                                   evidence=serialize_evidence(row, account=account, redact=self._boundary.redact))
