"""Offline, synthetic replay of the candidate traffic rules; does not call the target API."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye.analyzers.behavior_rules import run_replay


DEFAULT = Path(__file__).resolve().parent / "fixtures" / "behavior_replay.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay saved API events through the candidate traffic rules")
    parser.add_argument("source", type=Path, nargs="?", default=DEFAULT, help="JSON events + training/observed window starts")
    args = parser.parse_args()
    data = json.loads(args.source.read_text(encoding="utf-8"))
    if not isinstance(data.get("events"), list) or not isinstance(data.get("normal_starts"), list):
        raise ValueError("source must contain events and normal_starts lists")
    common = {"api_id": data["api_id"], "actor": data["actor"], "normal_starts": data["normal_starts"],
              "duration_seconds": data.get("duration_seconds", 300)}
    observed = run_replay(data["events"], observed_start=data["observed_start"], **common)
    result = {"notice": "Traffic anomaly signals only; not BOLA verdicts or measured real-world detection accuracy.",
              "source": "synthetic" if args.source.resolve() == DEFAULT.resolve() else "provided replay",
              "observed": observed}
    if "control_start" in data:
        result["normal_control"] = run_replay(data["events"], observed_start=data["control_start"], **common)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
