"""Opt-in #295 live nginx -> Filebeat -> ES -> session -> local Ollama/MCP verification.

setup writes a test-only compose project; collect uses that project and real ES.
model runs where the local Ollama endpoint and test ES are reachable (no mock backend).
See docs/research/2026-12-04-prefix-masking/README.md for commands and measured results.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request
from unittest.mock import patch

from ap_eye.collector.exact_search import CollectionError
from ap_eye.collector.masking import STAGE2_PREFIX_PREVIEWS_ENV, prepare_prefix_previews, stage2_prefix_previews_enabled
from ap_eye.collector.session import es_search, group_session
from ap_eye.model.backends.ollama import OllamaBackend
from ap_eye.model.stage2 import analyze_stage2, prepare_input, prepare_session_input
from ap_eye.tests.test_prefix_masking import session_cases
from ap_eye.tests.test_stage2_connector import FIRST

SRC = Path(__file__).resolve().parents[2]
ROOT = SRC.parent
VARIANTS = ("before", "after", "evidence")


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def setup(args):
    runtime = args.runtime.resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    baseline = subprocess.check_output(["git", "rev-parse", args.baseline], cwd=ROOT, text=True).strip()
    for name, source in (("before.js", "gateway/log.js"), ("before_summary.py", "collector/session_summary.py")):
        data = subprocess.check_output(["git", "show", f"{baseline}:src/ap_eye/{source}"], cwd=ROOT)
        (runtime / name).write_bytes(data)
    fixture = '''from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import urlsplit
cases = json.load(open('/fixture/cases.json'))
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        case = next((c for c in cases if urlsplit(c['uri']).path == urlsplit(self.path).path), {})
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        value = case.get('response', {})
        data = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).encode()
        self.send_response(200)
        self.send_header('Content-Type', case.get('response_type', 'application/json'))
        self.send_header('Content-Length', str(len(data)))
        for key, value in case.get('response_headers', {}).items(): self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)
    do_POST = do_GET
    def log_message(self, *args): pass
ThreadingHTTPServer(('0.0.0.0', 8080), Handler).serve_forever()
'''
    (runtime / "fixture.py").write_text(fixture, encoding="utf-8", newline="\n")
    write(runtime / "cases.json", session_cases())
    filebeat = (SRC / "ap_eye/gateway/filebeat/filebeat.yml").read_text(encoding="utf-8")
    (runtime / "filebeat.yml").write_text(filebeat.replace("/var/log/ap_eye/access.log", "/var/log/ap_eye/*/access.log"),
                                         encoding="utf-8", newline="\n")
    services = {
        "target": {"image": "python:3.11-slim", "command": ["python", "/fixture/fixture.py"],
                   "volumes": [f"{runtime.as_posix()}:/fixture:ro"]},
        "es": {"image": "docker.elastic.co/elasticsearch/elasticsearch:9.5.6",
               "environment": {"discovery.type": "single-node", "xpack.security.enabled": "false",
                               "ES_JAVA_OPTS": "-Xms512m -Xmx512m"},
               "ports": ["127.0.0.1::9200"], "tmpfs": ["/usr/share/elasticsearch/data:uid=1000,gid=0"]},
        "ollama": {"image": "ollama/ollama@sha256:1cabd20e1762a7a8444bf4a7110b346d923cd77ab6c97c984434140638c913ec",
                   "environment": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_CONTEXT_LENGTH": "8192", "OLLAMA_NUM_PARALLEL": "1"},
                   "volumes": ["models:/root/.ollama:ro"]},
        "filebeat": {"image": "docker.elastic.co/beats/filebeat:9.5.6", "user": "root",
                     "command": ["-e", "--strict.perms=false"],
                     "environment": {"ES_HOST": "http://es:9200", "ES_PASSWORD": "synthetic", "FILEBEAT_FINGERPRINT_LENGTH": "64"},
                     "volumes": [f"{runtime.as_posix()}/filebeat.yml:/usr/share/filebeat/filebeat.yml:ro",
                                 f"{runtime.as_posix()}/logs:/var/log/ap_eye:ro"],
                     "tmpfs": ["/usr/share/filebeat/data"], "depends_on": ["es"]}}
    gateway = SRC / "ap_eye/gateway"
    for variant in VARIANTS:
        (runtime / "logs" / variant).mkdir(parents=True, exist_ok=True)
        services[variant] = {
            "image": "nginx:1.31.5-alpine", "ports": ["127.0.0.1::8080"], "depends_on": ["target"],
            "environment": {"AP_EYE_UPSTREAM": "target:8080", "AP_EYE_LOG_KEY": "synthetic-295-" + variant,
                            "NGINX_ENVSUBST_OUTPUT_DIR": "/etc/nginx", "NGINX_ENVSUBST_FILTER": "^AP_EYE_UPSTREAM$",
                            "AP_EYE_PREFIX_PREVIEWS": "1",
                            "AP_EYE_OWNERSHIP": json.dumps({"logins": {"POST /api/login": {"token": "/token", "user": "/user/id"}}})},
            "volumes": [f"{gateway.as_posix()}/{'nginx.evidence.conf' if variant == 'evidence' else 'nginx.conf'}:/etc/nginx/templates/nginx.conf.template:ro",
                        f"{(runtime / 'before.js' if variant == 'before' else gateway / 'log.js').as_posix()}:/etc/nginx/njs/log.js:ro",
                        f"{gateway.as_posix()}/origin.js:/etc/nginx/njs/origin.js:ro",
                        f"{gateway.as_posix()}/evidence.js:/etc/nginx/njs/evidence.js:ro",
                        f"{runtime.as_posix()}/logs/{variant}:/var/log/ap_eye"]}
    compose = {"name": "ap-eye-295-prefix", "services": services,
               "networks": {"default": {"ipam": {"config": [{"subnet": args.subnet}]}}},
               "volumes": {"models": {"external": True, "name": args.model_volume}}}
    write(runtime / "compose.json", compose)
    write(runtime / "baseline.json", {"commit": baseline})
    print(runtime / "compose.json", flush=True)


def json_url(url, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as reply:
        return json.load(reply)


def collect(args):
    from ap_eye.ops.mcp_context import enrich

    class SessionSelector:
        # Exercise the real stdio process and ES without requiring a model for tool selection.
        def select_tool(self, tool):
            assert tool["function"]["name"] == "read_session"
            return {"tool_calls": [{"function": {"name": "read_session", "arguments": {}}}]}

    runtime, output = args.runtime.resolve(), args.output.resolve()
    compose = ["docker", "compose", "-f", str(runtime / "compose.json")]

    def endpoint(service, port):
        bound = subprocess.check_output([*compose, "port", service, str(port)], text=True).strip()
        return "http://" + bound

    os.environ.update(ES_HOST=endpoint("es", 9200), ES_PASSWORD="synthetic")
    until = time.monotonic() + 90
    while True:
        try:
            json_url(os.environ["ES_HOST"])
            break
        except OSError:
            if time.monotonic() > until:
                raise
            time.sleep(1)
    spec = importlib.util.spec_from_file_location("prefix_before_summary", runtime / "before_summary.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    report = {"baseline": json.loads((runtime / "baseline.json").read_text()), "variants": {}}
    for variant in VARIANTS:
        search = es_search(strict=True)
        url = endpoint(variant, 8080)
        ids = []
        for case in session_cases():
            headers = {"Content-Type": case.get("type", "application/json"),
                       "User-Agent": "ap-eye-prefix-masking-e2e", **case.get("headers", {})}
            data = json.dumps(case["request"], ensure_ascii=False).encode() if "request" in case else None
            req = urllib.request.Request(url + case["uri"], data=data, headers=headers, method=case.get("method", "POST"))
            with urllib.request.urlopen(req, timeout=10) as reply:
                ids.append(reply.headers["X-AP-EYE-Request-ID"])
                reply.read()
            time.sleep(1.1)  # gateway timestamps have one-second resolution; preserve fixture order
        until = time.monotonic() + 120
        while True:
            try:
                hits = search({"query": {"terms": {"http.request.id": ids}}, "size": 10})
                if len(hits) == 3:
                    break
            except urllib.error.HTTPError as error:
                if error.code not in (404, 503):
                    raise
            except CollectionError as error:
                if str(error) != "no index mappings available":
                    raise
            if time.monotonic() > until:
                raise AssertionError("Filebeat did not persist all three requests")
            time.sleep(1)
        docs = [hit["_source"] for hit in sorted(hits, key=lambda hit: ids.index(hit["_source"]["http"]["request"]["id"]))]
        # Read mappings after this variant was indexed. The evidence gateway adds login fields.
        events = group_session(es_search(strict=True), ids[-1], through_anchor=True)
        assert len(events) == 3, (variant, len(events))
        with patch.dict(os.environ, {STAGE2_PREFIX_PREVIEWS_ENV: "0"}):
            default = prepare_session_input(FIRST, events=events)
        assert "abc***" not in json.dumps(default)
        with patch.dict(os.environ, {STAGE2_PREFIX_PREVIEWS_ENV: "1"}):
            prepared = (prepare_input(FIRST, session=old.summarize_session(events)) if variant == "before"
                        else prepare_session_input(FIRST, events=events))
        summaries = prepared["session"]["events"]
        if variant != "before":
            assert summaries[0]["req"]["masked"]["/body/password"] == "abc***"
            assert summaries[1]["resp"]["masked"]["/body/password"] == "xyz***"
            assert summaries[2]["resp"]["masked"]["/body/password"] == "abc***"
            assert summaries[2]["req"]["masked"]["/query/0/password"] == "a&+***"
            assert summaries[2]["req"]["masked"]["/headers/x-password"] == "hdr***"
            assert summaries[2]["resp"]["masked"]["/headers/x-secret"] == "res***"
            assert summaries[2]["resp"]["masked"]["/body/items/0/secret"] == "nes***"
            assert prepare_prefix_previews(prepared["session"], include_masked=False) == default["session"]
            assert "abc***" in json.dumps(docs)
        mcp_modes = []
        if variant == "evidence":
            config = {"backend": "ollama", "model": "test:tool-selector", "endpoint": "http://127.0.0.1:11434",
                      "timeout_seconds": 30, "max_output_tokens": 2048, "temperature": 0, "data_scope": "summary"}
            for flag, expected in (("0", default), ("1", prepared)):
                with patch.dict(os.environ, {STAGE2_PREFIX_PREVIEWS_ENV: flag}):
                    trace = {}
                    actual = enrich(prepare_input(FIRST), ids[-1], config, trace, backend=SessionSelector())
                    assert actual == expected
                    assert ("abc***" in json.dumps(actual)) == (flag == "1")
                    mcp_modes.append({"opt_in": flag == "1", **trace})
        raw_log = (runtime / "logs" / variant / "access.log").read_text(encoding="utf-8")
        serialized = json.dumps([docs, events, prepared], ensure_ascii=False) + raw_log
        for secret in ("abcdef12", "xyzdef12", "abcother", "nested-value", "hdr-tail", "res-tail", "a&+tail", "token-295-synthetic"):
            assert secret not in serialized, (variant, secret)
        write(output / f"{variant}-stored.json", docs)
        write(output / f"{variant}-input.json", prepared)
        write(output / f"{variant}-default-input.json", default)
        write(output / f"{variant}-gateway.json", [json.loads(line) for line in raw_log.splitlines() if line])
        report["variants"][variant] = {"anchor": ids[-1], "events": len(events), "stored_documents": len(docs),
                                       "raw_values_absent": True, "input_bytes": len(json.dumps(prepared).encode()),
                                       "default_has_previews": False, "mcp_modes": mcp_modes}
        print(variant + ": gateway -> Filebeat -> ES -> session verified", flush=True)
    write(output / "transport.json", report)


class RecordedOllama(OllamaBackend):
    def __init__(self, *, num_threads, **kwargs):
        super().__init__(**kwargs)
        self.num_threads = num_threads
        self.requests, self.replies = [], []

    def _open(self, request, timeout):
        payload = json.loads(request.data)
        # Test-only resource setting, identical for every variant. No prompt/input substitution.
        payload["options"]["num_thread"] = self.num_threads
        request.data = json.dumps(payload).encode()
        self.requests.append(payload)
        result = super()._open(request, timeout)
        self.replies.append(result)
        return result


def model(args):
    from ap_eye.ops.mcp_context import enrich
    if not stage2_prefix_previews_enabled():
        raise SystemExit(f"Set {STAGE2_PREFIX_PREVIEWS_ENV}=1 to run the preview experiment")
    output = args.output.resolve()
    config = {"backend": "ollama", "model": args.model, "endpoint": "http://127.0.0.1:11434",
              "timeout_seconds": 300, "max_output_tokens": 2048, "temperature": 0, "data_scope": "summary"}
    report = {"config": config, "num_threads": args.num_threads,
              "models": json_url(config["endpoint"] + "/api/tags"), "variants": {}}
    prompt_hashes = set()
    for variant in (*VARIANTS, "mcp"):
        backend = RecordedOllama(model=config["model"], endpoint=config["endpoint"], timeout_seconds=300,
                                 max_output_tokens=2048, temperature=0, num_threads=args.num_threads)
        trace = None
        if variant == "mcp":
            trace = {}
            anchor = json.loads((output / "transport.json").read_text())["variants"]["evidence"]["anchor"]
            prepared = enrich(prepare_input(FIRST), anchor, config, trace, backend=backend)
            expected = json.loads((output / "evidence-input.json").read_text(encoding="utf-8"))
            assert prepared == expected, "actual stdio MCP must preserve the ES session previews"
        else:
            prepared = json.loads((output / f"{variant}-input.json").read_text(encoding="utf-8"))
        result = analyze_stage2(prepared, analysis_id="prefix295-" + variant, config=config, backend=backend)
        actual = backend.requests[-1]
        assert json.loads(actual["messages"][1]["content"])["input"]["session"] == prepared["session"]
        prompt_hash = hashlib.sha256(actual["messages"][0]["content"].encode()).hexdigest()
        prompt_hashes.add(prompt_hash)
        write(output / f"{variant}-model.json", {"requests": backend.requests, "replies": backend.replies,
                                               "result": result, "mcp": trace})
        report["variants"][variant] = {"status": result["result"]["status"], "analysis": result["result"].get("analysis"),
                                       "error_code": result["result"].get("error_code"), "mcp": trace,
                                       "system_prompt_sha256": prompt_hash, "http_input_verified": True}
        print(variant + ": actual Ollama input verified; result=" + result["result"]["status"], flush=True)
    assert len(prompt_hashes) == 1
    write(output / "model-comparison.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("setup", "collect", "model"))
    parser.add_argument("--runtime", type=Path, default=SRC / ".runtime/295-prefix")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--baseline", default="02fecd97fd15048a4c01cce16ced8a617b953e70")
    parser.add_argument("--model-volume", default="ap-eye-service_ollama_data")
    parser.add_argument("--subnet", default="10.252.95.0/24")
    parser.add_argument("--model", default="qwen3:1.7b")
    parser.add_argument("--num-threads", type=int, default=4)
    args = parser.parse_args()
    if args.output is None:
        args.output = args.runtime / "evidence"
    {"setup": setup, "collect": collect, "model": model}[args.mode](args)


if __name__ == "__main__":
    main()
