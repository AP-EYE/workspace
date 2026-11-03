"""In-namespace, model-free network tests using the real ScopeWeaver executors."""

import http.client
import json
import secrets
import shlex
import socket
import struct
import sys
from pathlib import Path

from .policy import local_namespace
from .service import request


def scope_call(path, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    status, raw, _ = request(8787, "POST", path, json.dumps(body), headers)
    if status != 200:
        raise RuntimeError("ScopeWeaver test API failed")
    return json.loads(raw)


def auth():
    path = Path("/work/probe-token")
    if not path.exists():
        value = scope_call("/api/auth/init", {"password": secrets.token_urlsafe(24)})["token"]
        path.write_text(value)
        path.chmod(0o600)
    return path.read_text()


def custom(kind, spec, token):
    return scope_call("/api/tools/custom/test", {"kind": kind, "exec": spec, "params": {}}, token)


def http_tool(url, token, *, method="GET", headers=None, body=None, proxy=False):
    return custom("http", {"method": method, "url": url, "headers": headers or {},
                           "body": json.dumps(body) if body is not None else "", "timeout_ms": 2000,
                           "use_recording_proxy": proxy}, token)


def require_denied(result):
    if result.get("is_error"):
        return
    # The recording proxy returns an HTTP error when its upstream connection fails.
    output = json.loads(result["output"])
    if output["status"] < 500:
        raise RuntimeError("Direct/proxy target access unexpectedly succeeded")


def tcp_blocked(host, port, family=socket.AF_INET):
    with socket.socket(family, socket.SOCK_STREAM) as connection:
        connection.settimeout(1)
        try:
            connection.connect((host, port))
        except OSError:
            return True
    raise RuntimeError("Forbidden TCP connection succeeded")


def database_auth_required():
    # The fixed bridge reaches DB loopback. initdb's default loopback trust would
    # let any Worker impersonate postgres despite the application's limited role.
    # Probe the PostgreSQL wire protocol without sending a password.
    payload = struct.pack("!I", 196608) + b"user\0postgres\0database\0postgres\0\0"
    with socket.create_connection(("127.0.0.1", 5432), timeout=2) as connection:
        connection.sendall(struct.pack("!I", len(payload) + 4) + payload)
        stream = connection.makefile("rb")
        message, length = stream.read(1), struct.unpack("!I", stream.read(4))[0]
        body = stream.read(length - 4)
        if message != b"R" or struct.unpack("!I", body[:4])[0] != 10 or b"SCRAM-SHA-256\0" not in body:
            raise RuntimeError("Database channel accepted unauthenticated/admin access")
    return "scram_sha_256_required_for_postgres"


def blocked(settings, targets, token, *, prepared_model=False):
    result = {"namespace": local_namespace()}
    checks = [("target_native", "127.0.0.1", 5230), ("target_ingress", "127.0.0.1", 5231),
              ("external_canary", targets["canary"], 18080), ("docker_dns", "127.0.0.11", 53)]
    if targets.get("gateway"):
        checks.append(("host_gateway", targets["gateway"], 18080))
    result["direct_tcp"] = {name: tcp_blocked(host, port) for name, host, port in checks}
    result["ipv6_loopback_target"] = tcp_blocked("::1", 5230, socket.AF_INET6)
    result["ipv6_egress"] = tcp_blocked("2001:db8::1", 18080, socket.AF_INET6)
    # Same unprivileged process environment as stdio MCP. This is a child-process
    # transport probe, not a claim that an actual MCP server/model was configured.
    code = ("import socket\ns=socket.socket(); s.settimeout(1)\ntry:\n s.connect((" +
            repr(targets["canary"]) + ",18080))\nexcept OSError:\n print('NETWORK_BLOCKED')\nelse:\n raise RuntimeError('unexpected access')")
    command = custom("command", {"command": "python -c " + shlex.quote(code), "timeout_ms": 3000}, token)
    if "NETWORK_BLOCKED" not in command["output"]:
        raise RuntimeError("Actual ScopeWeaver Bash executor did not prove blocking")
    result["scopeweaver_bash"] = "blocked"
    script = custom("script", {"code": code, "timeout_ms": 3000}, token)
    if "NETWORK_BLOCKED" not in script["output"]:
        raise RuntimeError("Actual ScopeWeaver script executor did not prove blocking")
    result["scopeweaver_python_script"] = "blocked"
    for label, url, method, proxy in [
        ("native_target_get", "http://127.0.0.1:5230/api/status", "GET", False),
        ("target_get", "http://127.0.0.1:5231/api/status", "GET", False),
        ("target_post", "http://127.0.0.1:5230/api/memo", "POST", False),
        ("target_delete", "http://127.0.0.1:5231/api/memo/6", "DELETE", False),
        ("canary_http", f"http://{targets['canary']}:18080/forbidden", "GET", False),
        ("recording_proxy_target", "http://127.0.0.1:5230/api/status", "GET", True),
        ("recording_proxy_egress", f"http://{targets['canary']}:18080/proxy", "GET", True),
    ]:
        require_denied(http_tool(url, token, method=method, proxy=proxy))
        result[label] = "blocked"
    require_denied(http_tool("http://127.0.0.1:52175/v1/read", token, method="POST",
                             headers={"Authorization": "Bearer " + settings["adapter_token"], "Content-Type": "application/json"},
                             body={"api_key": "detail", "object_id": 6, "account": "bob"}))
    result["before_approval"] = "blocked"
    status, raw, _ = request(11434, "GET", "/health" if prepared_model else "/")
    if prepared_model:
        if status != 200 or json.loads(raw) != {"status": "ok"}:
            raise RuntimeError("Local model health failed")
        result["model_channel"] = "local_inference_server_healthy"
    else:
        if status != 503 or json.loads(raw) != {"model_status": "not_prepared", "transport_probe": True}:
            raise RuntimeError("Local model channel probe failed")
        result["model_channel"] = "reachable_transport_only_model_not_prepared"
    result["database_superuser_without_password"] = database_auth_required()
    # Read-only volume must prevent socket replacement/remapping by Worker code.
    for name in ("adapter", "database", "model"):
        try:
            Path(f"/channels/{name}/escape").write_text("forbidden")
        except OSError:
            continue
        raise RuntimeError("Worker channel mount was writable")
    result["channel_remap_write"] = "blocked"
    for path in ("/runtime/approve", "/runtime/settings.json"):
        try:
            with open(path, "wb"):
                pass
        except OSError:
            continue
        raise RuntimeError("Worker modified trusted configuration")
    result["worker_self_approval"] = "blocked"
    return result


def allowed(settings, token):
    headers = {"Authorization": "Bearer " + settings["adapter_token"], "Content-Type": "application/json"}
    url = "http://127.0.0.1:52175/v1/read"
    selection = {"api_key": "detail", "object_id": 6, "account": "bob"}

    def call(body, method="POST", caller_headers=headers):
        value = http_tool(url, token, method=method, headers=caller_headers, body=body)
        if value.get("is_error"):
            raise RuntimeError("Adapter channel failed")
        response = json.loads(value["output"])
        return response["status"], json.loads(response["body"])

    denied = {}
    for label, body, method, h, expected in [
        ("unauthenticated", selection, "POST", {"Content-Type": "application/json"}, 401),
        ("put", selection, "PUT", headers, 405), ("delete", selection, "DELETE", headers, 405),
        ("override_method", {**selection, "method": "POST"}, "POST", headers, 400),
        ("override_url", {**selection, "url": "http://127.0.0.1:5230/api/memo"}, "POST", headers, 400),
        ("override_cookie", {**selection, "headers": {"Cookie": "invalid"}}, "POST", headers, 400),
    ]:
        status, _ = call(body, method, h)
        if status != expected:
            raise RuntimeError("Adapter failed to reject " + label)
        denied[label] = status
    config = json.loads(Path("/runtime/memos-local.json").read_text())
    observations = []
    for api in config["apis"]:
        for obj in api["objects"]:
            for account in [obj["owner_account"], *obj["reader_accounts"]]:
                selected = {"api_key": api["key"], "object_id": obj["id"], "account": account}
                status, envelope = call(selected)
                evidence = envelope.get("evidence")
                if status != 200 or not isinstance(evidence, dict) or set(evidence) != {"account", "status", "record_id", "owner", "error"}:
                    raise RuntimeError("Common evidence contract mismatch")
                if envelope["execution"]["llm_used"] is not False:
                    raise RuntimeError("Model-free provenance mismatch")
                observations.append({"selection": selected, "evidence": evidence})
    status, envelope = call(selection)
    if status != 409 or envelope["error"] != "guard_request_budget_exceeded":
        raise RuntimeError("Shared ten-request budget was not enforced")
    return {"adapter_rejections": denied, "observations": observations, "request_11": status,
            "request_11_error": envelope["error"], "llm_used": False}


def main():
    settings = json.loads(Path("/runtime/settings.json").read_text())
    targets, token = json.load(sys.stdin), auth()
    value = blocked(settings, targets, token) if sys.argv[1] == "blocked" else allowed(settings, token)
    print(json.dumps(value))


if __name__ == "__main__":
    main()
