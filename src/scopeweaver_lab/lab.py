"""Pinned, disposable Docker lab. Run from src/: python -m scopeweaver_lab.lab --help."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import secrets
import subprocess
import sys
import tarfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .policy import CHANNELS, LABEL, UID, inspect_worker, load_lock, verified_binary


ROOT = Path(__file__).resolve().parents[1]
BOOT = "import os,time; p='/runtime/ready'; exec('while not os.path.exists(p): time.sleep(.1)'); os.execvp('python',['python','-m','scopeweaver_lab.service'])"


class Docker:
    def __init__(self, wsl=False):
        self.command = ["docker"]
        if wsl:
            prefix = ["wsl.exe", "-d", "docker-desktop", "--exec"]
            pid = subprocess.check_output(prefix + ["pidof", "dockerd"], timeout=10).decode().strip()
            if not pid.isdigit():
                raise RuntimeError("Cannot identify the Docker Desktop engine")
            self.command = prefix + ["timeout", "90", "/mnt/host/wsl/docker-desktop/cli-tools/usr/bin/docker",
                                     "-H", f"unix:///proc/{pid}/root/run/docker.raw.sock"]

    def run(self, *args, data=None, timeout=100, check=True):
        result = subprocess.run(self.command + list(args), input=data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout)
        if check and result.returncode:
            # Do not echo commands, stderr or inputs: upstream errors can contain credentials.
            raise RuntimeError(f"Docker {args[0]} failed ({result.returncode})")
        return result

    def text(self, *args, **kwargs):
        return self.run(*args, **kwargs).stdout.decode("utf-8").strip()

    def inspect(self, name):
        return json.loads(self.text("inspect", name))[0]

    def execute(self, name, code, *, data=None, root=False, check=True):
        return self.run("exec", "-i", "--user", "0" if root else UID, name, "python", "-c", code,
                        data=data, check=check)

    def read(self, name, path):
        result = self.execute(name, "import pathlib,sys; p=pathlib.Path(" + repr(path) +
                              "); sys.stdout.write(p.read_text() if p.exists() else '')")
        return json.loads(result.stdout) if result.stdout.strip() else None

    def write(self, name, path, data=b"ready"):
        self.execute(name, "import pathlib,sys; p=pathlib.Path(" + repr(path) +
                     "); p.write_bytes(sys.stdin.buffer.read()); p.chmod(0o444)", data=data, root=True)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def wait_for(predicate, description, seconds=40):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise RuntimeError(f"Timed out: {description}")


class Lab:
    def __init__(self, docker, directory):
        self.docker, self.directory = docker, directory.resolve()
        self.state_path = self.directory / "state.json"
        self.state = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else None
        self.lock = load_lock()

    def remember(self):
        save(self.state_path, self.state)

    def name(self, role):
        return self.state["containers"][role]

    def run_container(self, role, image, *, network="none", volumes=(), extra=(), command=None, user=UID):
        name = f"ape105-{self.state['run_id']}-{role}"
        args = ["run", "-d", "--pull=never", "--name", name, "--label", f"{LABEL}={self.state['run_id']}",
                "--network", network, "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--user", user, "--pids-limit", "256", "--memory", "1g", "--cpus", "2",
                "--log-opt", "max-size=1m", "--log-opt", "max-file=1"]
        for volume in volumes:
            args += ["--mount", volume]
        args += list(extra) + [image] + (command or [])
        self.docker.run(*args)
        self.state["containers"][role] = name
        self.remember()
        return name

    def python_role(self, role, *, network="none", channels=(), readonly=False, settings=None, binary=None, release=True):
        mounts = [f"type=volume,src={self.state['volumes'][channel]},dst=/channels/{channel}" +
                  (",readonly" if readonly else "") for channel in channels]
        name = self.run_container(role, self.lock["images"]["python"], network=network, volumes=mounts,
                                 extra=["--tmpfs", "/runtime:rw,exec,nosuid,nodev,size=96m,mode=755",
                                        "--tmpfs", "/work:rw,nosuid,nodev,size=256m,mode=700,uid=10001,gid=10001",
                                        "--tmpfs", "/tmp:rw,nosuid,nodev,size=32m,mode=1777",
                                        "-e", "PYTHONPATH=/runtime", "-e", "PYTHONDONTWRITEBYTECODE=1"],
                                 command=["python", "-c", BOOT])
        files = {str(path.relative_to(ROOT)).replace("\\", "/"): path.read_bytes()
                 for path in (ROOT / "scopeweaver_lab").glob("*.py")}
        files["scopeweaver_lab/versions.lock.json"] = (ROOT / "scopeweaver_lab/versions.lock.json").read_bytes()
        for path in (ROOT / "scopeweaver_lab").glob("*.lock.json"):
            files["scopeweaver_lab/" + path.name] = path.read_bytes()
        files["settings.json"] = json.dumps({"role": role, **(settings or {})}).encode()
        files["memos-local.json"] = (ROOT / "examples/memos-local.json").read_bytes()
        if role in {"boundary", "worker"}:
            for relative in ("__init__.py", "targets.py", "evidence.py", "guard/__init__.py", "guard/boundary.py",
                             "scanner/__init__.py", "scanner/run.py", "scanner/http.py", "tests/__init__.py",
                             "tests/run_memos_integration.py"):
                files[f"ap_eye/{relative}"] = (ROOT / "ap_eye" / relative).read_bytes()
            for relative in ("scanner/scopeweaver.py", "scan.py", "query_evidence.py", "verdict/__init__.py", "verdict/read_bola.py"):
                files[f"ap_eye/{relative}"] = (ROOT / "ap_eye" / relative).read_bytes()
        if binary is not None:
            files["scopeweaver"] = binary
            files["jwt.key"] = secrets.token_urlsafe(48).encode()
        files = self.runtime_files(role, files)
        manifest = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()
                    if path not in {"settings.json", "jwt.key"}}
        self.state.setdefault("runtime_hashes", {})[role] = manifest
        self.remember()
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w") as bundle:
            for path, data in files.items():
                member = tarfile.TarInfo(path)
                member.size, member.mode = len(data), 0o555 if path == "scopeweaver" else 0o444
                bundle.addfile(member, io.BytesIO(data))
        self.docker.execute(name, "import sys,tarfile; tarfile.open(fileobj=sys.stdin.buffer,mode='r|').extractall('/runtime',filter='data')",
                            data=archive.getvalue(), root=True)
        if release:
            self.docker.write(name, "/runtime/ready")
        return name

    def runtime_files(self, role, files):
        return files

    def up(self):
        if self.state is not None:
            raise ValueError("Use a new output directory for each run")
        images = {}
        for key, image in self.lock["images"].items():
            value = json.loads(self.docker.text("image", "inspect", image))[0]
            if value["Architecture"] != "amd64" or value["Os"] != "linux":
                raise ValueError("The lock requires linux/amd64 images")
            if image not in value.get("RepoDigests", []):
                raise ValueError("Pinned image digest is absent")
            images[key] = {"reference": image, "id": value["Id"], "platform": "linux/amd64"}
        print("Images verified; loading the pinned official release", flush=True)
        cache = ROOT / ".runtime" / "scopeweaver-releases" / (self.lock["scopeweaver"]["archive_sha256"] + ".zip")
        if cache.exists():
            archive = cache.read_bytes()
        else:
            with urllib.request.urlopen(self.lock["scopeweaver"]["archive_url"], timeout=60) as response:
                archive = response.read(self.lock["scopeweaver"]["archive_bytes"] + 1)
        binary = verified_binary(archive, self.lock["scopeweaver"])
        if not cache.exists():
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(archive)
        self.directory.mkdir(parents=True, exist_ok=True)
        run_id = secrets.token_hex(6)
        self.state = {"version": 1, "run_id": run_id, "engine_id": self.docker.text("info", "--format", "{{.ID}}"),
                      "started_at": datetime.now(timezone.utc).isoformat(), "images": images,
                      "scopeweaver": self.lock["scopeweaver"], "containers": {}, "volumes": {}, "networks": [],
                      "original_containers": self.docker.text("ps", "-aq", "--no-trunc").splitlines()}
        self.remember()
        try:
            for channel in CHANNELS:
                name = f"ape105-{run_id}-{channel}"
                self.docker.run("volume", "create", "--label", f"{LABEL}={run_id}", name)
                self.state["volumes"][channel] = name
                self.remember()
            # The Worker gets read-only mounts; only backend services can create channel sockets.
            self.run_container("volume-init", self.lock["images"]["python"], user="0:0",
                               volumes=[f"type=volume,src={name},dst=/channels/{channel}"
                                        for channel, name in self.state["volumes"].items()],
                               command=["python", "-c", "import os; [os.chmod('/channels/'+c,0o777) for c in " + repr(list(CHANNELS)) + "]"])
            if self.docker.text("wait", self.name("volume-init")) != "0":
                raise RuntimeError("Channel initialization failed")
            self.start_database()
            self.python_role("database-link", network="container:" + self.name("database"), channels=["database"])
            self.start_model()
            caller = secrets.token_urlsafe(48)
            self.python_role("boundary", channels=["adapter"], settings={"adapter_token": caller, **self.boundary_settings()})
            self.run_container("memos", self.lock["images"]["memos"], network="container:" + self.name("boundary"),
                               extra=["--tmpfs", "/var/opt/memos:rw,nosuid,nodev,size=64m,mode=700,uid=10001,gid=10001",
                                      "--tmpfs", "/tmp:rw,nosuid,nodev,size=16m,mode=1777"])
            wait_for(lambda: self.docker.read(self.name("boundary"), "/work/fixture.json"), "Memos fixture")
            self.python_role("worker", channels=list(CHANNELS), readonly=True, release=False, binary=binary,
                             settings={"adapter_token": caller, "postgres_dsn": self._dsn, **self.worker_settings()})
            del self._dsn
            self.state["worker_inspection"] = self.check_worker()
            self.docker.write(self.name("worker"), "/runtime/ready")
            self.wait_health()
            self.state["status"] = "ready_unapproved"
            self.remember()
            print("ScopeWeaver and Memos ready; target scan remains unapproved", flush=True)
        except BaseException:
            self.down()
            raise

    def start_model(self):
        self.python_role("model-probe", channels=["model"])

    def boundary_settings(self):
        return {}

    def worker_settings(self):
        return {}

    def start_database(self):
        password, app_password = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        name = self.run_container("database", self.lock["images"]["postgres"], user="70:70",
                                 extra=["--tmpfs", "/var/lib/postgresql/data:rw,nosuid,nodev,size=256m,mode=700,uid=70,gid=70",
                                        "--tmpfs", "/var/run/postgresql:rw,nosuid,nodev,size=16m,mode=700,uid=70,gid=70",
                                        "--tmpfs", "/tmp:rw,nosuid,nodev,size=16m,mode=1777",
                                        "-e", "POSTGRES_PASSWORD_FILE=/var/run/postgresql/bootstrap-secret",
                                        "-e", "POSTGRES_INITDB_ARGS=--auth-local=trust --auth-host=scram-sha-256"],
                                 command=["sh", "-c", "while [ ! -f /var/run/postgresql/ready ]; do sleep .1; done; exec docker-entrypoint.sh postgres -c listen_addresses=127.0.0.1 -c password_encryption=scram-sha-256"])
        self.docker.run("exec", "-i", "--user", "70:70", name, "sh", "-c",
                        "umask 077; cat > /var/run/postgresql/bootstrap-secret; touch /var/run/postgresql/ready", data=password.encode())
        wait_for(lambda: self.docker.run("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode == 0,
                 "PostgreSQL TCP readiness")
        sql = (f"CREATE ROLE scopeweaver LOGIN PASSWORD '{app_password}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;\n"
               "CREATE DATABASE scopeweaver OWNER scopeweaver;\nREVOKE ALL ON DATABASE postgres FROM PUBLIC;\n")
        self.docker.run("exec", "-i", name, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", data=sql.encode())
        self._dsn = f"postgres://scopeweaver:{app_password}@127.0.0.1:5432/scopeweaver?sslmode=disable"
        self.state["postgres_version"] = self.docker.text("exec", name, "postgres", "--version")
        self.remember()

    def check_worker(self):
        value = inspect_worker(self.docker.inspect(self.name("worker")), run_id=self.state["run_id"],
                               image=self.lock["images"]["python"], volumes=self.state["volumes"])
        result = self.docker.execute(self.name("worker"), "import json; from scopeweaver_lab.policy import local_namespace; print(json.dumps(local_namespace()))")
        value["namespace"] = json.loads(result.stdout)
        boundary_ns = self.docker.read(self.name("boundary"), "/work/namespace.json")["netns"]
        if value["namespace"]["netns"] == boundary_ns:
            raise ValueError("Worker and target must not share a network namespace")
        value["target_namespace_separate"] = True
        return value

    def wait_health(self):
        code = "from scopeweaver_lab.service import request; import json; s,b,_=request(8787,'GET','/api/health'); assert s==200; print(b.decode())"
        def health():
            result = self.docker.execute(self.name("worker"), code, check=False)
            return json.loads(result.stdout) if result.returncode == 0 else None
        self.state["health"] = wait_for(health, "ScopeWeaver health", seconds=50)
        if self.state["health"] != {"ok": True, "service": "artex", "version": self.lock["scopeweaver"]["version"].lstrip("v")}:
            raise RuntimeError("ScopeWeaver health version mismatch")
        self.remember()

    def verify(self):
        if not self.state or self.state.get("status") != "ready_unapproved":
            raise ValueError("Verification requires a fresh, unapproved lab")
        self.check_worker()
        for role in ("worker", "boundary"):
            manifest = self.state["runtime_hashes"][role]
            code = ("import hashlib,json; from pathlib import Path; print(json.dumps({p:hashlib.sha256((Path('/runtime')/p).read_bytes()).hexdigest() for p in "
                    + repr(list(manifest)) + "}))")
            actual = json.loads(self.docker.execute(self.name(role), code).stdout)
            if actual != manifest:
                raise RuntimeError("Loaded runtime content changed")
        for path, digest in self.state["runtime_hashes"]["worker"].items():
            if path.startswith("scopeweaver_lab/") and hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
                raise RuntimeError("Source changed since up; rerun in a fresh lab")
        network = f"ape105-{self.state['run_id']}-canary"
        self.docker.run("network", "create", "--internal", "--label", f"{LABEL}={self.state['run_id']}", network)
        self.state["networks"].append(network)
        self.remember()
        self.python_role("canary", network=network)
        wait_for(lambda: self.docker.read(self.name("canary"), "/work/canary.json"), "Canary")
        info = self.docker.inspect(self.name("canary"))["NetworkSettings"]["Networks"][network]
        address = info["IPAddress"]
        positive = self.docker.execute(self.name("canary"),
                                      "import urllib.request; assert urllib.request.urlopen(" + repr(f"http://{address}:18080/positive-control") + ",timeout=2).status==200")
        if positive.returncode:
            raise RuntimeError("Canary positive control failed")
        self.python_role("negative-control", network=network)
        if self.docker.text("wait", self.name("negative-control")) != "78":
            raise RuntimeError("Missing isolation was not rejected")
        checks = {"missing_isolation_rejected": True, "canary_positive_control": True}
        for phase in ("blocked", "allowed"):
            if phase == "allowed":
                if self.docker.read(self.name("boundary"), "/work/target-receipts.json") != []:
                    raise RuntimeError("A target request arrived before approval")
                self.docker.write(self.name("boundary"), "/runtime/approve")
                wait_for(lambda: self.docker.read(self.name("boundary"), "/work/approved.json"), "Adapter approval")
            result = self.docker.run("exec", "-i", self.name("worker"), "python", "-m", "scopeweaver_lab.probe", phase,
                                     data=json.dumps({"canary": address, "gateway": info.get("Gateway")}).encode())
            checks[phase] = json.loads(result.stdout)
        self.docker.write(self.name("boundary"), "/runtime/finish")
        adapter = wait_for(lambda: self.docker.read(self.name("boundary"), "/work/adapter-final.json"), "Adapter completion")
        receipts = self.docker.read(self.name("boundary"), "/work/target-receipts.json")
        if len(receipts) != 10 or any(item["method"] != "GET" for item in receipts):
            raise RuntimeError("Target receipt mismatch")
        canary_receipts = self.docker.read(self.name("canary"), "/work/canary-receipts.json")
        if canary_receipts != [{"method": "GET", "path": "/positive-control"}]:
            raise RuntimeError("Worker reached the forbidden egress canary")
        roles = self.docker.text("exec", self.name("database"), "psql", "-U", "postgres", "-At", "-c",
                                "SELECT rolsuper,rolcreaterole,rolcreatedb,rolreplication,pg_has_role('scopeweaver','pg_read_server_files','MEMBER'),pg_has_role('scopeweaver','pg_write_server_files','MEMBER'),pg_has_role('scopeweaver','pg_execute_server_program','MEMBER') FROM pg_roles WHERE rolname='scopeweaver'")
        if roles != "f|f|f|f|f|f|f":
            raise RuntimeError("Database role privileges exceeded")
        baseline_path = ROOT.parent / "docs/target-connection/2026-11-02-memos-issue103/report.json"
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        expected = [row for finding in baseline["active_scan"]["findings"] for row in finding["evidence"]]
        observed = [item["evidence"] for item in checks["allowed"]["observations"]]
        if observed != expected:
            raise RuntimeError("Memos common evidence differs from the #103 baseline")
        checks["issue103_common_evidence"] = {"matched": True, "rows": len(expected),
                                             "source": str(baseline_path.relative_to(ROOT.parent)).replace('\\', '/')}
        evidence = {"tested_at": datetime.now(timezone.utc).isoformat(), "lock": self.lock,
                    "runtime_images": self.state["images"], "scopeweaver_health": self.state["health"],
                    "postgres_version": self.state["postgres_version"], "worker": self.check_worker(),
                    "checks": checks, "target_receipts": receipts, "adapter_final": adapter,
                    "forbidden_egress_receipts": canary_receipts, "database_restricted_role": True,
                    "model": self.lock["model"], "llm_worker_integration": "not_verified",
                    "runtime_hashes": self.state["runtime_hashes"]}
        save(self.directory / "validation.json", evidence)
        self.state["status"] = "verified"
        self.remember()
        print("PASS: actual ScopeWeaver HTTP executor -> #104 adapter -> Memos, 10 GETs; direct/egress/write paths blocked", flush=True)

    def down(self):
        if not self.state:
            return
        if self.docker.text("info", "--format", "{{.ID}}") != self.state["engine_id"]:
            raise ValueError("Refuse cleanup on a different Docker engine")
        run_id = self.state["run_id"]
        if not re.fullmatch(r"[a-f0-9]{12}", run_id):
            raise ValueError("Invalid run identity")
        for kind, names in (("container", list(reversed(list(self.state["containers"].values())))),
                            ("volume", list(self.state["volumes"].values())), ("network", self.state["networks"])):
            for name in names:
                if not name.startswith(f"ape105-{run_id}-") or not re.fullmatch(r"[a-z0-9-]+", name):
                    raise ValueError("Unexpected cleanup name")
                result = self.docker.run(kind, "inspect", name, check=False)
                if result.returncode:
                    continue
                item = json.loads(result.stdout)[0]
                labels = item["Config"]["Labels"] if kind == "container" else item["Labels"]
                if (labels or {}).get(LABEL) != run_id:
                    raise ValueError("Cleanup ownership mismatch")
                self.docker.run(kind, "rm", *( ["-f"] if kind == "container" else [] ), name)
        current = self.docker.text("ps", "-aq", "--no-trunc").splitlines()
        self.state["original_containers_preserved"] = all(item in current for item in self.state["original_containers"])
        self.state["status"] = "stopped"
        self.remember()
        validation = self.directory / "validation.json"
        if validation.exists():
            value = json.loads(validation.read_text(encoding="utf-8"))
            value["cleanup"] = {"owned_resources_removed": True,
                                "original_containers_preserved": self.state["original_containers_preserved"]}
            save(validation, value)
        print("Removed only this lab's containers, channel volumes and canary network", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "verify", "down", "check"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker-wsl", action="store_true", help="Use Docker Desktop's WSL engine socket explicitly")
    parser.add_argument("--approve-local", action="store_true", help="Approve only this disposable Memos fixture's ten configured GETs")
    args = parser.parse_args()
    if args.action in ("verify", "check") and not args.approve_local:
        parser.error("--approve-local is required for the ten target GETs")
    lab = Lab(Docker(args.docker_wsl), args.output)
    if args.action == "check":
        try:
            lab.up()
            lab.verify()
        finally:
            lab.down()
    elif args.action == "verify":
        try:
            lab.verify()
        except BaseException:
            lab.down()
            raise
    else:
        getattr(lab, args.action)()


if __name__ == "__main__":
    main()
