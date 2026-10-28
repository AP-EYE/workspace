"""Request-level execution boundary.

The approved target, objects and accounts are still the local demo values (127.0.0.1,
records 2-4, bob/alice). Making them configurable is #54.
"""

from __future__ import annotations

import json
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SCOPE_METHODS = {"GET"}
MAX_SCAN_REQUESTS = 6


def read_record(port: int, account: str, record_id: int) -> dict:
    url = f"http://127.0.0.1:{port}/api/records/{record_id}"
    request = Request(url, headers={"Authorization": f"Bearer demo-{account}"}, method="GET")
    try:
        with urlopen(request, timeout=3) as response:
            return {"account": account, "status": response.status, "body": json.loads(response.read())}
    except HTTPError as error:
        return {"account": account, "status": error.code, "body": None}


def guarded_read(server: ThreadingHTTPServer, account: str, record_id: int) -> dict:
    """Check the approved target and account at the request boundary."""
    if server.server_address[0] != "127.0.0.1" or record_id not in {2, 3, 4}:
        print("SCAN_GUARD_DENY reason=target_out_of_scope", flush=True)
        raise ValueError("Request is outside the approved local target")
    if account not in {"bob", "alice"}:
        print("SCAN_GUARD_DENY reason=account_not_approved", flush=True)
        raise ValueError("Unapproved test account")
    return read_record(server.server_port, account, record_id)
