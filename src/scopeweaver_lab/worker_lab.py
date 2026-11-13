"""Actual local-model Worker integration in the #105 isolation topology."""

import argparse
import json
import secrets
from pathlib import Path

from .lab import Docker, Lab, wait_for, save
from .model import model_lock, MODEL_LABEL


class WorkerLab(Lab):
    def start_model(self):
        pin = model_lock()
        server = pin["server"]
        volume = "ape106-model-" + pin["weights"]["sha256"][:16]
        info = json.loads(self.docker.text("volume", "inspect", volume))[0]
        if info.get("Labels", {}).get(MODEL_LABEL) != pin["weights"]["sha256"]:
            raise ValueError("Prepare the pinned model cache first")
        self.python_role("model-link", channels=["model"], settings=self.model_link_settings())
        self.start_model_process(pin, volume)
        self.wait_model()
        actual = self.docker.text("exec", self.name("model"), "sha256sum", "/models/model.gguf").split()[0]
        if actual != pin["weights"]["sha256"]:
            raise ValueError("Runtime model weights changed")
        metadata = self.docker.inspect(self.name("model"))
        self.state["model_runtime"] = {"image": metadata["Config"]["Image"], "image_id": metadata["Image"],
                                       "weights_sha256": actual, "network": "separate loopback-only model namespace"}
        self.state["model_pin"] = pin
        self.remember()

    def start_model_process(self, pin, volume):
        server = pin["server"]
        self.run_container("model", pin["server"]["image"], network="container:" + self.name("model-link"),
                           volumes=[f"type=volume,src={volume},dst=/models,readonly"],
                           extra=["--memory", "8g", "--cpus", "6", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m,mode=1777"],
                           command=["--model", "/models/model.gguf", "--alias", server["alias"],
                                    "--host", "127.0.0.1", "--port", "11434", "--ctx-size", str(server["context_tokens"]),
                                    "--parallel", str(server["parallel"]), "--threads", str(server["threads"]),
                                    "--threads-batch", str(server["threads"]), "--n-predict", str(server["max_output_tokens"]),
                                    "--jinja", "--temp", str(server["temperature"]), "--seed", str(server["seed"]), "--no-webui"])

    def wait_model(self):
        code = "from scopeweaver_lab.service import request; s,b,_=request(11434,'GET','/health'); assert s==200; print(b.decode())"
        def healthy():
            result = self.docker.execute(self.name("model-link"), code, check=False)
            return json.loads(result.stdout) if result.returncode == 0 else None
        self.state["model_health"] = wait_for(healthy, "Local model health", seconds=60)

    def boundary_settings(self):
        return {"worker_integration": True}

    def model_link_settings(self):
        return {}

    def worker_settings(self):
        return {"model_config": model_lock()["server"]}

    def scenario(self, case):
        if case != "fallback":
            self.check_worker()
        elif any(self.docker.inspect(self.name(role))["State"]["Running"] for role in ("worker", "model")):
            raise ValueError("Fallback proof requires stopped Worker and model")
        command = {"case": case, "run_id": secrets.token_hex(12), "approved": case != "unapproved",
                   "caller_token": secrets.token_urlsafe(48)}
        self.docker.write(self.name("boundary"), f"/runtime/scenario-{case}.json", json.dumps(command).encode())
        if case == "fallback":
            return wait_for(lambda: self.docker.read(self.name("boundary"), "/work/fallback-final.json"), "Fallback")
        ready = wait_for(lambda: self.docker.read(self.name("boundary"), f"/work/{case}-ready.json"), "Scenario readiness", seconds=95)
        data = {**command, "config": ready["config"]}
        # Root-owned controller input, never a prompt or public artifact. It is
        # readable by Worker process code; this token only grants the bounded run.
        self.docker.write(self.name("worker"), f"/runtime/control-{case}.json", json.dumps(data).encode())
        return ready

    def stop_scenario(self, case):
        self.docker.write(self.name("boundary"), f"/runtime/stop-{case}")
        return wait_for(lambda: self.docker.read(self.name("boundary"), f"/work/{case}-final.json"), "Scenario stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "verify", "check", "down"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker-wsl", action="store_true")
    parser.add_argument("--approve-local", action="store_true", help="Approve only the 14 bounded local Memos GETs")
    args = parser.parse_args()
    if args.action in {"verify", "check"} and not args.approve_local:
        parser.error("--approve-local is required for target requests")
    lab = WorkerLab(Docker(args.docker_wsl), args.output)
    if args.action in {"verify", "check"}:
        from .worker_verify import verify
        try:
            if args.action == "check":
                lab.up()
            verify(lab)
        finally:
            lab.down()
    else:
        getattr(lab, args.action)()


if __name__ == "__main__":
    main()
