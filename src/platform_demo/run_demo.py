"""Run the AP-EYE platform pipeline with the local demo settings (synthetic inputs, local test API)."""

from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Callable

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye import pipeline
from ap_eye.analyzers import DEFAULT_ANALYZER, build_event_input
from ap_eye.targets import parse_config
from local_target import LocalTarget
from mock_analyzer import EVENT_MOCK_ANALYZER, NAME as MOCK_NAME, NOTICE as MOCK_NOTICE


ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
OUTPUT = ROOT / "output"

# The first analyzer feeds the dashboard anomaly view; the rest are shown side by side.
ANALYZERS = [DEFAULT_ANALYZER, EVENT_MOCK_ANALYZER]


def load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def analyze_behavior(traffic: dict) -> tuple[dict, list[dict]]:
    return pipeline.analyze_behavior(traffic, ANALYZERS)


def main(on_stage: Callable[[int], None] | None = None) -> dict:
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalTarget)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        data = load_json("target.json")
        data["base_url"] = f"http://127.0.0.1:{server.server_port}"
        policies = load_json("access_policy.json")["records"]
        for obj in data["apis"][0]["objects"]:
            obj["policy"] = policies.get(str(obj["id"]))
        replay = load_json("behavior_replay.json")
        traffic = build_event_input(replay["events"], api_id=replay["api_id"], actor=replay["actor"],
                                    normal_starts=replay["normal_starts"], observed_start=replay["observed_start"])
        sample = data["apis"][0]
        traffic["sample_request"] = {"method": sample["method"],
                                     "path": sample["path"].replace("{recordId}", str(sample["objects"][0]["id"]))}
        return pipeline.run(
            spec=load_json("openapi.json"), traffic=traffic,
            target_config=parse_config(data), approved=True,
            environ={"AP_EYE_DEMO_BOB": "demo-bob", "AP_EYE_DEMO_ALICE": "demo-alice"},
            analyzers=ANALYZERS, output=OUTPUT,
            input_paths={"openapi": "fixtures/openapi.json", "traffic": "fixtures/behavior_replay.json",
                         "access_policy": "fixtures/access_policy.json"},
            analyzer_notices={MOCK_NAME: MOCK_NOTICE}, on_stage=on_stage,
        )
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


if __name__ == "__main__":
    main()
