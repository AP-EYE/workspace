"""Controller calls into real ScopeWeaver v0.9.0, not a replacement LLM loop."""

import json
import http.client
import sys
from pathlib import Path

from ap_eye.scanner.scopeweaver import get_tool_spec
from .worker_probe import client
from .routes_config import experiment_config

AKTO_TOOL = "ap_eye_akto_check"
READ_TOOL = "ap_eye_get_read"
PROMPT = (
    "You collect read evidence for one authorized local API case. Only use the supplied ap_eye tools. "
    "Do not call TodoWrite or any planning tool. Do not write a plan. Begin immediately with the first required ap_eye tool call. "
    "You cannot approve, change limits, choose URLs, supply credentials or run shell/network commands. "
    "Do not repeat a successful account read. Tool evidence contains account,status,record_id,owner,error. "
    "Collect actual evidence for both named accounts, then reply with only DONE and stop; the controller already stores the tool evidence. "
    "Never invent evidence or decide NORMAL/BOLA. Akto NO_ALERT/NOT_SELECTED is not evidence of authorized access. "
    "If Akto returns only one account, use ap_eye_get_read for the missing account. "
    "Adapter failures are not target HTTP 403. After a failed read report the failure without retries."
)


def configure(command):
    c = client()
    flag = Path("/work/routes-configured")
    if not flag.exists():
        c.request("PUT", "/api/settings", {"workers": 1, "llm_max_concurrent": 1,
                  "llm_pool_enabled": False, "llm_pool_bind_fallback": False})
        tools = c.request("GET", "/api/tools")
        for row in tools["tools"] if isinstance(tools, dict) else tools:
            if row.get("kind") != "http" and "worker" in (row.get("agents") or []):
                c.request("PUT", "/api/tools/" + row["key"], {
                    "description": row["description"], "schema": row["schema"],
                    "agents": [a for a in row["agents"] if a != "worker"], "enabled": row["enabled"]})
        for key, turns in (("worker", 5), ("planner", 1), ("goals", 1)):
            c.request("PUT", f"/api/agents/{key}/config", {"max_turns": turns, "run_seconds": 720,
                      "web_search": False, "interactive_shell": False})
        flag.write_text("ready")
    c.request("PUT", "/api/agents/worker/prompt", {"template": PROMPT, "note": "#127 matched known-object pilot"})
    c.request("PUT", "/api/agents/planner/prompt", {"template": "A single bounded read task is already seeded. Do not create additional intents. Return DONE.", "note": "#127 fixed single-intent pilot"})
    c.request("PUT", "/api/agents/goals/prompt", {"template": "This is one fully specified evidence collection objective. Call set_goals exactly once with one concise goal. After success, reply only DONE. Do not call other tools or repeat the goal.", "note": "#127 fixed single-objective pilot"})
    spec = get_tool_spec(experiment_config(command["config"], self_account=command.get("self_account")), command["caller_token"])
    registered = Path("/work/routes-read-tool")
    c.request("PUT" if registered.exists() else "POST", "/api/tools/custom" + ("/" + READ_TOOL if registered.exists() else ""), spec)
    registered.write_text("ready")
    akto = {"key": AKTO_TOOL, "kind": "http", "agents": ["worker"], "enabled": command["route"] == "R1", "deferred": False,
            "description": "Run the three frozen Akto read tests once for this approved case. Returns native stages and actual collected account evidence. Read missing accounts with ap_eye_get_read. Repeated calls reuse this run, never renew budgets.",
            "schema": {"type": "object", "additionalProperties": False, "required": ["case_id"],
                       "properties": {"case_id": {"type": "string", "enum": [command["case_id"]]}}},
            "exec": {"method": "POST", "url": "http://127.0.0.1:52175/v1/akto", "timeout_ms": 60000,
                     "headers": {"Content-Type": "application/json", "Authorization": "Bearer " + command["caller_token"]},
                     "body": '{"case_id":"{case_id}"}', "use_recording_proxy": False}}
    registered = Path("/work/routes-akto-tool")
    c.request("PUT" if registered.exists() else "POST", "/api/tools/custom" + ("/" + AKTO_TOOL if registered.exists() else ""), akto)
    registered.write_text("ready")


def start(command):
    configure(command)
    case = command["case"]
    goal = f"Case {case['case_id']}. Collect evidence for api_key read, object_id {case['object_id']}, owner account {case['owner']} and reader account {case['reader']}. "
    if command["route"] == "R1":
        goal += f"First call {AKTO_TOOL} with case_id {case['case_id']}. Then call ap_eye_get_read only for accounts missing from its evidence. "
    elif command["route"] in {"R2", "R2S"}:
        goal += "The prior stage returned this observed evidence: " + json.dumps(command["prefeed"]["akto"], ensure_ascii=False) + ". Read only missing accounts. "
    elif command.get("self_account"):
        goal += f"This is a self-read control. Call ap_eye_get_read once as {case['owner']}. No other account is approved. "
    else:
        goal += f"Call ap_eye_get_read once as {case['owner']}, then once as {case['reader']}. "
    goal += "Do not call TodoWrite. After receiving the account results reply only DONE and stop. Do not decide BOLA."
    obj = command["config"]["apis"][0]["objects"][0]
    context = {"api": {k: v for k, v in command["config"]["apis"][0].items() if k != "objects"},
               "policy": obj.get("policy"), "accounts": [{"name": a["name"], "principal": a["principal"]} for a in command["config"]["accounts"]
                   if not command.get("self_account") or a["name"] == command["self_account"]]}
    goal += " Approved context: " + json.dumps(context)
    task = client().request("POST", "/api/tasks", {"name": "AP-EYE #127 " + command["run_id"],
        "description": "Authorized bounded known-object read evidence collection.", "goal": goal,
        "timeout_seconds": command["config"]["max_duration_seconds"], "plan_heartbeat_seconds": 900,
        "seed_first_intent": True, "coverage_enabled": False})
    Path("/work/route-task.json").write_text(json.dumps(task))
    return {"task_id": str(task["id"]), "goal": goal, "worker_prompt": PROMPT}


def activity():
    task_id = str(json.loads(Path("/work/route-task.json").read_text())["id"])
    c = client()
    response = c.request("GET", f"/api/exploration/activity?task={task_id}&since=0&limit=500")
    if len(response["items"]) >= 500:
        raise RuntimeError("Activity limit exceeded")
    rows = []
    for row in response["items"]:
        keep = {k: row[k] for k in ("seq", "intent_id", "worker", "kind", "tool", "tool_use_id", "is_error", "ts",
                                   "input_tokens", "output_tokens", "turn_id", "run_id") if k in row}
        if row.get("tool") in {READ_TOOL, AKTO_TOOL}:
            keep["detail"] = c.request("GET", f"/api/exploration/activity/{row['seq']}?task={task_id}")["detail"]
        rows.append(keep)
    return {"task_id": task_id, "activity": rows}


def controlled(command):
    """No LLM: drive the real ScopeWeaver HTTP executor with a fixed policy."""
    configure(command)
    c = client()
    value = c.request("GET", "/api/tools")
    tools = {r["key"]: r for r in value["tools"] if r["key"] in {READ_TOOL, AKTO_TOOL}}
    calls = []
    def call(key, selection):
        conn = http.client.HTTPConnection("127.0.0.1", 8787, timeout=65)
        try:
            conn.request("POST", "/api/tools/custom/test", json.dumps({"kind": "http", "exec": tools[key]["exec"], "params": selection}),
                         {"Content-Type": "application/json", "Authorization": "Bearer " + c.token})
            response = conn.getresponse()
            result = json.loads(response.read())
            calls.append({"tool": key, "selection": selection, "result": result})
            if response.status != 200 or result.get("is_error"):
                return {}
            wrapper = json.loads(result["output"])
            return json.loads(wrapper["body"]) if wrapper["status"] == 200 else {}
        finally:
            conn.close()
    evidence = command.get("prefeed", {}).get("akto", {}).get("evidence", [])
    if command["route"] == "R1":
        evidence = call(AKTO_TOOL, {"case_id": command["case_id"]}).get("evidence", [])
    case = command["case"]
    seen = {r["account"] for r in evidence}
    for account in dict.fromkeys((case["owner"], case["reader"])):
        if account not in seen:
            call(READ_TOOL, {"api_key": "read", "object_id": str(case["object_id"]), "account": account})
    return {"mode": "controlled_http_executor_no_llm", "calls": calls}


def main():
    if sys.argv[1] == "start":
        result = start(json.loads(Path("/runtime/route-worker-" + sys.argv[2] + ".json").read_text()))
    elif sys.argv[1] == "controlled":
        result = controlled(json.loads(Path("/runtime/route-worker-" + sys.argv[2] + ".json").read_text()))
    elif sys.argv[1] == "activity":
        result = activity()
    elif sys.argv[1] == "pause":
        task_id = str(json.loads(Path("/work/route-task.json").read_text())["id"])
        result = client().request("POST", f"/api/tasks/{task_id}/control", {"action": "pause"})
    else:
        raise ValueError("Unknown action")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
