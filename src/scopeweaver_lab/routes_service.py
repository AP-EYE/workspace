"""Trusted controller; starts/stops only through root-owned files, never HTTP."""

import json
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from ap_eye.scanner.http import _unique_object, _invalid_constant
from .bridge import fixed_link
from .routes_run import RouteRun
from .service import STOP, save, serve


def run_routes(settings, alice_cookie, bob_cookie, receipts):
    link = fixed_link("akto", 8080, frontend=True)
    current = [None]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, status, value):
            raw = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

        def dispatch(self):
            self.connection.settimeout(4)
            run = current[0]
            if run is None:
                return self.send(403, {"error": "approval_required", "target_status": None})
            if self.path in {"/v1/read", "/v1/akto"}:
                if self.command != "POST":
                    return self.send(405, {"error": "method_not_allowed"})
                if (self.headers.get_all("Host") != ["127.0.0.1:52175"] or self.headers.get_all("Origin")
                        or self.headers.get_all("Authorization") != ["Bearer " + run.command["caller_token"]]):
                    return self.send(401, {"error": "unauthorized"})
                try:
                    lengths = self.headers.get_all("Content-Length") or []
                    if len(lengths) != 1 or not lengths[0].isdigit() or not 1 <= int(lengths[0]) <= 4096 or self.headers.get_all("Transfer-Encoding"):
                        raise ValueError
                    value = json.loads(self.rfile.read(int(lengths[0])), object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
                except (ValueError, OSError):
                    return self.send(400, {"error": "invalid_request"})
                if self.path == "/v1/read":
                    status, envelope, _ = run.read_public(value)
                    return self.send(status, envelope)
                if value != {"case_id": run.command["case_id"]} or run.command["route"] != "R1":
                    return self.send(403, {"error": "tool_not_approved"})
                return self.send(200, run.akto())
            return self.send(*run.target(self.command, self.path, self.headers.get("Cookie")))

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = dispatch

    server = serve(Handler, 52175)
    save("routes-ready.json", {"ready": True})
    environ = {"AP_EYE_MEMOS_ALICE_COOKIE": alice_cookie, "AP_EYE_MEMOS_BOB_COOKIE": bob_cookie}
    seen = set()
    try:
        while not STOP.wait(.1):
            for path in sorted(Path("/runtime").glob("route-command-*.json")):
                if path.name in seen:
                    continue
                seen.add(path.name)
                command = json.loads(path.read_text())
                run = RouteRun(command, environ, receipts)
                current[0] = run
                stopped = threading.Event()
                def watch(active=run, done=stopped):
                    while not done.wait(.05) and not STOP.is_set():
                        if Path("/runtime/route-stop-" + active.run_id).exists():
                            active.finish()  # Revoke admission even while a native Akto job is being polled.
                            return
                watcher = threading.Thread(target=watch, daemon=True)
                watcher.start()
                run.persist()
                if command.get("validation"):
                    save("route-validation-private-" + run.run_id + ".json", {"aliases": run.aliases})
                save("route-ready-" + run.run_id + ".json", {"ready": True})
                if command["route"] in {"R2", "A"}:
                    run.akto()
                    save("route-prefeed-" + run.run_id + ".json", {"akto": run.akto_result, **run.verdict()})
                elif command["route"] == "R2S":
                    obj = run.config.apis[0].objects[0]
                    run.read_public({"api_key": "read", "object_id": str(obj.object_id), "account": obj.owner_account}, "preseed")
                    save("route-prefeed-" + run.run_id + ".json", {"akto": {"stage": "NO_AKTO_CONTROL", "run_id": run.run_id,
                         "evidence": list(run.evidence().values())}, **run.verdict()})
                if command["route"] == "D":
                    from ap_eye.scan import scan_target
                    result = scan_target(run.config, approved=True, environ=environ)
                    save("route-configured-" + run.run_id + ".json", result)
                while not STOP.wait(.1) and not Path("/runtime/route-stop-" + run.run_id).exists():
                    run.persist()
                run.finish()
                stopped.set()
                watcher.join(timeout=5)
                with run.job_lock:
                    pass  # Drain the bounded native-control call before publishing terminal evidence.
                try:
                    run.stop_akto()
                    stop_result = "native_stop_requested" if run.akto_run_id else "not_started"
                except Exception:
                    stop_result = "native_stop_failed_boundary_revoked"
                save("route-final-" + run.run_id + ".json", {**run.public(), **run.verdict(), "akto_stop": stop_result})
                # Keep the terminal guard installed until the next controller command.
    finally:
        if current[0]:
            current[0].cancel()
        server.shutdown()
        server.server_close()
        link.shutdown()
        link.server_close()
