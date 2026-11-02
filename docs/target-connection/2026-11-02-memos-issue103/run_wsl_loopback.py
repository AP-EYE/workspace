"""One-run Windows/WSL transport workaround; the Memos scenario and scanner are unchanged."""

import argparse
import hashlib
import json
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root, output = args.repo_root.resolve(), args.output.resolve()
    if (output / "validation.json").exists():
        raise RuntimeError("Use a new output directory; existing evidence is not overwritten")
    sys.path.insert(0, str(root / "src"))
    from ap_eye.tests import run_memos_integration as scenario

    wsl = ["wsl.exe", "-d", "docker-desktop", "--exec"]
    engine_pid = subprocess.check_output([*wsl, "pidof", "dockerd"], text=True, timeout=10).strip()
    if not engine_pid.isdigit():
        raise RuntimeError("Expected one Docker daemon")
    docker_cli = [*wsl, "timeout", "40", "/mnt/host/wsl/docker-desktop/cli-tools/usr/bin/docker",
                  "-H", f"unix:///proc/{engine_pid}/root/run/docker.raw.sock"]

    def raw_docker(*arguments):
        return subprocess.check_output([*docker_cli, *arguments], text=True, encoding="utf-8", timeout=45).strip()

    class Relay(socketserver.BaseRequestHandler):
        def handle(self):
            process = subprocess.Popen(
                [*wsl, "timeout", "15", "nsenter", "-t", engine_pid, "-n", "--", "nc", "-w", "12",
                 "127.0.0.1", str(self.server.guest_port)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            self.request.settimeout(12)

            def reply():
                try:
                    while chunk := process.stdout.read(65536):
                        self.request.sendall(chunk)
                except OSError:
                    pass
                finally:
                    try:
                        self.request.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            reader = threading.Thread(target=reply, daemon=True)
            reader.start()
            try:
                while chunk := self.request.recv(65536):
                    process.stdin.write(chunk)
            except OSError:
                pass
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()  # The WSL-side timeout also bounds the guest nc process.
                    process.wait(timeout=2)
                reader.join(timeout=2)
                process.stdout.close()

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True

    created, relays = [], []

    def docker(*arguments):
        if arguments[0] == "run":
            created.append(arguments[arguments.index("--name") + 1])
            arguments = ("run", "--pull=never", *arguments[1:])
        value = raw_docker(*arguments)
        if arguments[0] == "port":
            if arguments[1] not in created or arguments[2] != "5230/tcp":
                raise RuntimeError("Only this run's Memos port may be relayed")
            server = Server(("127.0.0.1", 0), Relay)
            server.guest_port = int(value.rsplit(":", 1)[1])
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            relays.append((server, worker))
            value = f"127.0.0.1:{server.server_address[1]}"
        return value

    before = set(raw_docker("ps", "-q", "--no-trunc").splitlines())
    engine_version = raw_docker("version", "--format", "{{.Server.Version}}")
    print(f"WSL engine {engine_version}; {len(before)} existing containers; loopback relay only", flush=True)
    scenario.docker = docker
    sys.argv = ["run_memos_integration", "--output", str(output)]
    try:
        scenario.main()
    finally:
        for server, worker in relays:
            server.shutdown()
            server.server_close()
            worker.join(timeout=3)
        for name in created:
            if raw_docker("ps", "-aq", "--filter", f"name=^/{name}$"):
                raw_docker("rm", "-f", name)
        after = set(raw_docker("ps", "-q", "--no-trunc").splitlines())
        print("Existing container identities preserved:", before == after, flush=True)
    if before != after:
        raise RuntimeError("Existing container inventory changed; inspect before publishing")

    sources = ["src/ap_eye/evidence.py", "src/ap_eye/scan.py", "src/ap_eye/guard/boundary.py",
               "src/ap_eye/verdict/read_bola.py", "src/ap_eye/tests/run_memos_integration.py"]
    environment = {
        "tested_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        "docker_engine_version": engine_version,
        "transport": "WSL docker.raw.sock for fixture CLI; Windows loopback TCP relay to the same local container",
        "windows_docker_desktop_proxy_repaired": False,
        "image_pull": False,
        "existing_containers_preserved": len(before),
        "existing_container_ids_unchanged": before == after,
        "test_containers_removed": all(not raw_docker("ps", "-aq", "--filter", f"name=^/{name}$") for name in created),
        "relay_closed": True,
        "source_sha256": {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in sources},
    }
    (output / "environment.json").write_text(json.dumps(environment, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Transport and cleanup evidence written; no credentials or raw target bodies logged", flush=True)


if __name__ == "__main__":
    main()
