"""Short-lived UI telemetry. No request contents, decisions or database writes."""
from collections import OrderedDict
from contextlib import contextmanager
from threading import Lock
from time import monotonic


class Progress:
    """One instance per application, shared by its ingestion and decision workers."""

    def __init__(self):
        self._lock = Lock()
        self._recent = OrderedDict()
        self._serial = 0

    def publish(self, trace):
        with self._lock:
            if trace.serial is None:
                self._serial += 1
                trace.serial = self._serial
            key = trace.serial
            self._recent[key] = (monotonic(), trace.owner, trace.replay, trace.upload, {
                'run': key, 'analysis_id': trace.analysis_id, 'job_id': trace.job_id,
                'steps': dict(trace.steps), 'state': trace.state,
            })
            self._recent.move_to_end(key)
            while len(self._recent) > 128:
                # A busy batch must not evict a slower job in the other worker.
                oldest = next((k for k, entry in self._recent.items()
                               if entry[-1]['state'] != 'running'), next(iter(self._recent)))
                del self._recent[oldest]

    def snapshot(self, user, replay=None):
        with self._lock:
            now = monotonic()
            result = []
            for at, owner, batch, upload, item in reversed(self._recent.values()):
                if batch != replay and not (batch and upload and upload == replay):
                    continue
                if batch is not None and (user['role'] == 'viewer' or owner != user['username']):
                    continue
                if now - at < (600 if 'running' in item['steps'].values() else 6):
                    result.append(item)
            return result


class Trace:
    """Only the producing thread mutates a trace. Readers get copies at transitions."""

    def __init__(self, progress, analysis_id, *, job_id=None, replay=None, owner=None, upload=None):
        self.progress = progress
        self.analysis_id = analysis_id
        self.job_id = job_id
        self.replay = replay
        self.upload = upload
        self.owner = owner
        self.serial = None
        self.steps = {}
        self.state = 'running'

    def publish(self):
        if self.progress is not None:
            self.progress.publish(self)

    def start(self, name):
        if self.steps.get(name) == 'running':
            return
        for stage, state in self.steps.items():
            if state == 'running':
                self.steps[stage] = 'done'
        self.steps[name] = 'running'
        self.publish()

    def finish(self, state):
        self.state = state
        for stage, value in self.steps.items():
            if value == 'running':
                self.steps[stage] = {'failed': 'error', 'pending': 'waiting'}.get(state, 'done')
        self.publish()

    @contextmanager
    def step(self, name):
        self.start(name)
        try:
            yield
        except Exception:
            self.finish('failed')
            raise
        self.steps[name] = 'done'
        self.publish()
