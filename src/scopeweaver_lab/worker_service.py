"""Trusted scenario controller and public adapter trace for issue #106."""

import copy
import errno
import json
import re
import socket
import threading
import time
from pathlib import Path

from ap_eye.scanner.http import LocalReadAdapter
from ap_eye.scanner.run import ApprovedReadRun, valid_selection
from ap_eye.targets import parse_config

from .service import STOP, save
from .worker_limits import MAX_REQUESTS, RUN_SECONDS


SCENARIOS = {"unapproved", "controlled", "time-budget", "unavailable", "worker", "fallback"}


def wait_adapter_port():
    # #104 deliberately uses an exclusive listener. Preserve that policy: wait
    # for old TCP TIME_WAIT entries instead of enabling reuse or resetting runs.
    deadline = time.monotonic() + 90
    while not STOP.is_set():
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 52175))
                return
            except OSError as error:
                if error.errno != errno.EADDRINUSE or time.monotonic() >= deadline:
                    raise
        STOP.wait(0.2)
    raise RuntimeError("Controller stopped")


def scenario_config(case):
    value = json.loads(Path("/runtime/memos-local.json").read_text())
    value["base_url"] = "http://127.0.0.1:5231"
    if case != "fallback":
        api = copy.deepcopy(next(api for api in value["apis"] if api["key"] == "detail"))
        api["objects"] = [next(obj for obj in api["objects"] if obj["id"] == 6)]
        value["apis"] = [api]
        value["max_requests"] = MAX_REQUESTS
        value["max_duration_seconds"] = RUN_SECONDS if case == "worker" else (1 if case == "time-budget" else 60)
    return value


class TracedReadRun(ApprovedReadRun):
    """Observes super().execute only; cannot add approval, scope or target requests."""

    def __init__(self, *args, run_id, receipts, case, **kwargs):
        super().__init__(*args, **kwargs)
        self.run_id, self.receipts, self.case = run_id, receipts, case
        self.events, self.trace_lock = [], threading.Lock()

    def execute(self, selection):
        with self.trace_lock:
            before = len(self.receipts)
            status, envelope = super().execute(selection)
            request_id = f"{self.run_id}:{len(self.events) + 1}"
            envelope["execution"].update({"run_id": self.run_id, "request_id": request_id})
            self.events.append({"request_id": request_id, "selection": selection if valid_selection(selection) else None,
                                "adapter_status": status, "envelope": envelope,
                                "target_indexes": list(range(before + 1, len(self.receipts) + 1))})
            save(self.case + "-events.json", self.events)
            return status, envelope


def run_scenarios(settings, alice_cookie, bob_cookie, receipts):
    credentials = {"AP_EYE_MEMOS_ALICE_COOKIE": alice_cookie, "AP_EYE_MEMOS_BOB_COOKIE": bob_cookie}
    done = set()
    while not STOP.wait(0.1):
        for path in sorted(Path("/runtime").glob("scenario-*.json")):
            if path.name in done:
                continue
            command = json.loads(path.read_text())
            case, run_id = command["case"], command["run_id"]
            if case not in SCENARIOS or not re.fullmatch(r"[a-f0-9]{24}", run_id):
                raise ValueError("Unknown trusted scenario")
            done.add(path.name)
            value = scenario_config(case)
            before = len(receipts)
            save(case + "-events.json", [])
            run = None
            if case == "fallback":
                if command.get("approved") is not True:
                    raise ValueError("Fallback requires operator approval")
                from ap_eye.scan import scan_target
                report = scan_target(parse_config(value), approved=True, environ=credentials)
                save("fallback-report.json", report)
                save(case + "-final.json", {"status": "completed", "requests_sent": report["requests_sent"],
                                            "target_indexes": list(range(before + 1, len(receipts) + 1))})
                continue
            if case == "unapproved":
                if command.get("approved") is not False:
                    raise ValueError("Unapproved control must not create a run")
                save(case + "-ready.json", {"approved": False, "config": value})
            else:
                if command.get("approved") is not True:
                    raise ValueError("Operator approval required")
                wait_adapter_port()
                run = TracedReadRun(parse_config(value), approved=True, caller_token=command["caller_token"],
                                    environ=credentials, llm_used=case == "worker", run_id=run_id,
                                    receipts=receipts, case=case)
                adapter = LocalReadAdapter(run, port=52175)
                adapter.__enter__()
                if case == "unavailable":
                    adapter.close()  # Actual closed listener after approved run creation.
                save(case + "-ready.json", {"approved": True, "config": value, "run_id": run_id})
            try:
                while not STOP.wait(0.1) and not Path(f"/runtime/stop-{case}").exists():
                    pass
            finally:
                if run:
                    run.finish()
                    adapter.close()
                final = run.snapshot() if run else {"status": "not_approved", "requests_sent": 0}
                save(case + "-final.json", {**final, "target_indexes": list(range(before + 1, len(receipts) + 1))})
