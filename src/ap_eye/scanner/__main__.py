"""Serve one explicitly approved local GET run. Ctrl+C revokes it and closes HTTP."""

import argparse
import os
import time
from pathlib import Path

from ..targets import load_config
from .http import LocalReadAdapter
from .run import ApprovedReadRun


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--approve", action="store_true", help="Approve exactly this server-side config")
    parser.add_argument("--port", type=int, default=52175)
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if config.max_requests > 200 or config.max_duration_seconds > 60:
            raise ValueError("Local CLI limits exceeded")
        run = ApprovedReadRun(config, approved=args.approve,
                              caller_token=os.environ.get("AP_EYE_ADAPTER_TOKEN", ""))
        with LocalReadAdapter(run, port=args.port) as adapter:
            print(f"AP_EYE_ADAPTER_READY {adapter.url}", flush=True)
            try:
                while run.snapshot()["status"] == "running":
                    time.sleep(0.1)
            except KeyboardInterrupt:
                run.cancel()
        state = run.snapshot()
        print(f"AP_EYE_ADAPTER_STOP status={state['status']} reason={state['stop_reason']} "
              f"requests_sent={state['requests_sent']}", flush=True)
        if state["stop_reason"] == "cancelled":
            return 130
        return 0 if state["status"] == "completed" else 3
    except (ValueError, OSError):
        parser.exit(2, "Adapter start failed: check approval, config, credentials and local port.\n")


if __name__ == "__main__":
    raise SystemExit(main())
