"""Check that rejected requests never reach the local test API."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from unittest.mock import patch

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye.guard import ScanBoundary
from ap_eye.targets import parse_config


def check_rejected(api_key: str, account: str, record_id: int, reason: str) -> None:
    data = json.loads((Path(__file__).parent / "fixtures/target.json").read_text(encoding="utf-8"))
    boundary = ScanBoundary(parse_config(data), approved=True,
                            environ={"AP_EYE_DEMO_BOB": "demo-bob", "AP_EYE_DEMO_ALICE": "demo-alice"})
    log = StringIO()
    with patch("ap_eye.guard.boundary.http.client.HTTPConnection") as send_request, redirect_stdout(log):
        try:
            boundary.read(api_key, record_id, account)
        except ValueError:
            pass
        else:
            raise AssertionError("Out-of-scope request was accepted")
        send_request.assert_not_called()
    assert f"SCAN_GUARD_DENY reason={reason}" in log.getvalue()
    print(log.getvalue().strip())


check_rejected("records", "bob", 5, "target_out_of_scope")
check_rejected("unapproved-api", "bob", 2, "target_out_of_scope")
check_rejected("records", "unapproved", 2, "account_not_approved")

report = (Path(__file__).resolve().parent / "output" / "report.md").read_text(encoding="utf-8")
assert "Bearer demo-" not in report
assert "synthetic-only" not in report
print("Scope rejection and report redaction: OK")
