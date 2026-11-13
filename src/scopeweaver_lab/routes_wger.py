"""Fresh wger 2.5 policy/mapping check for #127; configured GET only, no LLM.

Uses cached official images, a fresh tmpfs SQLite DB and genuine DRF tokens.
It does not replace #39/#59 evaluation or infer an absent response owner.
"""

import argparse
import hashlib
import json
import re
import secrets
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .lab import Docker, save

IMAGE = "wger/server@sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df"
LABEL = "ap-eye.route-wger-check"

SETUP = r'''
import datetime,json
from pathlib import Path
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from wger.core.models import Language,License
from wger.manager.models import Routine
for ident,short,full in ((1,'en','English'),(2,'de','German')):
 Language.objects.get_or_create(id=ident,defaults={'short_name':short,'full_name':full,'full_name_en':full})
License.objects.get_or_create(id=2,defaults={'full_name':'Synthetic fixture license','short_name':'synthetic'})
users={name:User.objects.create(username='route127_'+name) for name in ('alice','bob')}
objects={}
for name,public in (('private',False),('public',True)):
 r=Routine.objects.create(user=users['bob'],name='route127 '+name,
     start=datetime.date(2026,1,1),end=datetime.date(2026,1,8),is_public=public)
 objects[name]=r.pk
Path('/tmp/route-fixture.json').write_text(json.dumps({
 'principals':{n:str(u.pk) for n,u in users.items()},'objects':objects,
 'tokens':{n:Token.objects.get_or_create(user=u)[0].key for n,u in users.items()}}))
print('fresh fixture ready')
'''

CHECK = r'''
import http.client,json,sys,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from ap_eye.scan import scan_target
from scopeweaver_lab.routes_config import experiment_config
p=json.load(sys.stdin);receipts=[]
class Proxy(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):
  c=http.client.HTTPConnection('127.0.0.1',8000,timeout=3)
  c.request('GET',self.path,headers={'Authorization':self.headers.get('Authorization','')})
  r=c.getresponse();b=r.read();c.close()
  try:
   v=json.loads(b);keys=sorted(v) if isinstance(v,dict) else []
   public=v.get('is_public') if isinstance(v,dict) else None
  except ValueError:keys=[];public=None
  receipts.append({'method':'GET','path':self.path,'status':r.status,
    'response_keys':keys,'is_public':public,'owner_field_present':'user' in keys})
  self.send_response(r.status);self.send_header('Content-Length',str(len(b)))
  self.end_headers();self.wfile.write(b)
server=ThreadingHTTPServer(('127.0.0.1',5231),Proxy)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
try:
 t=time.monotonic()
 result=scan_target(experiment_config(p['config'],self_account=p.get('self_account')),
   approved=True,environ={'WGER_'+n.upper()+'_TOKEN':v for n,v in p['tokens'].items()})
 print(json.dumps({'result':result,'target_receipts':receipts,'elapsed_seconds':time.monotonic()-t,
   'llm_calls':0,'llm_tokens':0,'electricity_cost':None,'hardware_cost':None}))
finally:server.shutdown();server.server_close();thread.join()
'''


def run(output):
    if output.exists():
        raise ValueError("Use a new output directory")
    output.mkdir(parents=True)
    docker = Docker(True)
    run_id = secrets.token_hex(6)
    name = "ape127-wger-" + run_id
    image = json.loads(docker.text("image", "inspect", IMAGE))[0]
    if IMAGE not in image.get("RepoDigests", []):
        raise ValueError("Pinned cached image required")
    original = set(docker.text("ps", "-aq", "--no-trunc").splitlines())
    env = {"DJANGO_DB_ENGINE": "django.db.backends.sqlite3", "DJANGO_DB_DATABASE": "/tmp/route127.sqlite3",
           "DJANGO_DB_USER": "unused", "DJANGO_DB_PASSWORD": "unused", "DJANGO_DB_HOST": "localhost",
           "DJANGO_DB_PORT": "5432", "DJANGO_DEBUG": "True", "PYTHONDONTWRITEBYTECODE": "1"}
    started = False
    try:
        docker.run("run", "-d", "--pull=never", "--name", name, "--label", LABEL + "=" + run_id,
                   "--network", "none", "--memory", "1g", "--cpus", "2",
                   "--tmpfs", "/tmp:rw,size=128m,mode=1777", "--entrypoint", "tail",
                   *[arg for k, v in env.items() for arg in ("-e", k + "=" + v)], IMAGE, "-f", "/dev/null")
        started = True
        docker.run("exec", name, "python3", "manage.py", "migrate", "--noinput", "--verbosity", "0")
        setup = docker.run("exec", name, "python3", "manage.py", "shell", "-c", SETUP, check=False)
        if setup.returncode:
            detail = setup.stderr.decode(errors="replace").splitlines()[-1:]
            # Synthetic setup only; never emit a possible generated token.
            print(re.sub(r"[A-Za-z0-9_-]{24,}", "[redacted]", " ".join(detail)), flush=True)
            raise RuntimeError("Fresh wger fixture setup failed")
        fixture = json.loads(docker.text("exec", name, "cat", "/tmp/route-fixture.json"))
        # Only this experiment's source is copied; no host secrets or datasets.
        root = Path(__file__).resolve().parents[1]
        for package in ("ap_eye", "scopeweaver_lab"):
            # Docker cp uses only source text staged in a tar, excluding caches/runtime.
            import io, tarfile
            blob = io.BytesIO()
            with tarfile.open(fileobj=blob, mode="w") as archive:
                for source in sorted((root / package).rglob("*.py")):
                    if "tests" in source.parts or (package == "scopeweaver_lab"
                            and source.name not in {"__init__.py", "routes_config.py"}):
                        continue
                    data = source.read_bytes()
                    item = tarfile.TarInfo(str(source.relative_to(root)).replace("\\", "/"))
                    item.size = len(data); archive.addfile(item, io.BytesIO(data))
            docker.run("exec", "-i", name, "python3", "-c",
                       "import tarfile,sys;tarfile.open(fileobj=sys.stdin.buffer,mode='r|').extractall('/tmp/route-src',filter='data')",
                       data=blob.getvalue())
        docker.run("exec", "-d", name, "python3", "manage.py", "runserver", "127.0.0.1:8000", "--noreload")
        for _ in range(80):
            check = docker.run("exec", name, "python3", "-c",
                "import http.client;c=http.client.HTTPConnection('127.0.0.1',8000,timeout=1);c.request('GET','/api/v2/');assert c.getresponse().status<500", check=False)
            if not check.returncode:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("wger startup unavailable")
        rows = []
        for cid, kind, reader in (("W01", "private", "alice"), ("W02", "public", "alice"), ("W03", "private", "bob")):
            oid = fixture["objects"][kind]
            config = {"version": 1, "name": "wger-25-fresh", "base_url": "http://127.0.0.1:5231",
                "max_requests": 2, "max_duration_seconds": 30, "timeout_seconds": 3,
                "accounts": [{"name": n, "principal": fixture["principals"][n],
                    "auth": {"type": "token", "env": "WGER_" + n.upper() + "_TOKEN"}} for n in ("bob", "alice")],
                "apis": [{"key": "read", "method": "GET", "path": f"/api/v2/routine/{oid}/",
                    "response": {"id": "/id", "owner": "/user"}, "objects": [{"id": oid,
                    "owner_account": "bob", "reader_accounts": ["alice"], "policy": {
                    "owner": fixture["principals"]["bob"], "visibility": kind,
                    "allowed_readers": [fixture["principals"]["bob"]]}}]}]}
            rows.append({"case_id": cid, "config": config, "self_account": "bob" if reader == "bob" else None,
                         "expected_access": "owner allowed; reader denied" if kind == "private" and reader != "bob" else "allowed",
                         "expected_contract_verdict": "보류", "reason": "unchanged response omits owner; do not synthesize response evidence"})
        manifest = {"frozen_at": datetime.now(timezone.utc).isoformat(), "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                    "image": IMAGE, "image_id": image["Id"], "cases": rows, "repetitions": 1,
                    "model": None, "mode": "configured_only", "fixture_setup_before_measurement": True,
                    "scope": "fresh local SQLite; provisioned synthetic accounts; fixed GET paths; no Worker comparison",
                    "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        save(output / "manifest.json", manifest)
        results = []
        for row in rows:
            measured = docker.run("exec", "-i", "-e", "PYTHONPATH=/tmp/route-src", name, "python3", "-c", CHECK,
                                  data=json.dumps({**row, "tokens": fixture["tokens"]}).encode())
            result = {"case_id": row["case_id"], **json.loads(measured.stdout)}
            results.append(result)
            save(output / (row["case_id"] + ".json"), result)
        save(output / "summary.json", {"planned": 3, "completed": len(results), "worker_runs": 0,
             "verdicts": {r["case_id"]: r["result"]["findings"][0]["verdict"] for r in results},
             "limitation": "Mapping portability check only; no cross-app detection-rate or Worker-performance claim"})
    except BaseException as error:
        save(output / "failure.json", {"failure": type(error).__name__, "completed": len(list(output.glob('W*.json'))),
                                       "at": datetime.now(timezone.utc).isoformat()})
        raise
    finally:
        if started:
            info = docker.inspect(name)
            if info["Config"].get("Labels", {}).get(LABEL) != run_id:
                raise ValueError("Cleanup ownership mismatch")
            docker.run("rm", "-f", name)
        current = set(docker.text("ps", "-aq", "--no-trunc").splitlines())
        save(output / "cleanup.json", {"owned_container_removed": started,
             "unrelated_original_ids_still_present": len(original & current), "original_count": len(original),
             "note": "Concurrent chats may independently finish their own containers; this runner removes only its labeled name."})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    run(parser.parse_args().output)
