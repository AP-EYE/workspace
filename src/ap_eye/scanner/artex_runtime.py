"""Disposable ARTEX runtime using the pinned #105 isolation topology, without Akto.

The host read broker is reached only over a controller-owned Docker exec pipe.
No target credentials/configuration, host mounts or network interfaces enter ARTEX.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path

from scopeweaver_lab.lab import Docker, ROOT
from scopeweaver_lab.policy import CHANNELS, LABEL, UID, inspect_worker, verified_binary
from scopeweaver_lab.worker_lab import WorkerLab
from .scopeweaver import get_tool_spec


class ControlledDocker(Docker):
    def __init__(self, cancelled, deadline):
        super().__init__(os.environ.get('AP_EYE_ARTEX_DOCKER_WSL') == '1')
        self.cancelled, self.deadline, self.cleaning = cancelled, deadline, False

    def run(self, *args, **kwargs):
        if not self.cleaning:
            if self.cancelled.is_set() or time.time() >= self.deadline:
                raise RuntimeError('Run no longer admitted')
            kwargs['timeout'] = min(kwargs.get('timeout', 100), max(.1, self.deadline - time.time()))
        return super().run(*args, **kwargs)


class OpsLab(WorkerLab):
    model_settings = None
    remote_model = None
    max_model_calls = 20

    def runtime_files(self, role, files):
        # This is an immutable source bundle, not a mounted checkout or a target setting.
        for path in (ROOT / 'ap_eye').rglob('*.py'):
            if not any(p in {'tests', 'ops', 'dashboard', 'model'} for p in path.relative_to(ROOT / 'ap_eye').parts):
                files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
        return files

    def model_link_settings(self):
        return {'ops_artex': True}

    def worker_settings(self):
        if self.model_settings:
            return {'model_config': self.model_settings.worker_config(), 'ops_artex': True}
        return {**super().worker_settings(), 'ops_artex': True}

    def start_model(self):
        if not self.model_settings or self.model_settings.provider == 'local':
            return super().start_model()
        from .remote_model import RemoteModel
        self.python_role('model-link', channels=['model'], settings=self.model_link_settings())
        self.remote_model = RemoteModel(self.docker, self.directory, self.model_settings, self.max_model_calls)
        self.remote_model.start(self.name('model-link'))
        self.wait_model()
        self.state['model_runtime'] = self.model_settings.public()
        self.remember()

    def check_worker(self):
        return inspect_worker(self.docker.inspect(self.name('worker')), run_id=self.state['run_id'],
                              image=self.lock['images']['python'], volumes=self.state['volumes'])

    def start(self, run_id, binary):
        if self.state is not None:
            raise ValueError('Execution IDs cannot be resumed')
        self.directory.mkdir(parents=True, exist_ok=False)
        self.state = {'version': 1, 'ops_run_id': run_id, 'run_id': run_id[:12],
                      'engine_id': self.docker.text('info', '--format', '{{.ID}}'),
                      'containers': {}, 'volumes': {}, 'networks': [], 'original_containers': []}
        self.remember()
        for channel in CHANNELS:
            name = f'ape105-{run_id[:12]}-{channel}'
            # Register ownership before creation so crash recovery includes partially prepared resources.
            self.state['volumes'][channel] = name
            self.remember()
            self.docker.run('volume', 'create', '--label', f'{LABEL}={run_id[:12]}', name)
        self.run_container('volume-init', self.lock['images']['python'], user='0:0',
                           volumes=[f'type=volume,src={name},dst=/channels/{channel}'
                                    for channel, name in self.state['volumes'].items()],
                           command=['python', '-c', "import os; [os.chmod('/channels/'+c,0o777) for c in " + repr(list(CHANNELS)) + ']'])
        if self.docker.text('wait', self.name('volume-init')) != '0':
            raise RuntimeError('Channel initialization failed')
        self.start_database()
        self.python_role('database-link', network='container:' + self.name('database'), channels=['database'])
        self.start_model()
        self.python_role('worker', channels=list(CHANNELS), readonly=True, release=False,
                         binary=binary, settings={'postgres_dsn': self._dsn, **self.worker_settings()})
        del self._dsn
        self.check_worker()
        self.docker.write(self.name('worker'), '/runtime/ready')
        self.wait_health()

    def run_container(self, role, *args, **kwargs):
        self.state['containers'][role] = f"ape105-{self.state['run_id']}-{role}"
        self.remember()
        return super().run_container(role, *args, **kwargs)

    def down(self):
        try:
            bridge_closed = self.remote_model.close() if self.remote_model else True
        except Exception:
            bridge_closed = False
        super().down()
        if self.state:
            # A failed inspect is not sufficient evidence of absence.
            ownership = f'{LABEL}={self.state["run_id"]}'
            for kind in ('container', 'volume', 'network'):
                remaining = self.docker.text(kind, 'ls', *(['-a'] if kind == 'container' else []),
                                             '--filter', 'label=' + ownership, '-q')
                if remaining:
                    raise RuntimeError('Owned resources remain after cleanup')
        if not bridge_closed:
            raise RuntimeError('Model transport has not terminated')


class DockerArtex:
    def __init__(self, run_id, cancelled, deadline, *, state_root=None):
        if not re.fullmatch('[a-f0-9]{24}', run_id):
            raise ValueError('Invalid run ID')
        self.run_id, self.cancelled, self.deadline = run_id, cancelled, deadline
        self.root = Path(state_root or os.environ.get('AP_EYE_ARTEX_STATE', str(ROOT / '.runtime/artex-ops'))).resolve()
        self.docker = ControlledDocker(cancelled, deadline)
        self.lab = OpsLab(self.docker, self.root / run_id)
        self.pipe = None
        self.relay_thread = None
        self.task_id = None
        self.activity_cursor = 0
        self.usage = {'admitted_calls': 0, 'input_tokens': None, 'output_tokens': None,
                      'accounting_complete': False}

    def prepare(self, config, max_llm_calls, broker):
        from .model_settings import ModelSettings
        self.lab.model_settings = ModelSettings.from_environment(require_key=True)
        self.lab.max_model_calls = max_llm_calls
        pin = self.lab.lock['scopeweaver']
        cache = Path(os.environ.get('AP_EYE_ARTEX_RELEASE', str(ROOT / '.runtime/scopeweaver-releases' / (pin['archive_sha256'] + '.zip'))))
        binary = verified_binary(cache.read_bytes(), pin)  # No runtime downloads/installations.
        self.lab.start(self.run_id, binary)
        self.heartbeat()
        self.docker.execute(self.lab.name('model-link'),
            'from scopeweaver_lab.model_budget import ModelCallBudget; import json,sys; v=json.load(sys.stdin); ModelCallBudget().arm(v["run_id"],v["max_calls"])',
            data=json.dumps({'run_id': self.run_id, 'max_calls': max_llm_calls}).encode())
        caller = secrets.token_urlsafe(48)
        self.pipe = subprocess.Popen(self.docker.command + ['exec', '-i', '--user', UID, self.lab.name('worker'),
                                     'python', '-m', 'ap_eye.scanner.artex_worker', 'relay'],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.pipe.stdin.write((json.dumps({'token': caller}) + '\n').encode())
        self.pipe.stdin.flush()
        ready = threading.Event()

        def relay():
            try:
                if json.loads(self.pipe.stdout.readline(4097)) != {'ready': True}:
                    return
                ready.set()
                while not self.cancelled.is_set():
                    line = self.pipe.stdout.readline(4097)
                    if not line or len(line) > 4096:
                        break
                    status, body = broker.execute(json.loads(line))
                    self.pipe.stdin.write((json.dumps({'status': status, 'body': body}) + '\n').encode())
                    self.pipe.stdin.flush()
            except (ValueError, OSError):
                pass
            finally:
                broker.revoke()
        self.relay_thread = threading.Thread(target=relay, daemon=True, name='artex-read-broker')
        self.relay_thread.start()
        if not ready.wait(min(5, max(.1, self.deadline - time.time()))):
            raise RuntimeError('ARTEX broker unavailable')
        tool = get_tool_spec(config, caller)
        tool['exec']['timeout_ms'] = min(60000, config.timeout_seconds * 1000 + 3000)
        value = {'run_id': self.run_id, 'seconds': max(1, int(self.deadline - time.time())), 'tool': tool,
                 'selections': [{'api_key': api, 'object_id': obj, 'account': account}
                                for api, obj, account in sorted(broker.required)]}
        result = self.docker.execute(self.lab.name('worker'),
                                    'import json,sys; from ap_eye.scanner.artex_worker import start; print(json.dumps(start(json.load(sys.stdin))))',
                                    data=json.dumps(value).encode())
        self.task_id = json.loads(result.stdout)['task_id']
        return self.task_id

    def heartbeat(self):
        if 'model-link' in (self.lab.state or {}).get('containers', {}):
            self.docker.execute(self.lab.name('model-link'),
                "from pathlib import Path; import sys; p=Path('/work/ops-lease.tmp'); "
                "p.write_bytes(sys.stdin.buffer.read()); p.replace('/work/ops-lease.json')",
                data=json.dumps({'deadline': self.deadline, 'heartbeat': time.time()}).encode())

    def snapshot(self):
        self.heartbeat()
        value = self.docker.execute(self.lab.name('model-link'),
                                   'import json; from scopeweaver_lab.model_budget import ModelCallBudget; print(json.dumps(ModelCallBudget().snapshot(' + repr(self.run_id) + ')))')
        self.usage.update(json.loads(value.stdout))
        if self.lab.remote_model:
            self.usage.update(self.lab.remote_model.summary())
            if self.lab.remote_model.error:
                raise RuntimeError('Remote model failed')
        value = self.docker.execute(self.lab.name('worker'),
            'import json,sys; from ap_eye.scanner.artex_worker import task_snapshot; print(json.dumps(task_snapshot(json.load(sys.stdin))))',
            data=json.dumps({'task_id': self.task_id, 'since': self.activity_cursor}).encode())
        task = json.loads(value.stdout)
        self.activity_cursor = task['activity_cursor']
        return {'task_id': self.task_id, 'task_status': task['task_status'],
                'worker_status': task['worker_status'], 'usage': dict(self.usage)}

    def close(self):
        self.docker.cleaning = True
        confirmed = True
        try:
            if self.lab.state and 'model-link' in self.lab.state['containers']:
                try:
                    value = self.docker.execute(self.lab.name('model-link'),
                        'import json; from scopeweaver_lab.model_budget import ModelCallBudget; print(json.dumps(ModelCallBudget().close(' + repr(self.run_id) + ')))')
                    self.usage.update(json.loads(value.stdout))
                except Exception:
                    # Missing accounting is unknown, even when container removal later succeeds.
                    self.usage['admitted_calls'] = None
            if self.lab.state:
                self.lab.down()  # Verifies engine + ownership for every resource before removal.
        except Exception:
            confirmed = False
        finally:
            if self.lab.remote_model:
                self.usage.update(self.lab.remote_model.summary())
            elif self.lab.state and self.lab.state.get('model_runtime', {}).get('provider') == 'openrouter':
                try:
                    self.usage.update(json.loads((self.lab.directory / 'model-usage.json').read_text(encoding='utf-8')))
                except (OSError, ValueError):
                    self.usage.update(accounting_complete=False, upstream_request_state='unknown')
            if self.pipe:
                if self.pipe.poll() is None:
                    self.pipe.terminate()
                try:
                    self.pipe.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.pipe.kill()
                    self.pipe.wait(timeout=5)
                for stream in (self.pipe.stdin, self.pipe.stdout):
                    stream.close()
            if self.relay_thread:
                self.relay_thread.join(timeout=5)
                confirmed = confirmed and not self.relay_thread.is_alive()
        return confirmed

    @classmethod
    def recover(cls, run_id):
        runtime = cls(run_id, threading.Event(), time.time())
        if runtime.lab.state and runtime.lab.state.get('ops_run_id') != run_id:
            return {'confirmed': False, 'usage': None}
        confirmed = runtime.close()
        usage = dict(runtime.usage) if 'run_id' in runtime.usage else None
        return {'confirmed': confirmed, 'usage': usage}
