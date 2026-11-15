"""Model admission expires on the original deadline or lost controller heartbeat."""
import json
import time
from pathlib import Path
from http.server import ThreadingHTTPServer
import threading

from scopeweaver_lab.model_budget import ModelCallBudget, make_handler


class LeasedBudget(ModelCallBudget):
    def admit(self):
        try:
            value = json.loads(Path('/work/ops-lease.json').read_text())
            if time.time() >= value['deadline'] or time.time() - value['heartbeat'] > 10:
                return False, 'llm_run_not_active'
        except (ValueError, KeyError, OSError):
            return False, 'llm_run_not_active'
        return super().admit()


def start_proxy():
    server = ThreadingHTTPServer(('127.0.0.1', 11435), make_handler(LeasedBudget()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
