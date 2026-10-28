"""Run the AP-EYE platform pipeline with the local demo settings (synthetic inputs, local test API)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye import pipeline
from ap_eye.analyzers import BASELINE_ANALYZER
from local_target import LocalTarget
from mock_analyzer import MOCK_ANALYZER, NAME as MOCK_NAME, NOTICE as MOCK_NOTICE


ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
OUTPUT = ROOT / "output"

# The first analyzer feeds the dashboard anomaly view; the rest are shown side by side.
ANALYZERS = [BASELINE_ANALYZER, MOCK_ANALYZER]


def load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def analyze_behavior(traffic: dict) -> tuple[dict, list[dict]]:
    return pipeline.analyze_behavior(traffic, ANALYZERS)


def main(on_stage: Callable[[int], None] | None = None) -> dict:
    return pipeline.run(
        spec=load_json("openapi.json"), traffic=load_json("traffic.json"),
        access_policy=load_json("access_policy.json")["records"], target=LocalTarget,
        analyzers=ANALYZERS, output=OUTPUT,
        input_paths={"openapi": "fixtures/openapi.json", "traffic": "fixtures/traffic.json",
                     "access_policy": "fixtures/access_policy.json"},
        analyzer_notices={MOCK_NAME: MOCK_NOTICE}, on_stage=on_stage,
    )


if __name__ == "__main__":
    main()
