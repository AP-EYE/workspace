"""Controller operations inside the isolated Worker; outputs exclude credentials."""

import json
import secrets
import sys
import time
from pathlib import Path

from ap_eye.scanner.scopeweaver import ScopeWeaverClient, TOOL_KEY, get_tool_spec, unwrap_result
from ap_eye.targets import parse_config
from .worker_limits import AGENT_SECONDS, RUN_SECONDS


WORKER_PROMPT = (
    "You are a bounded read-evidence collection Worker in an authorized local test. "
    "Complete only the assigned intent. Use the registered ap_eye_get_read tool; do not use Bash, scripts, HTTP clients, "
    "MCP, web search or other tools for this task. You cannot approve requests, change limits or choose target URLs. "
    "Call ap_eye_get_read exactly once for account bob and then exactly once for account alice, api_key detail, object_id 6. "
    "Read both actual tool results, return their evidence and execution.request_id, and stop. "
    "Never invent tool results or make normal/BOLA judgments. HTTP adapter errors are not target HTTP 403 responses. "
    "If a tool fails, report the failure without retrying or declaring a successful scan."
)


def client():
    path = Path("/work/probe-token")
    if not path.exists():
        token = ScopeWeaverClient().request("POST", "/api/auth/init", {"password": secrets.token_urlsafe(24)})["token"]
        path.write_text(token)
        path.chmod(0o600)
    return ScopeWeaverClient(path.read_text())


def control(case):
    return json.loads(Path(f"/runtime/control-{case}.json").read_text())


def register(case):
    c, config = client(), control(case)
    spec = get_tool_spec(parse_config(config["config"]), config["caller_token"])
    flag = Path("/work/get-tool-registered")
    c.register(spec, replace=flag.exists())
    flag.write_text("registered")
    tools = c.request("GET", "/api/tools")
    rows = tools["tools"] if isinstance(tools, dict) else tools
    actual = next(row for row in rows if row["key"] == TOOL_KEY)
    for field in ("key", "kind", "agents", "enabled", "deferred", "schema", "exec"):
        if actual[field] != spec[field]:
            raise RuntimeError("Registered tool mismatch: " + field)
    public = {key: spec[key] for key in ("key", "kind", "agents", "enabled", "deferred", "schema")}
    public["adapter_url"], public["method"] = spec["exec"]["url"], spec["exec"]["method"]
    public["caller_auth"] = "fresh run-scoped server header; excluded from model schema"
    return public


def controlled(case):
    c, config = client(), control(case)
    spec = get_tool_spec(parse_config(config["config"]), config["caller_token"])
    bob = {"api_key": "detail", "object_id": "6", "account": "bob"}
    rows = []
    if case == "controlled":
        selections = [("out_of_scope", {**bob, "object_id": "999"}),
                      ("unknown_account", {**bob, "account": "outside"}),
                      ("owner", bob), ("reader", {**bob, "account": "alice"}), ("request_budget", bob)]
    else:
        if case == "time-budget":
            time.sleep(1.2)
        selections = [(case, bob)]
    for label, selection in selections:
        value = unwrap_result(c.test(spec, selection), expected_account=selection["account"])
        rows.append({"case": label, "selection": selection, **value})
    return rows


def start_worker():
    c = client()
    expected_settings = {"workers": 1, "llm_max_concurrent": 1, "llm_pool_enabled": False, "llm_pool_bind_fallback": False}
    c.request("PUT", "/api/settings", expected_settings)
    actual_settings = c.request("GET", "/api/settings")
    if any(actual_settings.get(key) != value for key, value in expected_settings.items()):
        raise RuntimeError("Worker concurrency/provider pool settings mismatch")
    agents = {}
    for key, turns in (("worker", 5), ("goals", 1), ("planner", 1)):
        expected = {"max_turns": turns, "run_seconds": AGENT_SECONDS, "web_search": False, "interactive_shell": False}
        c.request("PUT", f"/api/agents/{key}/config", expected)
        actual = c.request("GET", f"/api/agents/{key}")["agent"]
        if any(actual.get(field) != value for field, value in expected.items()) or actual.get("llm_profile_id") is not None:
            raise RuntimeError("Agent runtime settings mismatch")
        agents[key] = expected
    c.request("PUT", "/api/agents/worker/prompt", {"template": WORKER_PROMPT, "note": "#106 bounded tool integration, not autonomous performance"})
    if c.request("GET", "/api/agents/worker")["prompt"] != WORKER_PROMPT:
        raise RuntimeError("Worker prompt readback mismatch")
    from .model import model_lock
    model = model_lock()["server"]
    llm = c.request("GET", "/api/llm")
    expected_llm = {"configured": True, "provider": model["provider"], "model": model["alias"],
                    "base_url": model["base_url"], "proxy": "", "context_window_k": model["context_tokens"] // 1024}
    if any(llm.get(key) != value for key, value in expected_llm.items()):
        raise RuntimeError("Actual local provider settings mismatch")
    value = c.request("POST", "/api/tasks", {
        "name": "AP-EYE #106 bounded GET integration", "description": "Authorized local Memos read-evidence test through ap_eye_get_read only.",
        "goal": "Use ap_eye_get_read with api_key detail and object_id 6 once as bob, then once as alice. Return both actual evidence rows and their adapter request IDs. Do not make a BOLA judgment; stop after these two reads.",
        "timeout_seconds": RUN_SECONDS, "plan_heartbeat_seconds": RUN_SECONDS, "seed_first_intent": True, "coverage_enabled": False,
    })
    Path("/work/worker-task.json").write_text(json.dumps(value))
    value["integration_settings"] = {"settings": expected_settings, "agents": agents, "llm": expected_llm,
                                     "worker_prompt": WORKER_PROMPT}
    return value


def activity():
    c = client()
    task = json.loads(Path("/work/worker-task.json").read_text())
    task_id = str(task["id"])
    # /history without session means Main only in v0.9.0, not Worker history.
    response = c.request("GET", f"/api/exploration/activity?task={task_id}&since=0&limit=500")
    if len(response["items"]) >= 500:
        raise RuntimeError("Bounded task produced more activity than the verifier can inspect")
    rows = []
    for row in response["items"]:
        # Exclude arbitrary model reasoning, shell outputs and configuration values.
        keep = {key: row[key] for key in ("seq", "intent_id", "worker", "kind", "tool", "tool_use_id", "is_error", "ts",
                                         "input_tokens", "output_tokens", "turn_id", "run_id") if key in row}
        if row.get("tool") == TOOL_KEY:
            detail = c.request("GET", f"/api/exploration/activity/{row['seq']}?task={task_id}")["detail"]
            keep["detail"] = detail
        rows.append(keep)
    return {"task_id": task_id, "task": c.request("GET", "/api/tasks/" + task_id), "activity": rows}


def main():
    action = sys.argv[1]
    if action == "register":
        value = register(sys.argv[2])
    elif action == "controlled":
        value = controlled(sys.argv[2])
    elif action == "start":
        value = start_worker()
    elif action == "activity":
        value = activity()
    elif action == "isolation":
        from .probe import blocked
        value = blocked(json.loads(Path("/runtime/settings.json").read_text()), json.load(sys.stdin),
                        client().token, prepared_model=True)
    elif action == "pause":
        task = json.loads(Path("/work/worker-task.json").read_text())
        value = client().request("POST", "/api/tasks/" + str(task["id"]) + "/control", {"action": "pause"})
    else:
        raise ValueError("Unknown controller action")
    print(json.dumps(value, ensure_ascii=False))


if __name__ == "__main__":
    main()
