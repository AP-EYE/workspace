"""Exercise current configured output and real route archives after merging #155."""

import copy
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from ap_eye.evidence import EVIDENCE_VERSION
from ap_eye.scan import scan_target
from scopeweaver_lab.routes_cases import cases, configuration
from scopeweaver_lab.routes_config import experiment_config
from scopeweaver_lab.routes_lab import RoutesLab
from route_comparison import audit


@unittest.skipUnless(EVIDENCE_VERSION >= 3, "Current product v3 is checked in the isolated #155 merge tree")
class RouteProductCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.receipts = []
        receipts = self.receipts

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                receipts.append({"method": "GET", "path": self.path})
                raw = b'{"data":[{"id":6,"creatorId":2,"visibility":"PRIVATE"}]}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def measure(self, *, explicitly_public=False):
        from ap_eye.query_evidence import QueryKeys
        value = configuration(cases()[4], requests=2, seconds=30)
        value["base_url"] = f"http://127.0.0.1:{self.server.server_port}"
        if explicitly_public:
            value["apis"][0]["public_query_keys"] = ["creatorId", "visibility"]
        config = experiment_config(value)
        result = scan_target(config, approved=True, query_keys=QueryKeys(),
                             environ={a.auth_env: "session=" + a.name + "-synthetic" for a in config.accounts})
        row = {"run_id": "compat", "case_id": "C05", "route": "D", "mode": "executor", "requests": 2,
               "verdict": result["findings"][0]["verdict"], "configured": result,
               "target_receipts": copy.deepcopy(self.receipts),
               "final": {"run_id": "compat", "case_id": "C05", "route": "D", "target_indexes": [1, 2]}}
        return row

    def test_fixture_query_is_explicitly_public_without_masking_owner(self):
        row = self.measure()
        result = row["configured"]
        self.assertEqual(result["context"]["apis"][0]["query"],
                         [["creatorId", "2"], ["visibility", "PRIVATE"]])
        self.assertEqual([r["owner"] for r in result["findings"][0]["evidence"]], [2, 2])
        self.assertEqual(row["verdict"], "BOLA")

    def test_unknown_queries_are_not_declared_public(self):
        for path in ("/api/memo?creatorId=secret&token=secret", "/unrelated?creatorId=2"):
            with self.subTest(path=path):
                case = {**cases()[4], "path": path}
                self.assertFalse(configuration(case)["apis"][0].get("public_query_keys"))

    def test_v3_trace_join_preserves_query_conditions(self):
        row = self.measure(explicitly_public=True)
        self.assertTrue(audit(row)[0], audit(row))
        changed = copy.deepcopy(row)
        changed["target_receipts"][1]["path"] = "/api/memo?creatorId=1&visibility=PRIVATE"
        self.assertFalse(audit(changed)[0], "A changed creator filter must not pass by comparing only the path")
        protected = copy.deepcopy(row)
        protected["configured"]["context"]["apis"][0]["query"][0][1] = None
        from ap_eye.evidence import evidence_digest
        protected["configured"]["evidence_digest"] = evidence_digest(protected["configured"])
        self.assertFalse(audit(protected)[0], "A hidden query is not an exact public request proof")

    def test_route_runtime_archives_include_product_dependency_and_exclude_gold(self):
        for role in ("boundary", "worker"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as folder:
                directory = Path(folder)
                docker = Mock()
                lab = RoutesLab(docker, directory)
                lab.state = {"volumes": {"akto": "offline-channel"}}
                with patch.object(lab, "run_container", return_value="offline-route-bundle"):
                    lab.python_role(role, channels=[], release=False)
                raw = docker.execute.call_args.kwargs["data"]
                target = directory / "bundle"
                target.mkdir()
                with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                    archive.extractall(target, filter="data")
                self.assertTrue((target / "ap_eye/query_evidence.py").is_file())
                for name in ("routes_catalog.py", "routes_experiment.py", "routes_accounting.py"):
                    self.assertFalse((target / "scopeweaver_lab" / name).exists())
                code = "import sys;sys.path.insert(0,sys.argv[1]);import ap_eye.scan;from ap_eye.scanner.run import ApprovedReadRun"
                code += ";import scopeweaver_lab." + ("routes_worker" if role == "worker" else "routes_run")
                checked = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(target)],
                                         cwd=target, capture_output=True, text=True)
                self.assertEqual(checked.returncode, 0, checked.stderr)


if __name__ == "__main__":
    unittest.main()
