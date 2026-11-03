"""Security regressions for the host gate and immutable executable identity.

The real network tests live in scopeweaver_lab.lab check (Docker required).
"""

import copy
import hashlib
import io
import unittest
import zipfile

from scopeweaver_lab.policy import LABEL, inspect_worker, load_lock, verified_binary


class WorkerGateTests(unittest.TestCase):
    def setUp(self):
        self.image = load_lock()["images"]["python"]
        self.volumes = {key: "owned-" + key for key in ("adapter", "database", "model")}
        self.value = {
            "Config": {"Image": self.image, "User": "10001:10001", "Labels": {LABEL: "test-run"}, "Env": []},
            "HostConfig": {"NetworkMode": "none", "Privileged": False, "ReadonlyRootfs": True,
                           "CapAdd": None, "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"],
                           "IpcMode": "private", "PidMode": "", "Binds": None, "PortBindings": {}, "ExtraHosts": None,
                           "Tmpfs": {"/runtime": "rw,exec", "/work": "rw", "/tmp": "rw"}},
            "Mounts": [{"Type": "volume", "Name": value, "Destination": "/channels/" + key, "RW": False}
                       for key, value in self.volumes.items()],
        }

    def gate(self, value):
        return inspect_worker(value, run_id="test-run", image=self.image, volumes=self.volumes)

    def test_exact_channels_pass(self):
        self.assertTrue(self.gate(self.value)["target_credential_env_absent"])

    def test_unsafe_namespace_and_privilege_changes_fail_closed(self):
        for key, bad in (("NetworkMode", "bridge"), ("NetworkMode", "host"), ("NetworkMode", "container:target"),
                         ("Privileged", True), ("ReadonlyRootfs", False), ("CapAdd", ["NET_ADMIN"]),
                         ("CapDrop", []), ("SecurityOpt", []), ("PidMode", "host"), ("IpcMode", "host"),
                         ("Binds", ["/:/host"]), ("PortBindings", {"8787/tcp": [{"HostPort": "8787"}]}),
                         ("ExtraHosts", ["host.docker.internal:host-gateway"])):
            with self.subTest(key=key, bad=bad):
                value = copy.deepcopy(self.value)
                value["HostConfig"][key] = bad
                with self.assertRaises(ValueError):
                    self.gate(value)

    def test_device_or_extra_writable_surfaces_fail(self):
        for key, bad in (("Devices", [{"PathOnHost": "/dev/sda"}]), ("VolumesFrom", ["target"]),
                         ("SecurityOpt", ["no-new-privileges", "seccomp=unconfined"]),
                         ("UsernsMode", "host"), ("UTSMode", "host"), ("Tmpfs", {"/": "rw"})):
            with self.subTest(key=key):
                value = copy.deepcopy(self.value)
                value["HostConfig"][key] = bad
                with self.assertRaises(ValueError):
                    self.gate(value)

    def test_untrusted_identity_or_target_credentials_fail(self):
        for key, bad in (("User", "0"), ("Image", "python:latest"), ("Labels", {LABEL: "someone-else"}),
                         ("Env", ["AP_EYE_MEMOS_ALICE_COOKIE=secret"]), ("Env", ["AP_EYE_TARGET_TOKEN=secret"])):
            with self.subTest(key=key):
                value = copy.deepcopy(self.value)
                value["Config"][key] = bad
                with self.assertRaises(ValueError):
                    self.gate(value)

    def test_channel_mount_remapping_or_extra_mounts_fail(self):
        for field, bad in (("Type", "bind"), ("Name", "target-data"), ("RW", True), ("Destination", "/target")):
            with self.subTest(field=field):
                value = copy.deepcopy(self.value)
                value["Mounts"][0][field] = bad
                with self.assertRaises(ValueError):
                    self.gate(value)
        for mounts in (self.value["Mounts"][:-1], self.value["Mounts"] + [
            {"Type": "bind", "Destination": "/var/run/docker.sock", "RW": False, "Name": "socket"}]):
            with self.assertRaises(ValueError):
                self.gate({**self.value, "Mounts": mounts})


class ExecutableIdentityTests(unittest.TestCase):
    def package(self, *, modified=b"false", revision=None):
        commit = "a" * 40
        binary = b"executable\nvcs.revision=" + (revision or commit).encode() + b"\nvcs.modified=" + modified + b"\n"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("release/scopeweaver", binary)
        raw = buffer.getvalue()
        pin = {"commit": commit, "archive_bytes": len(raw), "archive_sha256": hashlib.sha256(raw).hexdigest(),
               "binary_path": "release/scopeweaver", "binary_bytes": len(binary), "binary_sha256": hashlib.sha256(binary).hexdigest()}
        return raw, pin, binary

    def test_archive_binary_and_embedded_revision_must_agree(self):
        raw, pin, binary = self.package()
        self.assertEqual(verified_binary(raw, pin), binary)
        for key, bad in (("archive_sha256", "0" * 64), ("binary_sha256", "0" * 64), ("commit", "b" * 40),
                         ("binary_bytes", 1), ("archive_bytes", 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verified_binary(raw, {**pin, key: bad})
        with self.assertRaises(ValueError):
            verified_binary(raw + b"injected", pin)

    def test_modified_or_other_revision_is_rejected_even_if_hashes_match(self):
        for args in ({"modified": b"true"}, {"revision": "b" * 40}):
            raw, pin, _ = self.package(**args)
            with self.assertRaises(ValueError):
                verified_binary(raw, pin)


if __name__ == "__main__":
    unittest.main()
