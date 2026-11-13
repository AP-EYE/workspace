"""Opt-in integration test against an unchanged, disposable Memos 0.9.0 container.

The POSTs below provision this test's own accounts/fixtures only. The production
scanner receives pre-issued cookies and can send only the ten configured GETs.
No existing container, database or volume is used or removed.
Run from src/: python -m ap_eye.tests.run_memos_integration --output .runtime/memos54
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit


ROOT = Path(__file__).resolve().parents[3]
IMAGE = "neosmemo/memos:0.9.0"


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True, timeout=120).strip()


class FixtureClient:
    def __init__(self, port: int):
        self.port = port
        self.cookies = {}

    @property
    def cookie(self) -> str:
        return "; ".join(f"{key}={value}" for key, value in self.cookies.items())

    def request(self, method: str, path: str, data: dict | None = None) -> dict:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=json.dumps(data) if data is not None else None,
                               headers={"Content-Type": "application/json", "Cookie": self.cookie})
            response = connection.getresponse()
            for name, value in response.getheaders():
                if name.lower() == "set-cookie":
                    cookie = SimpleCookie(value)
                    self.cookies.update({key: entry.value for key, entry in cookie.items()})
            body = json.load(response)
            if response.status != 200:
                raise RuntimeError(f"Fixture setup failed: {method} {path} HTTP {response.status}")
            return body
        finally:
            connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".runtime/memos54"))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    name = "apeye-issue54-memos-" + secrets.token_hex(4)
    started = False
    try:
        docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::5230", IMAGE)
        started = True
        port = int(docker("port", name, "5230/tcp").rsplit(":", 1)[1])
        alice, bob = FixtureClient(port), FixtureClient(port)
        for _ in range(100):
            try:
                alice.request("GET", "/api/status")
                break
            except (OSError, http.client.HTTPException, RuntimeError):
                time.sleep(0.2)
        else:
            raise RuntimeError("Memos startup timed out")
        password = secrets.token_urlsafe(24)
        alice.request("POST", "/api/auth/signup", {"username": "alice", "password": password, "role": "HOST"})
        alice_id = alice.request("POST", "/api/auth/signin", {"username": "alice", "password": password})["data"]["id"]
        alice.request("POST", "/api/user", {"username": "bobby", "password": password, "role": "USER"})
        bob_id = bob.request("POST", "/api/auth/signin", {"username": "bobby", "password": password})["data"]["id"]
        assert (alice_id, bob_id) == (1, 2), "Fixture identity does not match the example"
        fixture_ids = {}
        for owner, client in (("alice", alice), ("bob", bob)):
            for visibility in ("PUBLIC", "PROTECTED", "PRIVATE"):
                memo = client.request("POST", "/api/memo", {
                    "content": f"{owner}-{visibility}-synthetic", "visibility": visibility})["data"]
                fixture_ids[f"{owner}-{visibility}"] = memo["id"]
        assert [fixture_ids[f"bob-{v}"] for v in ("PUBLIC", "PROTECTED", "PRIVATE")] == [4, 5, 6]

        config = json.loads((ROOT / "src/examples/memos-local.json").read_text(encoding="utf-8"))
        config["base_url"] = f"http://127.0.0.1:{port}"
        config_path = output / "target.json"
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        environment = {**os.environ, "PYTHONUTF8": "1", "AP_EYE_MEMOS_ALICE_COOKIE": alice.cookie,
                       "AP_EYE_MEMOS_BOB_COOKIE": bob.cookie}
        subprocess.run([sys.executable, "-m", "ap_eye.scan", "--config", str(config_path),
                        "--output", str(output), "--approve"], cwd=ROOT / "src", env=environment,
                       check=True, timeout=80)
        report = json.loads((output / "report.json").read_text(encoding="utf-8"))
        findings = report["active_scan"]["findings"]
        # Read the independent repository gold only after the scanner has completed.
        gold_path = ROOT / "docs/dataset/validation-2026-10-06/cases.jsonl"
        gold = {row["case_id"]: row for row in map(json.loads, gold_path.read_text(encoding="utf-8").splitlines())}
        source_ids = ["Memos-011", "Memos-009", "Memos-007", "Memos-008"]
        comparisons = []
        for finding, case_id in zip(findings[:4], source_ids, strict=True):
            case = gold[case_id]
            expected = "정상" if case["gold_label"] == "NORMAL" else case["gold_label"]
            # The configured producer now stores path and public query scope
            # separately. Compare both so a different filter cannot pass.
            expected_url = urlsplit(case["path"])
            assert finding["path"] == expected_url.path
            api_context = next(api for api in report["active_scan"]["context"]["apis"]
                               if api["key"] == finding["api_key"])
            assert api_context["query"] == [list(pair) for pair in parse_qsl(expected_url.query, keep_blank_values=True)]
            assert finding["evidence"][1]["account"] == case["requester"] == "alice"
            assert finding["evidence"][0]["account"] == case["owner"] == "bob"
            assert finding["evidence"][1]["status"] == case["status"]
            assert finding["verdict"] == expected, (case_id, finding["verdict"], expected)
            comparisons.append({"case_id": case_id, "path": finding["path"], "query": api_context["query"], "expected": expected,
                                "actual": finding["verdict"], "matched": True})
        assert len(findings) == 5 and findings[4]["verdict"] == "보류"
        assert findings[4]["access_policy"] is None
        assert report["active_scan"]["requests_sent"] == 10
        public_text = (output / "report.json").read_text(encoding="utf-8") + (output / "report.md").read_text(encoding="utf-8")
        for secret in (password, *alice.cookies.values(), *bob.cookies.values()):
            assert secret not in public_text, "Credential leaked to report"
        validation = {
            "tested_at": datetime.now(timezone.utc).isoformat(), "image": IMAGE,
            "image_id": docker("image", "inspect", IMAGE, "--format", "{{.Id}}"),
            "image_digests": json.loads(docker("image", "inspect", IMAGE, "--format", "{{json .RepoDigests}}")),
            "source_gold": str(gold_path.relative_to(ROOT)).replace("\\", "/"),
            "comparisons": comparisons,
            "hold_control": {"basis": "Memos-009 with policy intentionally omitted", "actual": findings[4]["verdict"]},
            "scanner_get_requests": 10, "fixture_ids": fixture_ids,
            "limitations": ["4 existing gold cases, plus 1 missing-policy control; not a 36-case performance evaluation",
                            "fixture provisioning POSTs are outside the scanner; scanner sends GET only",
                            "PROTECTED policy explicitly permits both authenticated test principals",
                            "disposable loopback container; no production data or LLM"],
        }
        (output / "validation.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("Memos integration: 4/4 gold cases matched; missing-policy HOLD; 10 GETs; no credentials in reports")
    finally:
        if started:
            docker("stop", "--time", "2", name)


if __name__ == "__main__":
    main()
