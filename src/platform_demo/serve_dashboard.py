"""Start the platform dashboard (``ap_eye.dashboard``) on the local demo run."""

from __future__ import annotations

import os

import psycopg

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye.collector.gateway import read_gateway_log
from ap_eye.dashboard import serve
from ap_eye.inventory.openapi import import_spec
from ap_eye.inventory.store import connect
from ap_eye.inventory.traffic import record_traffic
from run_demo import ROOT, load_json, main

# src/docker-compose.yml의 개발 DB와 게이트웨이 로그
DEV_DSN = "postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye"
GATEWAY_LOG = ROOT.parent / ".runtime" / "gateway" / "access.log"


def seed_inventory(dsn: str) -> str | None:
    """데모 명세와 게이트웨이 로그를 인벤토리 저장소에 넣는다. 저장소가 없으면 None을 돌려준다."""
    try:
        with connect(dsn) as conn:
            import_spec(conn, load_json("openapi.json"))
            if GATEWAY_LOG.exists():
                with GATEWAY_LOG.open(encoding="utf-8") as handle:
                    events, stats = read_gateway_log(handle)
                record_traffic(conn, events)
                print(f"Inventory: gateway log {stats['parsed']}/{stats['received']} lines", flush=True)
        return dsn
    except psycopg.Error as error:
        print(f"Inventory store unavailable ({error.__class__.__name__}); inventory page shows the notice", flush=True)
        return None


if __name__ == "__main__":
    dsn = seed_inventory(os.environ.get("AP_EYE_DATABASE_URL", DEV_DSN))
    serve(main, int(os.environ.get("AP_EYE_PORT", "52173")), dsn)
