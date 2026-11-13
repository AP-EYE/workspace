"""Exercise the real isolated model-link with a stub backend, without LLM inference."""

import argparse
import json
import secrets
from pathlib import Path

from scopeweaver_lab.lab import Docker, save, wait_for
from scopeweaver_lab.policy import LABEL, UID
from scopeweaver_lab.routes_isolation import model_budget
from scopeweaver_lab.routes_lab import RoutesLab


BACKEND = """import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
p=Path('/work/stub-model.json'); p.write_text(json.dumps({'calls':0}))
class H(BaseHTTPRequestHandler):
 def do_POST(self):
  self.rfile.read(int(self.headers['Content-Length']))
  p.write_text(json.dumps({'calls':json.loads(p.read_text())['calls']+1}))
  self.send_response(200); self.send_header('Content-Length','2'); self.end_headers(); self.wfile.write(b'{}')
 def log_message(self,*args): pass
ThreadingHTTPServer(('127.0.0.1',11434),H).serve_forever()
"""

PROBE = """import http.client,json,socket
from pathlib import Path
from scopeweaver_lab.bridge import start_link
from scopeweaver_lab.policy import local_namespace
channel=start_link('model',frontend=True)
statuses=[]
try:
 for _ in range(COUNT):
  c=http.client.HTTPConnection('127.0.0.1',11434,timeout=10)
  c.request('POST','/v1/chat/completions',b'{}',{'Content-Type':'application/json'})
  r=c.getresponse(); statuses.append(r.status); r.read(); c.close()
 bypass=socket.socket(); bypass.settimeout(.2)
 direct_model_unreachable=bypass.connect_ex(('127.0.0.1',11435))!=0; bypass.close()
 print(json.dumps({'statuses':statuses,'namespace':local_namespace(),
  'budget_db_absent':not Path('/work/model-budget.sqlite3').exists(),
  'direct_model_unreachable':direct_model_unreachable}))
finally:
 channel.shutdown(); channel.server_close()
"""


def verify(output):
    output.mkdir(parents=True, exist_ok=False)
    lab = RoutesLab(Docker(), output)
    run_id = secrets.token_hex(12)
    lab_id = secrets.token_hex(6)
    lab.state = {"run_id": lab_id, "engine_id": lab.docker.text("info", "--format", "{{.ID}}"),
                 "containers": {}, "volumes": {}, "networks": [],
                 "original_containers": lab.docker.text("ps", "-aq", "--no-trunc").splitlines()}
    volume = "ape105-" + lab_id + "-model"
    try:
        lab.docker.run("volume", "create", "--label", f"{LABEL}={lab_id}", volume)
        lab.state["volumes"]["model"] = volume
        lab.remember()
        lab.run_container("init", lab.lock["images"]["python"], user="0:0",
            volumes=[f"type=volume,src={volume},dst=/channels/model"],
            command=["python", "-c", "import os; os.chmod('/channels/model',0o777)"])
        assert lab.docker.text("wait", lab.name("init")) == "0"
        lab.python_role("model-link", channels=["model"], settings=lab.model_link_settings())
        wait_for(lambda: lab.docker.read(lab.name("model-link"), "/work/model-link.json"), "budget ingress")
        lab.docker.run("exec", "-d", "--user", UID, lab.name("model-link"), "python", "-c", BACKEND)
        wait_for(lambda: lab.docker.read(lab.name("model-link"), "/work/stub-model.json"), "stub model")
        # Same immutable channel wiring as Worker; no Worker binary or real model is launched.
        lab.python_role("worker", channels=["model"], readonly=True, release=False)
        model_budget(lab, "arm", run_id, 2)
        first = json.loads(lab.docker.execute(lab.name("worker"), PROBE.replace("COUNT", "3")).stdout)
        assert first["statuses"] == [200, 200, 429], first
        assert first["budget_db_absent"] and first["direct_model_unreachable"]
        counter = model_budget(lab, "close", run_id)
        assert counter["admitted_calls"] == 2 and counter["limit_denials"] == 1
        stopped = json.loads(lab.docker.execute(lab.name("worker"), PROBE.replace("COUNT", "1")).stdout)
        assert stopped["statuses"] == [409], stopped
        assert lab.docker.read(lab.name("model-link"), "/work/stub-model.json")["calls"] == 2
        model_ns = lab.docker.read(lab.name("model-link"), "/work/namespace.json")["netns"]
        assert first["namespace"]["netns"] != model_ns
        result = {"passed": True, "real_model_inference": False, "upstream": "local stub",
                  "admitted_http_requests": 2, "limit_response": 429, "closed_response": 409,
                  "separate_namespaces": True, "worker_cannot_access_counter_or_upstream": True}
        save(output / "verification.json", result)
        return result
    finally:
        lab.down()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.output)))
