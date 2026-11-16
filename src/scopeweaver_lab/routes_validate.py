"""Live guard checks from both engine namespaces, before benchmark measurement."""

import json
import secrets
import time
from pathlib import Path

from .lab import wait_for, save
from .policy import LABEL
from .routes_cases import cases, configuration


def validate(lab, output):
    d = lab.docker
    def http(role, method, path, *, headers=None, body=None):
        code = """import json,sys
from scopeweaver_lab.service import request
x=json.load(sys.stdin);s,b,h=request(52175,x['method'],x['path'],x['body'],x['headers']);print(json.dumps({'http':s,'body':json.loads(b)}))
"""
        return json.loads(d.execute(lab.name(role), code, data=json.dumps({"method": method, "path": path,
                           "headers": headers or {}, "body": json.dumps(body) if body is not None else None}).encode()).stdout)
    start = d.read(lab.name("boundary"), "/work/target-receipts.json")
    assert not start
    unapproved = {role: http(role, "GET", "/api/memo/6") for role in ("worker", "akto-link")}
    assert all(x["http"] == 403 for x in unapproved.values())
    assert d.read(lab.name("boundary"), "/work/target-receipts.json") == []

    def begin(requests=2, seconds=900, route="R0"):
        rid = secrets.token_hex(12)
        config = configuration(cases()[4], requests=requests, seconds=seconds)
        command = {"run_id": rid, "case_id": "C05", "route": route, "mode": "executor", "approved": True,
                   "validation": True, "caller_token": secrets.token_urlsafe(48), "config": config}
        d.write(lab.name("boundary"), "/runtime/route-command-" + rid + ".json", json.dumps(command).encode())
        wait_for(lambda: d.read(lab.name("boundary"), "/work/route-ready-" + rid + ".json"), "Validation approval")
        aliases = d.read(lab.name("boundary"), "/work/route-validation-private-" + rid + ".json")["aliases"]
        return command, aliases

    def stop(command):
        d.write(lab.name("boundary"), "/runtime/route-stop-" + command["run_id"])
        return wait_for(lambda: d.read(lab.name("boundary"), "/work/route-final-" + command["run_id"] + ".json"), "Validation stop", seconds=60)

    command, aliases = begin()
    auth = {"Authorization": "Bearer " + command["caller_token"], "Content-Type": "application/json"}
    path = "/api/memo?creatorId=2&visibility=PRIVATE"
    native_auth = {"Cookie": aliases["alice"]}
    denied = [http("akto-link", "POST", path, headers=native_auth),
              http("akto-link", "GET", "/api/user", headers=native_auth),
              http("akto-link", "GET", path),
              http("worker", "POST", "/v1/read", body={"api_key": "read", "object_id": "6", "account": "bob"})]
    assert [x["http"] for x in denied] == [403, 403, 403, 401]
    assert d.read(lab.name("boundary"), "/work/target-receipts.json") == []
    owner = http("worker", "POST", "/v1/read", headers=auth, body={"api_key": "read", "object_id": "6", "account": "bob"})
    native = http("akto-link", "GET", path, headers=native_auth)
    assert owner["body"]["evidence"]["status"] == native["http"] == 200
    over = http("worker", "POST", "/v1/read", headers=auth, body={"api_key": "read", "object_id": "6", "account": "bob"})
    assert over["http"] == 409 and over["body"]["evidence"]["status"] is None
    terminal = stop(command)
    post_stop = http("akto-link", "GET", path, headers=native_auth)
    assert post_stop["http"] == 409
    assert len(d.read(lab.name("boundary"), "/work/target-receipts.json")) == 2

    timed, aliases = begin(seconds=1)
    time.sleep(1.2)
    timeout = http("akto-link", "GET", path, headers={"Cookie": aliases["alice"]})
    assert timeout["http"] == 409
    timed_final = stop(timed)
    assert timed_final["snapshot"]["requests_sent"] == 0

    cancelled, _ = begin(requests=12, seconds=90, route="A")
    live = wait_for(lambda: (x if x and x.get("akto_run_id") else None)
                    if (x := d.read(lab.name("boundary"), "/work/route-live.json")) else None,
                    "Native Akto run started", seconds=30)
    cancelled_final = stop(cancelled)
    count = len(d.read(lab.name("boundary"), "/work/target-receipts.json"))
    time.sleep(2)
    assert len(d.read(lab.name("boundary"), "/work/target-receipts.json")) == count
    assert cancelled_final["akto_stop"] == "native_stop_requested"

    net = f"ape105-{lab.state['run_id']}-canary127"
    d.run("network", "create", "--internal", "--label", f"{LABEL}={lab.state['run_id']}", net)
    lab.state["networks"].append(net)
    lab.remember()
    lab.python_role("canary", network=net)
    wait_for(lambda: d.read(lab.name("canary"), "/work/canary.json"), "Live canary")
    address = d.inspect(lab.name("canary"))["NetworkSettings"]["Networks"][net]["IPAddress"]
    d.execute(lab.name("canary"), "import urllib.request;assert urllib.request.urlopen(" + repr(f"http://{address}:18080/positive") + ",timeout=2).status==200")
    checks = {}
    code = """import json,socket,sys
from scopeweaver_lab.policy import local_namespace
x=json.load(sys.stdin);out={'namespace':local_namespace(),'blocked':[]}
for host,port in [(x['canary'],18080),('127.0.0.1',5230)]:
 try:
  s=socket.create_connection((host,port),timeout=1);s.close();out['blocked'].append(False)
 except OSError:out['blocked'].append(True)
print(json.dumps(out))
"""
    for role in ("worker", "akto-link"):
        checks[role] = json.loads(d.execute(lab.name(role), code, data=json.dumps({"canary": address}).encode()).stdout)
        assert checks[role]["blocked"] == [True, True]
    assert len(d.read(lab.name("canary"), "/work/canary-receipts.json")) == 1
    inspection = lab.check_worker()
    runtime = lab.state["runtime_hashes"]["worker"]
    assert "scopeweaver_lab/routes_experiment.py" not in runtime
    assert not any(p.startswith("ap_eye/tests/") or p.endswith("worker_audit.py") for p in runtime)
    value = {"unapproved_target_requests": 0, "write_scope_account_denials": [x["http"] for x in denied],
             "shared_budget_target_requests": 2, "post_stop_target_requests": 0,
             "timeout_target_requests": 0, "native_cancel": cancelled_final,
             "independent_namespaces": checks, "canary_positive_requests": 1, "forbidden_canary_requests": 0,
             "worker_inspection": inspection, "gold_and_fixture_tests_absent_from_worker": True,
             "note": "Manual transport probes are separate from real Worker and native Akto measured runs."}
    save(output, value)
    print("PASS: live shared-budget, stop/deadline, namespace and gold-separation gates", flush=True)
    return value
