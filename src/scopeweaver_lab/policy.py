"""Fail-closed checks for the exact lab; no network/firewall mutation here."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import socket
import zipfile
from pathlib import Path


LABEL = "ap-eye.scopeweaver-lab"
UID = "10001:10001"
CHANNELS = {"adapter": 52175, "database": 5432, "model": 11434}


def load_lock() -> dict:
    value = json.loads(Path(__file__).with_name("versions.lock.json").read_text(encoding="utf-8"))
    if value["version"] != 1 or value["platform"] != "linux/amd64":
        raise ValueError("Unsupported lab lock")
    for image in value["images"].values():
        if not re.fullmatch(r"[a-z0-9/._-]+@sha256:[a-f0-9]{64}", image):
            raise ValueError("All runtime images require an immutable digest")
    for key in ("commit", "archive_sha256", "binary_sha256"):
        if not re.fullmatch(r"[a-f0-9]{40}" if key == "commit" else r"[a-f0-9]{64}", value["scopeweaver"][key]):
            raise ValueError("Missing immutable ScopeWeaver identity")
    return value


def verified_binary(archive: bytes, pin: dict) -> bytes:
    if len(archive) != pin["archive_bytes"] or hashlib.sha256(archive).hexdigest() != pin["archive_sha256"]:
        raise ValueError("ScopeWeaver archive digest mismatch")
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        item = package.getinfo(pin["binary_path"])
        if item.file_size != pin["binary_bytes"] or (item.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("Unexpected executable archive member")
        binary = package.read(item)
    if hashlib.sha256(binary).hexdigest() != pin["binary_sha256"]:
        raise ValueError("ScopeWeaver binary digest mismatch")
    revisions = set(re.findall(rb"vcs.revision=([a-f0-9]{40})", binary))
    modified = set(re.findall(rb"vcs.modified=(true|false)", binary))
    if revisions != {pin["commit"].encode()} or modified != {b"false"}:
        raise ValueError("ScopeWeaver embedded VCS identity mismatch")
    return binary


def local_namespace() -> dict:
    interfaces = sorted(name for _, name in socket.if_nameindex())
    if interfaces != ["lo"]:
        raise ValueError("Only a loopback interface is permitted")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    if os.getuid() == 0 or any(int(status[key].strip(), 16) != 0 for key in ("CapEff", "CapPrm", "CapBnd")):
        raise ValueError("Runtime must be non-root without capabilities")
    if status["NoNewPrivs"].strip() != "1":
        raise ValueError("no-new-privileges is required")
    routes = Path("/proc/net/route").read_text().splitlines()[1:]
    if any(line.split()[0] != "lo" for line in routes if line.strip()):
        raise ValueError("Unexpected IP route")
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        raise ValueError("Read-only root filesystem is required")
    for forbidden in ("/var/run/docker.sock", "/run/docker.sock", "/host", "/proc/1/root/host"):
        if Path(forbidden).exists():
            raise ValueError("Host access is forbidden")
    return {"interfaces": interfaces, "uid": os.getuid(), "capabilities": "0", "no_new_privileges": True,
            "root_read_only": True, "netns": os.readlink("/proc/self/ns/net")}


def inspect_worker(value: dict, *, run_id: str, image: str, volumes: dict) -> dict:
    config, host = value["Config"], value["HostConfig"]
    if config.get("Labels", {}).get(LABEL) != run_id or config.get("Image") != image:
        raise ValueError("Worker image/ownership mismatch")
    if host.get("NetworkMode") != "none" or host.get("Privileged") or not host.get("ReadonlyRootfs"):
        raise ValueError("Worker requires network none and a read-only root")
    if (config.get("User") != UID or host.get("CapAdd") or "ALL" not in host.get("CapDrop", [])
            or set(host.get("SecurityOpt") or []) != {"no-new-privileges"}
            or host.get("PidMode") or host.get("IpcMode") not in ("private", "")
            or host.get("Binds") or host.get("PortBindings") or host.get("ExtraHosts")
            or host.get("Devices") or host.get("DeviceRequests") or host.get("VolumesFrom")
            or host.get("Links") or host.get("UTSMode") or host.get("UsernsMode")):
        raise ValueError("Worker privileges, namespace or host access mismatch")
    if set(host.get("Tmpfs", {})) != {"/runtime", "/work", "/tmp"}:
        raise ValueError("Unexpected writable filesystem")
    expected = {f"/channels/{name}": volume for name, volume in volumes.items()}
    actual = {}
    for mount in value.get("Mounts", []):
        if mount["Type"] == "tmpfs":
            continue
        if mount["Type"] != "volume" or mount.get("RW"):
            raise ValueError("Worker may only read the dedicated channel volumes")
        if mount["Destination"] in actual:
            raise ValueError("Duplicate channel mount")
        actual[mount["Destination"]] = mount["Name"]
    if actual != expected:
        raise ValueError("Unexpected Worker channels")
    env_names = {item.split("=", 1)[0] for item in config.get("Env", [])}
    if any(name.startswith(("AP_EYE_TARGET_", "AP_EYE_MEMOS_")) for name in env_names):
        raise ValueError("Target credentials must not be given to the Worker")
    return {"network_mode": "none", "non_root": True, "capabilities_dropped": True,
            "host_mounts": False, "published_ports": False, "channel_volumes_read_only": sorted(expected),
            "target_credential_env_absent": True}
