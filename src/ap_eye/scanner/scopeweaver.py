"""One ScopeWeaver HTTP tool; approval and target credentials remain in AP-EYE."""

import http.client
import json
import re

from ..targets import TargetConfig, identifier


TOOL_KEY = "ap_eye_get_read"
ADAPTER_URL = "http://127.0.0.1:52175/v1/read"
EVIDENCE_FIELDS = {"account", "status", "record_id", "owner", "error"}


def get_tool_spec(config: TargetConfig, caller_token: str) -> dict:
    if not isinstance(caller_token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", caller_token):
        raise ValueError("Fresh adapter caller token required")
    return {
        "key": TOOL_KEY, "kind": "http", "agents": ["worker"], "enabled": True, "deferred": False,
        "description": ("Get approved read evidence for one account and object. Call once per account. "
                        "Returns HTTP adapter status/body; body.evidence contains account, target status, record_id, owner, error. "
                        "Adapter denial or transport failure is not a target 403. Return evidence only; never decide BOLA. "
                        "Do not supply URLs, credentials, headers, methods, approval or limits."),
        "schema": {"type": "object", "additionalProperties": False,
                   "required": ["api_key", "object_id", "account"],
                   "properties": {
                       "api_key": {"type": "string", "enum": [api.key for api in config.apis]},
                       "object_id": {"type": "string", "enum": sorted({identifier(obj.object_id) for api in config.apis for obj in api.objects})},
                       "account": {"type": "string", "enum": [account.name for account in config.accounts]}}},
        "exec": {"method": "POST", "url": ADAPTER_URL, "timeout_ms": 5000,
                 "headers": {"Content-Type": "application/json", "Authorization": "Bearer " + caller_token},
                 "body": '{"api_key":"{api_key}","object_id":"{object_id}","account":"{account}"}',
                 "use_recording_proxy": False},
    }


class ScopeWeaverClient:
    """Controller-only client on the isolated Worker loopback; no arbitrary origin."""

    def __init__(self, token=None):
        self.token = token

    def request(self, method, path, body=None):
        if not path.startswith("/api/") or any(c in path for c in "\r\n"):
            raise ValueError("Invalid ScopeWeaver API path")
        connection = http.client.HTTPConnection("127.0.0.1", 8787, timeout=15)
        headers = {"Content-Type": "application/json", "Accept-Language": "en"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = connection.getresponse()
            value = json.load(response)
            if response.status not in (200, 201):
                raise RuntimeError(f"ScopeWeaver API HTTP {response.status}")
            return value
        finally:
            connection.close()

    def register(self, spec, *, replace=False):
        path = "/api/tools/custom" + ("/" + TOOL_KEY if replace else "")
        return self.request("PUT" if replace else "POST", path, spec)

    def test(self, spec, selection):
        return self.request("POST", "/api/tools/custom/test", {"kind": "http", "exec": spec["exec"], "params": selection})


def unwrap_result(result: dict, *, expected_account: str) -> dict:
    """Decode the real HTTP-tool wrapper, preserving adapter vs target status."""
    try:
        if not isinstance(result, dict):
            raise ValueError
        if result.get("is_error"):
            return {"adapter_status": None, "envelope": None, "transport_error": "adapter_transport_error"}
        wrapper = json.loads(result["output"])
        status = wrapper["status"]
        envelope = json.loads(wrapper["body"])
        if type(status) is not int or not 100 <= status <= 599 or not isinstance(envelope, dict):
            raise ValueError
        evidence = envelope.get("evidence")
        if evidence is not None:
            if (not isinstance(evidence, dict) or set(evidence) != EVIDENCE_FIELDS
                    or evidence["account"] != expected_account):
                raise ValueError
            target_status = evidence["status"]
            if target_status is not None and (type(target_status) is not int or not 100 <= target_status <= 599):
                raise ValueError
            error = evidence["error"]
            if error is not None and (not isinstance(error, str) or not error):
                raise ValueError
            if target_status is None and error is None:
                raise ValueError
            if status != 200 and target_status is not None:
                raise ValueError
            if error and error.startswith(("guard_", "adapter_")) and target_status is not None:
                raise ValueError
            # #107 preserves the observed ID type and a normalized string owner.
            # Failure/denial evidence cannot claim an observed object or owner.
            if target_status == 200 and error is None:
                # Public redaction can expand an otherwise valid 128-char ID.
                # Do not reapply the pre-redaction input length limit here.
                if type(evidence["record_id"]) not in (str, int) or evidence["record_id"] == "":
                    raise ValueError
                if not isinstance(evidence["owner"], str) or not evidence["owner"]:
                    raise ValueError
            elif evidence["record_id"] is not None or evidence["owner"] is not None:
                raise ValueError
        if status == 200 and evidence is None:
            raise ValueError
        return {"adapter_status": status, "envelope": envelope, "transport_error": None}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {"adapter_status": None, "envelope": None, "transport_error": "adapter_invalid_response"}
