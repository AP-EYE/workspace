"""Disposable #127 matched-route experiment; reuses the #105/#106 lab."""

import argparse
import json
import secrets
import hashlib
from pathlib import Path

from .lab import Docker, wait_for, save
from .policy import CHANNELS, LABEL
from .worker_lab import WorkerLab

AKTO_IMAGES = {
    "mongo": "mongo@sha256:59448b028874b9ce3150cc692a3f85e8beed92cb8dc9479bdc3fd453b70e1fb1",
    "akto-dashboard": "aktosecurity/akto-api-security-dashboard@sha256:9d29015de04c11ad715e75fd23fb82cd35db1452f92ab43ae7a3b3fef09c6f64",
    "akto-testing": "aktosecurity/akto-api-testing@sha256:a53205e44f55feb3f7e00d963cb591c66f34c32d9ec3c3d10a4bfa4b2e7157e3",
}


class RoutesLab(WorkerLab):
    def runtime_files(self, role, files):
        # Evaluation labels and host scheduling are never supplied to either engine.
        files = {k: v for k, v in files.items() if k not in {
            "scopeweaver_lab/" + name for name in ("routes_experiment.py", "routes_isolation.py",
                "routes_catalog.py", "routes_accounting.py", "routes_journal.py", "routes_wger.py", "routes_compat.py")}}
        if role != "worker":
            return files
        modules = {"__init__.py", "service.py", "bridge.py", "policy.py", "worker_probe.py", "worker_limits.py", "routes_worker.py", "routes_config.py"}
        return {k: v for k, v in files.items()
                if not k.startswith("ap_eye/tests/") and k != "memos-local.json"
                and (not k.startswith("scopeweaver_lab/") or k.split("/")[-1] in modules or k.endswith(".lock.json"))}

    def python_role(self, role, **kwargs):
        if role == "boundary":
            kwargs["channels"] = [*kwargs["channels"], "akto"]
        return super().python_role(role, **kwargs)

    def start_model(self):
        super().start_model()
        name = f"ape105-{self.state['run_id']}-akto"
        self.docker.run("volume", "create", "--label", f"{LABEL}={self.state['run_id']}", name)
        self.state["volumes"]["akto"] = name
        self.remember()
        # The extra control channel is never mounted in the Worker.
        self.run_container("akto-volume-init", self.lock["images"]["python"], user="0:0",
                           volumes=[f"type=volume,src={name},dst=/channels/akto"],
                           command=["python", "-c", "import os; os.chmod('/channels/akto',0o777)"])
        assert self.docker.text("wait", self.name("akto-volume-init")) == "0"
        work = f"ape105-{self.state['run_id']}-akto-work"
        self.docker.run("volume", "create", "--label", f"{LABEL}={self.state['run_id']}", work)
        self.state["volumes"]["akto-work"] = work
        self.remember()
        self.run_container("akto-work-init", self.lock["images"]["python"], user="0:0",
                           volumes=[f"type=volume,src={work},dst=/data"],
                           command=["python", "-c", "import os; os.chmod('/data',0o777)"])
        assert self.docker.text("wait", self.name("akto-work-init")) == "0"
        self.python_role("akto-link", channels=["akto", "adapter"])
        wait_for(lambda: self.docker.read(self.name("akto-link"), "/work/akto-link.json"), "Akto channels")
        network = "container:" + self.name("akto-link")
        self.run_container("mongo", AKTO_IMAGES["mongo"], network=network, user="999:999",
                           extra=["--tmpfs", "/data/db:rw,size=1g,uid=999,gid=999,mode=700",
                                  "--tmpfs", "/data/configdb:rw,size=32m,uid=999,gid=999,mode=700",
                                  "--tmpfs", "/tmp:rw,size=16m,mode=1777"],
                           command=["mongod", "--bind_ip", "127.0.0.1", "--wiredTigerCacheSizeGB", "0.25"])
        wait_for(lambda: self.docker.run("exec", self.name("mongo"), "mongosh", "--quiet", "--eval",
                                        "quit(db.adminCommand('ping').ok ? 0 : 1)", check=False).returncode == 0,
                 "Akto Mongo")
        env = ["-e", "AKTO_MONGO_CONN=mongodb://127.0.0.1:27017/admini", "-e", "AKTO_CONFIG_NAME=staging",
               "-e", "AKTO_ACCOUNT_NAME=AP-EYE-local-127", "-e", "DASHBOARD_MODE=local_deploy",
               "-e", "USE_HOSTNAME=true", "-e", "AKTO_TRAFFIC_BATCH_TIME_SECS=1",
               "-e", "AKTO_TRAFFIC_BATCH_SIZE=100", "-e", "SSRF_SERVICE_NAME=http://127.0.0.1:9/"]
        self.run_container("akto-dashboard", AKTO_IMAGES["akto-dashboard"], network=network,
                           volumes=[f"type=volume,src={work},dst=/var/lib/jetty/work"],
                           extra=env + ["--memory", "2g", "--pids-limit", "512",
                                        "--tmpfs", "/tmp:rw,size=512m,mode=1777",
                                        "--tmpfs", "/var/lib/jetty/logs:rw,size=32m,uid=10001,gid=10001",
                                        "--entrypoint", "java"],
                           command=["-Xmx1200m", "-Djava.io.tmpdir=/tmp", "-jar", "/usr/local/jetty/start.jar"])
        self.run_container("akto-testing", AKTO_IMAGES["akto-testing"], network=network,
                           extra=env + ["--memory", "2g", "--pids-limit", "512",
                                        "--tmpfs", "/tmp:rw,size=128m,mode=1777"])
        self.state["akto_images"] = {k: {"reference": v, "id": self.docker.inspect(self.name(k))["Image"]}
                                     for k, v in AKTO_IMAGES.items()}
        self.remember()

    def check_worker(self):
        original = self.state["volumes"]
        self.state["volumes"] = {k: original[k] for k in CHANNELS}
        try:
            return super().check_worker()
        finally:
            self.state["volumes"] = original

    def boundary_settings(self):
        return {"routes_experiment": True}

    def model_link_settings(self):
        return {"route_model_budget": True}

    def bootstrap_akto(self, templates_path, *, signup=True):
        if signup:
            code = """import secrets,urllib.parse
from scopeweaver_lab.service import request
body=urllib.parse.urlencode({'email':'routes127@example.invalid','password':'Ap127!'+secrets.token_hex(10),'invitationCode':''})
s,b,h=request(8080,'POST','/signup-email',body,{'Content-Type':'application/x-www-form-urlencoded'})
assert s==302, 'Fresh local Akto signup failed'
"""
            self.docker.execute(self.name("akto-link"), code)
        key = secrets.token_urlsafe(36)
        token = {"_id": 127, "accountId": 1000000, "name": "routes127-local-only", "key": key,
                 "timestamp": 1793862000, "username": "routes127@example.invalid", "utility": "EXTERNAL_API"}
        script = "db.getSiblingDB('common').api_tokens.insertOne(" + json.dumps(token) + ");"
        self.docker.run("exec", "-i", self.name("mongo"), "mongosh", "--quiet", data=script.encode())
        self.docker.write(self.name("boundary"), "/runtime/akto-key.json", json.dumps({"key": key}).encode())
        templates = json.loads(templates_path.read_text(encoding="utf-8-sig"))
        if set(templates) != {"ADD_USER_ID", "FUZZ_USER_ID", "REPLACE_AUTH_TOKEN"}:
            raise ValueError("Exactly the three frozen stock templates are required")
        code = """import json,sys,http.client
data=json.load(sys.stdin)
def api(path,body):
 c=http.client.HTTPConnection('127.0.0.1',8080,timeout=15)
 c.request('POST',path,json.dumps(body),{'Content-Type':'application/json','X-API-KEY':data['key']})
 r=c.getresponse();v=json.loads(r.read());c.close()
 assert r.status==200 and not v.get('actionErrors'), path
 return v
api('/api/addTestRoles',{'roleName':'ATTACKER_TOKEN_ALL','andConditions':None,'orConditions':None})
print('Native attacker role initialized')
"""
        result = self.docker.execute(self.name("boundary"), code, data=json.dumps({"key": key, "templates": templates}).encode())
        # The pinned image initializes native metadata. Freeze original stock
        # bytes; no filters, auth precheck, extractors or validation rules change.
        script = "var d=db.getSiblingDB('1000000');\n"
        for tid, content in templates.items():
            script += "if(!d.yaml_templates.findOne({_id:" + json.dumps(tid) + "}))throw Error('Missing native template');\n"
            script += "d.yaml_templates.updateOne({_id:" + json.dumps(tid) + "},{$set:" + json.dumps({"content": content, "source": "AKTO_TEMPLATES", "inactive": False}) + "});\n"
        self.docker.run("exec", "-i", self.name("mongo"), "mongosh", "--quiet", data=script.encode())
        self.state["templates"] = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in templates.items()}
        self.state["akto_bootstrap"] = "fresh disposable account; native API role; image template metadata; stock content frozen"
        self.remember()
        print(result.stdout.decode().strip(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "down"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker-wsl", action="store_true")
    args = parser.parse_args()
    getattr(RoutesLab(Docker(args.docker_wsl), args.output), args.action)()


if __name__ == "__main__":
    main()
