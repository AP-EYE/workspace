"""Check that rejected requests never reach the local test API."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye.guard import guarded_read


def check_rejected(server_address: str, account: str, record_id: int, reason: str) -> None:
    server = SimpleNamespace(server_address=(server_address, 9999), server_port=9999)
    log = StringIO()
    with patch("ap_eye.guard.boundary.read_record") as send_request, redirect_stdout(log):
        try:
            guarded_read(server, account, record_id)
        except ValueError:
            pass
        else:
            raise AssertionError("Out-of-scope request was accepted")
        send_request.assert_not_called()
    assert f"SCAN_GUARD_DENY reason={reason}" in log.getvalue()
    print(log.getvalue().strip())


check_rejected("127.0.0.1", "bob", 5, "target_out_of_scope")
check_rejected("192.0.2.1", "bob", 2, "target_out_of_scope")
check_rejected("127.0.0.1", "unapproved", 2, "account_not_approved")

report = (Path(__file__).resolve().parent / "output" / "report.md").read_text(encoding="utf-8")
assert "Bearer demo-" not in report
assert "synthetic-only" not in report
print("Scope rejection and report redaction: OK")
