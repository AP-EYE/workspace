"""Trusted ARTEX read broker. The Worker selects entries, never URLs or credentials."""
from __future__ import annotations

import threading
from datetime import datetime, timezone

from ap_eye.evidence import (EVIDENCE_VERSION, EXTRACTOR_VERSION, capture_context,
                             evidence_digest, interpret_response, interpret_response_v3,
                             serialize_evidence, serialize_evidence_v3)
from ap_eye.guard import ScanBoundary, ScopeDenied
from ap_eye.query_evidence import QueryKeys, observation_redactor
from ap_eye.targets import identifier
from ap_eye.verdict import judge_read
from .run import valid_selection

RUNTIME_VERSION = "artex/2"


def now():
    return datetime.now(timezone.utc).isoformat()


class ArtexReadRun:
    def __init__(self, config, *, run_id, approval_ref, approved_at, approved_by,
                 environ, query_keys: QueryKeys, on_evidence=lambda _value: None):
        self.config = config
        self.boundary = ScanBoundary(config, approved=True, environ=environ)
        self.closed = threading.Event()
        self.calls = threading.RLock()
        self.observations = {}
        self.events = []
        self.on_evidence = on_evidence
        self.started_at = now()
        self.execution = {"evidence_version": EVIDENCE_VERSION, "scanner": "artex",
                          "adapter_version": "ops/1", "llm_used": None,
                          "extractor_version": EXTRACTOR_VERSION, "runtime_version": RUNTIME_VERSION,
                          "run_id": run_id, "started_at": self.started_at, "completed_at": None,
                          "approval": {"reference": approval_ref, "source": "ops",
                                       "approved_at": approved_at, "approved_by": approved_by}}
        self.redact = self.boundary.redact
        self.redact_observation = observation_redactor(config, self.redact)
        self.context = capture_context(config, redact=self.redact, query_keys=query_keys)
        self.required = {(api.key, identifier(obj.object_id), name)
                         for api in config.apis for obj in api.objects
                         for name in (obj.owner_account, *obj.reader_accounts)}

    def revoke(self):
        """Close admission immediately; in-flight GETs still have the original deadline."""
        self.closed.set()

    def drain(self):
        self.revoke()
        with self.calls:
            pass

    @property
    def complete(self):
        with self.calls:
            return self.required <= self.observations.keys()

    def execute(self, selection):
        if not valid_selection(selection):
            return 400, {"error": "invalid_request"}
        key = (selection["api_key"], identifier(selection["object_id"]), selection["account"])
        with self.calls:
            if self.closed.is_set() or self.boundary.remaining_seconds <= 0:
                return 409, {"error": "run_not_running"}
            if key not in self.required:
                return 403, {"error": "selection_not_approved"}
            # A Worker retry cannot silently replace the first observation or send duplicate GETs.
            if key in self.observations:
                return 200, self.observations[key][2]
            api = next(a for a in self.config.apis if a.key == key[0])
            obj = next(o for o in api.objects if identifier(o.object_id) == key[1])
            account = self.config.account(key[2])
            try:
                raw = self.boundary.read(api.key, obj.object_id, account.name)
            except ScopeDenied:
                self.revoke()
                return 409, {"error": "run_budget_exhausted"}
            row = interpret_response_v3(raw, api, obj.object_id, observed_at=now())
            public = serialize_evidence_v3(row, account=account, redact=self.redact,
                                           redact_value=self.redact_observation)
            def redact_legacy(value):
                value = self.redact(value)
                # Keep the exact five-field v1 wire contract, including its masking marker.
                # Account aliases are configuration; only ID/owner are observed values.
                for field in ('record_id', 'owner'):
                    item = value[field]
                    if item is not None and self.redact_observation(str(item)) != str(item):
                        value[field] = '[REDACTED]'
                return value
            legacy = serialize_evidence(interpret_response(raw, api, obj.object_id),
                                        account=account, redact=redact_legacy)
            envelope = {"execution": {"evidence_version": 1, "scanner": "artex",
                                      "adapter_version": "ops/1", "llm_used": True,
                                      "run_id": self.execution["run_id"],
                                      "request_id": str(len(self.events) + 1),
                                      "correlation_id": raw.get("correlation_id")},
                        "evidence": legacy, "error": None}
            self.observations[key] = (row, public, envelope)
            self.events.append({"api_key": api.key, "record_id": obj.object_id,
                                "account": account.name, "evidence": public})
            # Persist the actual broker observation before the Worker receives any result.
            self.on_evidence(self.report())
            return 200, envelope

    def report(self, *, terminal=False):
        with self.calls:
            findings = []
            for api in self.config.apis:
                for obj in api.objects:
                    for reader in obj.reader_accounts:
                        owner = self.observations.get((api.key, identifier(obj.object_id), obj.owner_account))
                        other = self.observations.get((api.key, identifier(obj.object_id), reader))
                        policy = obj.policy.as_dict() if obj.policy else None
                        verdict, reason = ("보류", "계정 대조 근거 부족")
                        if owner and other:
                            verdict, reason = judge_read(obj.object_id, owner[0], other[0], policy,
                                                        owner_account=obj.owner_account, other_account=reader,
                                                        owner_principal=self.config.account(obj.owner_account).principal,
                                                        other_principal=self.config.account(reader).principal)
                        finding = self.redact({"api_id": api.api_id, "api_key": api.key,
                                              "path": api.request_path(obj.object_id).split("?", 1)[0],
                                              "record_id": obj.object_id, "owner_account": obj.owner_account,
                                              "reader_account": reader, "reason": reason, "access_policy": policy})
                        finding.update(verdict=verdict, evidence=[o[1] for o in (owner, other) if o])
                        findings.append(finding)
            execution = {**self.execution, "completed_at": now() if terminal else None}
            result = {"target": self.redact(self.config.name), "context": self.context,
                      "execution": execution, "findings": findings,
                      "authorized_scope": "운영자가 승인한 로컬 GET·객체·계정",
                      "requests_sent": self.boundary.requests_sent,
                      "engine": "ARTEX Worker with trusted read broker",
                      "judgment": {"version": "read-bola/1", "policy_source": "operator_config",
                                   "temporal_scope": "scan_observation"}}
            result["evidence_digest"] = evidence_digest(result)
            return result
