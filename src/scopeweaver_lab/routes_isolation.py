"""Trusted host lifecycle: never carry a native executor or model task into the next run."""

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit

from .lab import wait_for
from .model import model_lock
from .policy import CHANNELS, LABEL
from .routes_lab import AKTO_IMAGES
from .model_budget import DEFAULT_MAX_LLM_CALLS, validate_limit


def remove_role(lab, role):
    name = lab.state["containers"].get(role)
    if name is None:
        return
    info = lab.docker.inspect(name)
    expected = f"ape105-{lab.state['run_id']}-{role}"
    if name != expected or info["Config"].get("Labels", {}).get(LABEL) != lab.state["run_id"]:
        raise ValueError("Refusing to remove an unowned experiment service")
    lab.docker.run("rm", "-f", name)
    del lab.state["containers"][role]
    lab.remember()


def initialize(lab):
    if hasattr(lab, "_route_worker_settings"):
        return
    private, binary = lab.directory / "restart-private.json", lab.directory / "scopeweaver.bin"
    if private.exists() and binary.exists():
        saved = json.loads(private.read_text())
        if saved["lab_run_id"] != lab.state["run_id"]:
            raise ValueError("Restart credentials belong to a different disposable lab")
        lab._route_worker_settings = saved["worker_settings"]
        lab._route_worker_binary = binary.read_bytes()
        lab._route_native_environment = saved["native_environment"]
        lab._route_native_command = saved["native_command"]
    else:
        lab._route_worker_settings = lab.docker.read(lab.name("worker"), "/runtime/settings.json")
        lab._route_worker_binary = lab.docker.run("exec", lab.name("worker"), "cat", "/runtime/scopeweaver").stdout
        native = lab.docker.inspect(lab.name("akto-testing"))
        if native["Config"]["Image"] != AKTO_IMAGES["akto-testing"]:
            raise ValueError("Native execution image changed")
        lab._route_native_environment = native["Config"]["Env"]
        lab._route_native_command = native["Config"]["Cmd"]
        private.write_text(json.dumps({"lab_run_id": lab.state["run_id"], "worker_settings": lab._route_worker_settings,
                                       "native_environment": lab._route_native_environment,
                                       "native_command": lab._route_native_command}))
        binary.write_bytes(lab._route_worker_binary)
        private.chmod(0o600)
        binary.chmod(0o600)
    if hashlib.sha256(lab._route_worker_binary).hexdigest() != lab.lock["scopeweaver"]["binary_sha256"]:
        raise ValueError("Worker binary changed")
    lab._route_drained = set()
    lab._route_database = "scopeweaver"


def model_budget(lab, action, run_id, max_calls=DEFAULT_MAX_LLM_CALLS, *, enabled=True):
    """Control the independent ingress only from the trusted host, never Worker HTTP."""
    if action not in {"arm", "snapshot", "close"}:
        raise ValueError("Unknown model budget operation")
    info = lab.docker.read(lab.name("model-link"), "/work/model-link.json")
    if not info or not info.get("call_budget_enforced"):
        raise ValueError("Create a fresh lab with the model call budget proxy")
    code = """import json,sys
from scopeweaver_lab.model_budget import ModelCallBudget
p=json.load(sys.stdin); b=ModelCallBudget()
result=b.arm(p['run_id'],p['max_calls'],enabled=p['enabled']) if p['action']=='arm' else getattr(b,p['action'])(p['run_id'])
print(json.dumps(result))
"""
    result = lab.docker.execute(lab.name("model-link"), code,
        data=json.dumps({"action": action, "run_id": run_id, "max_calls": validate_limit(max_calls), "enabled": enabled}).encode())
    return json.loads(result.stdout)


def prepare(lab, run_id, route, mode, *, max_llm_calls=DEFAULT_MAX_LLM_CALLS):
    validate_limit(max_llm_calls)
    initialize(lab)
    remove_role(lab, "akto-testing")
    fresh_worker = mode == "worker" or "worker" not in lab.state["containers"]
    if fresh_worker:
        remove_role(lab, "worker")
        remove_role(lab, "model")
        if not re.fullmatch("[a-f0-9]{24}", run_id):
            raise ValueError("Unexpected database suffix")
        database = "route_" + run_id
        lab.docker.run("exec", lab.name("database"), "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-c",
                       f"CREATE DATABASE {database} OWNER scopeweaver;")
        lab._route_database = database
        model_budget(lab, "arm", run_id, max_llm_calls, enabled=mode == "worker")
        pin = model_lock()
        lab.start_model_process(pin, "ape106-model-" + pin["weights"]["sha256"][:16])
        lab.wait_model()
        settings = dict(lab._route_worker_settings)
        parts = urlsplit(settings["postgres_dsn"])
        settings["postgres_dsn"] = urlunsplit(parts._replace(path="/" + database))
        lab.python_role("worker", channels=list(CHANNELS), readonly=True, release=False,
                        binary=lab._route_worker_binary, settings=settings)
        lab.check_worker()
        lab.docker.write(lab.name("worker"), "/runtime/ready")
        lab.wait_health()
    else:
        model_budget(lab, "arm", run_id, max_llm_calls, enabled=False)
    if route in {"A", "R1", "R2"}:
        extra = [part for value in lab._route_native_environment for part in ("-e", value)]
        extra += ["--memory", "2g", "--pids-limit", "512", "--tmpfs", "/tmp:rw,size=128m,mode=1777"]
        lab.run_container("akto-testing", AKTO_IMAGES["akto-testing"],
                          network="container:" + lab.name("akto-link"), extra=extra,
                          command=lab._route_native_command)
    identities = {r: lab.docker.inspect(lab.name(r))["Id"] for r in ("worker", "model", "akto-testing")
                  if r in lab.state["containers"]}
    return {"fresh_worker_database_and_model": fresh_worker, "container_ids": identities,
            "fresh_native_executor": route in {"A", "R1", "R2"},
            "scopeweaver_binary_verified": True}


def drain_native(lab, run_id):
    if run_id in lab._route_drained:
        return
    value = lab.docker.read(lab.name("boundary"), "/work/route-live.json")
    if not value or value["run_id"] != run_id or value.get("akto") is None:
        return
    remove_role(lab, "akto-testing")
    native_id = value.get("akto_run_id")
    if native_id:
        code = ("from scopeweaver_lab.routes_run import akto_api; "
                "akto_api('/api/stopTest',{'testingRunHexId':" + repr(native_id) + "})")
        lab.docker.execute(lab.name("boundary"), code)
    lab.docker.write(lab.name("boundary"), "/runtime/route-native-drained-" + run_id)
    lab._route_drained.add(run_id)


def wait_phase(lab, run_id, path, description, seconds=90):
    def ready():
        drain_native(lab, run_id)
        return lab.docker.read(lab.name("boundary"), path)
    return wait_for(ready, description, seconds=seconds)


def controlled(lab, run_id, callback):
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(callback)
        while not future.done():
            drain_native(lab, run_id)
            time.sleep(.2)
        return future.result()


def finish(lab, run_id, mode):
    try:
        budget = model_budget(lab, "close", run_id)
    except Exception:
        budget = None  # Missing counter evidence must not prevent forced teardown.
    drain_native(lab, run_id)
    remove_role(lab, "akto-testing")
    result = {"native_executor_absent": "akto-testing" not in lab.state["containers"], "llm_call_budget": budget}
    if mode == "worker":
        code = """import json
from scopeweaver_lab.service import request
s,b,h=request(11434,'GET','/slots');assert s==200
print(json.dumps({'active_slots':sum(bool(r.get('is_processing')) for r in json.loads(b))}))
"""
        observed = lab.docker.execute(lab.name("model-link"), code, check=False)
        result["model_active_slots_before_forced_stop"] = json.loads(observed.stdout)["active_slots"] if observed.returncode == 0 else None
        remove_role(lab, "worker")
        remove_role(lab, "model")
        result["worker_and_model_absent"] = True
        sql = """SELECT COALESCE(json_agg(x),'[]') FROM
          (SELECT id,ts,task_id,exploration_id,worker,model,latency_ms,input_tokens,output_tokens,
                  cache_read,cache_write,reasoning_tokens,status FROM llm_usage ORDER BY id) x;"""
        rows = json.loads(lab.docker.text("exec", lab.name("database"), "psql", "-U", "postgres", "-d", lab._route_database, "-At", "-c", sql))
        result["llm_usage"] = [{"run_id": run_id, **r} for r in rows]
        if lab._route_database != "route_" + run_id or not re.fullmatch("[a-f0-9]{24}", run_id):
            raise ValueError("Refusing to drop an unrelated database")
        lab.docker.run("exec", lab.name("database"), "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-c",
                       f"DROP DATABASE {lab._route_database} WITH (FORCE);")
        result["disposable_database_dropped"] = True
    receipts = lab.docker.read(lab.name("boundary"), "/work/target-receipts.json")
    time.sleep(.2)
    result["post_stop_target_requests"] = len(lab.docker.read(lab.name("boundary"), "/work/target-receipts.json")) - len(receipts)
    if result["post_stop_target_requests"]:
        raise ValueError("Target requests continued after revocation")
    return result
