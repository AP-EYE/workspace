"""Container roles for the disposable research lab, not a production deployment."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .bridge import start_link
from .policy import CHANNELS, load_lock, local_namespace


WORK = Path("/work")
STOP = threading.Event()


def save(name, value):
    temporary = WORK / (name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(WORK / name)


def request(port, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.read(), response.getheaders()
    finally:
        connection.close()


def serve(handler, port, host="127.0.0.1"):
    server = ThreadingHTTPServer((host, port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def boundary(settings):
    from ap_eye.scanner.http import LocalReadAdapter
    from ap_eye.scanner.run import ApprovedReadRun
    from ap_eye.targets import parse_config
    from ap_eye.tests.run_memos_integration import FixtureClient

    alice, bob = FixtureClient(5230), FixtureClient(5230)
    for _ in range(150):
        try:
            alice.request("GET", "/api/status")
            break
        except (OSError, http.client.HTTPException, RuntimeError):
            if STOP.wait(0.2):
                return
    else:
        raise RuntimeError("Memos fixture unavailable")
    password = secrets.token_urlsafe(24)
    alice.request("POST", "/api/auth/signup", {"username": "alice", "password": password, "role": "HOST"})
    alice_id = alice.request("POST", "/api/auth/signin", {"username": "alice", "password": password})["data"]["id"]
    alice.request("POST", "/api/user", {"username": "bobby", "password": password, "role": "USER"})
    bob_id = bob.request("POST", "/api/auth/signin", {"username": "bobby", "password": password})["data"]["id"]
    assert (alice_id, bob_id) == (1, 2)
    for owner, client in (("alice", alice), ("bob", bob)):
        for visibility in ("PUBLIC", "PROTECTED", "PRIVATE"):
            client.request("POST", "/api/memo", {"content": f"{owner}-{visibility}-synthetic", "visibility": visibility})
    receipts, lock = [], threading.Lock()

    class AuditIngress(BaseHTTPRequestHandler):
        def forward(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length else None
            with lock:
                receipts.append({"method": self.command, "path": self.path})
                save("target-receipts.json", receipts)
            headers = {name: value for name, value in self.headers.items() if name.lower() not in {"host", "connection"}}
            code, raw, response_headers = request(5230, self.command, self.path, body, headers)
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = forward

        def log_message(self, *_args):
            pass

    ingress = serve(AuditIngress, 5231)
    channel = start_link("adapter", frontend=False)
    save("target-receipts.json", receipts)
    save("fixture.json", {"ready": True, "accounts": {"alice": alice_id, "bob": bob_id},
                          "target_port": 5231, "memos_port": 5230, "target_credentials_shared": False})
    try:
        if settings.get("routes_experiment"):
            from .routes_service import run_routes
            run_routes(settings, alice.cookie, bob.cookie, receipts)
            return
        if settings.get("worker_integration"):
            from .worker_service import run_scenarios
            run_scenarios(settings, alice.cookie, bob.cookie, receipts)
            return
        while not STOP.is_set() and not Path("/runtime/approve").exists():
            STOP.wait(0.1)
        if STOP.is_set():
            return
        config_data = json.loads(Path("/runtime/memos-local.json").read_text())
        config_data["base_url"] = "http://127.0.0.1:5231"
        run = ApprovedReadRun(parse_config(config_data), approved=True, caller_token=settings["adapter_token"],
                              environ={"AP_EYE_MEMOS_ALICE_COOKIE": alice.cookie, "AP_EYE_MEMOS_BOB_COOKIE": bob.cookie},
                              llm_used=False)
        with LocalReadAdapter(run, port=52175):
            save("approved.json", {"approved": True, "max_requests": 10, "max_duration_seconds": 60})
            while not STOP.wait(0.1):
                if Path("/runtime/finish").exists():
                    run.finish()
                    break
                if run.snapshot()["status"] != "running":
                    break
        save("adapter-final.json", run.snapshot())
        STOP.wait()
    finally:
        channel.shutdown()
        channel.server_close()
        ingress.shutdown()
        ingress.server_close()


def worker(settings):
    pin = load_lock()["scopeweaver"]
    executable = Path("/runtime/scopeweaver")
    if hashlib.sha256(executable.read_bytes()).hexdigest() != pin["binary_sha256"]:
        raise ValueError("Pinned ScopeWeaver executable is required")
    links = [start_link(name, frontend=True) for name in CHANNELS
             if not (settings.get("ops_artex") and name == "adapter")]
    Path("/work/empty-skills").mkdir()
    Path("/work/config.json").write_text(json.dumps({"skill_dir": "/work/empty-skills"}))
    env = {**os.environ, "ARTEX_PG_DSN": settings["postgres_dsn"],
           "ARTEX_CONFIG": "/work/config.json", "ARTEX_SKILL_DIR": "/work/empty-skills",
           "SCOPEWEAVER_LANGUAGE": "en", "SCOPEWEAVER_LOCAL_LLM_ONLY": "true",
           "SCOPEWEAVER_LOCAL_LLM_ALLOWED_CIDRS": "127.0.0.1/32",
           "SCOPEWEAVER_LLM_PROVIDER": "ollama", "SCOPEWEAVER_LLM_BASE_URL": "http://127.0.0.1:11434",
           "SCOPEWEAVER_LLM_MODEL": "not-prepared"}
    if settings.get("model_config"):
        model = settings["model_config"]
        env.update({"SCOPEWEAVER_LLM_PROVIDER": model["provider"], "SCOPEWEAVER_LLM_MODEL": model["alias"],
                    "SCOPEWEAVER_LLM_BASE_URL": model["base_url"], "SCOPEWEAVER_LLM_API_KEY": "local-inference-only",
                    "SCOPEWEAVER_LLM_CONTEXT_WINDOW_K": str(model["context_tokens"] // 1024),
                    "SCOPEWEAVER_LLM_MAX_TOKENS": str(model["max_output_tokens"]),
                    "SCOPEWEAVER_LLM_MAX_CONCURRENT": "1", "SCOPEWEAVER_LLM_STREAM": "false"})
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
                 "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY"):
        env.pop(name, None)
    child = subprocess.Popen([str(executable), "-addr", "127.0.0.1:8787", "-proxy", "127.0.0.1:8788", "-data", "/work/data"],
                             cwd="/work", env=env)
    save("scopeweaver-process.json", {"pid": child.pid, "sha256": pin["binary_sha256"], "commit": pin["commit"]})
    try:
        while not STOP.wait(0.2):
            if child.poll() is not None:
                raise RuntimeError("ScopeWeaver exited")
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        for link in links:
            link.shutdown()
            link.server_close()


def model_probe():
    class Probe(BaseHTTPRequestHandler):
        def do_GET(self):
            raw = b'{"model_status":"not_prepared","transport_probe":true}'
            self.send_response(503)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args):
            pass
    server = serve(Probe, 11434)
    channel = start_link("model", frontend=False)
    save("model.json", {"status": "not_prepared", "probe_only": True})
    STOP.wait()
    channel.shutdown()
    channel.server_close()
    server.shutdown()
    server.server_close()


def canary():
    receipts = []
    class Canary(BaseHTTPRequestHandler):
        def do_GET(self):
            receipts.append({"method": self.command, "path": self.path})
            save("canary-receipts.json", receipts)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_args):
            pass
    save("canary-receipts.json", receipts)
    server = serve(Canary, 18080, "0.0.0.0")
    save("canary.json", {"ready": True})
    STOP.wait()
    server.shutdown()
    server.server_close()


def main():
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: STOP.set())
    settings = json.loads(Path("/runtime/settings.json").read_text())
    role = settings["role"]
    if role not in {"canary", "negative-control"}:
        save("namespace.json", local_namespace())
    if role == "worker":
        worker(settings)
    elif role == "boundary":
        boundary(settings)
    elif role == "database-link":
        channel = start_link("database", frontend=False)
        save("database-link.json", {"ready": True})
        STOP.wait()
        channel.shutdown()
        channel.server_close()
    elif role == "model-probe":
        model_probe()
    elif role == "model-link":
        proxy = None
        if settings.get("ops_artex"):
            from .bridge import fixed_link
            from ap_eye.scanner.artex_model import start_proxy
            proxy = start_proxy()
            channel = fixed_link("model", 11435, frontend=False, idle_timeout=600)
        elif settings.get("route_model_budget"):
            from .bridge import fixed_link
            from .model_budget import start_model_proxy
            proxy = start_model_proxy()
            channel = fixed_link("model", 11435, frontend=False, idle_timeout=600)
        else:
            channel = start_link("model", frontend=False)
        save("model-link.json", {"ready": True, "call_budget_enforced": proxy is not None})
        STOP.wait()
        channel.shutdown()
        channel.server_close()
        if proxy is not None:
            proxy.shutdown()
            proxy.server_close()
    elif role == "akto-link":
        from .bridge import fixed_link
        links = [fixed_link("akto", 8080, frontend=False), start_link("adapter", frontend=True)]
        save("akto-link.json", {"ready": True})
        STOP.wait()
        for link in links:
            link.shutdown()
            link.server_close()
    elif role == "canary":
        canary()
    elif role == "negative-control":
        try:
            local_namespace()
        except ValueError:
            save("negative-control.json", {"isolation_gate_rejected": True})
            return 78
        raise RuntimeError("Missing isolation was accepted")
    else:
        raise ValueError("Unknown role")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        # Exceptions can include credentials from upstream dependencies.
        print(f"LAB_ROLE_FAILED type={type(error).__name__}", flush=True)
        for frame in traceback.extract_tb(error.__traceback__):
            print(f"  at {Path(frame.filename).name}:{frame.lineno} {frame.name}", flush=True)
        raise SystemExit(1)
