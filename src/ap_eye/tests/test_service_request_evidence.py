"""Integrated-service wiring for the request-evidence gateway and the test-owned /2 scoring smoke.

* Assembled compose config (docker compose CLI only, no daemon): evidence gateway mounts, reputation kept, ownership as a
  JSON string, AP_EYE_ML_MODE=request for the isolated service ONLY (the shared compose file stays at the window default).
* scripts/service.py: ownership conversion, command sequence.
* run_service_ml_smoke helpers (pure) with a real fixture bundle.
* Live (opt-in AP_EYE_RUN_NGINX_PROBE=1 + Docker + nginx image + test DB): the compose-assembled gateway -> real access.log
  -> /api/inputs/gateway storage -> rule clear (service rules) -> actual per-request score of a fixture model, read back
  from the persisted analysis. Fixture only: no detection-quality claim. Uses the *_test database, never the dashboard DB.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from ap_eye.tests import run_service_ml_smoke as smoke
from ap_eye.tests import run_service_model_warmup as model_warmup
from ap_eye.tests import run_service_smoke as service_smoke
from ap_eye.tests import run_service_worker_release as worker_release
from ap_eye.ops import server as ops_server
from ap_eye.tests.test_gateway_request_metadata import NGINX_IMAGE, docker_exe, docker_ready

SRC = Path(__file__).resolve().parents[2]
ROOT = SRC.parent
GATEWAY = SRC / 'ap_eye' / 'gateway'
SERVICE_SCRIPT = ROOT / 'scripts' / 'service.py'
COMPOSE_FILES = ('src/docker-compose.yml', 'src/docker-compose.demo.yml', 'src/docker-compose.service.yml')
OWNERSHIP_FILE = SRC / 'examples' / 'ownership-vulnshop.json'
SOURCE = 'VulnShop integrated service'


def load_service_script():
    spec = importlib.util.spec_from_file_location('ap_eye_service_script', SERVICE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SERVICE = load_service_script()
TARGET_REV_STUB = SERVICE.TARGET_REV + chr(10)


def compose_env(**over):
    env = {**os.environ, 'AP_EYE_VULNSHOP_DIR': 'C:/nonexistent/vulnshop', 'AP_EYE_SERVICE_STATE': 'C:/nonexistent/state',
           'AP_EYE_SERVICE_LOG_KEY': 'k' * 64, 'AP_EYE_SERVICE_ADMIN_PASSWORD': 'p' * 24,
           'AP_EYE_SERVICE_GATEWAY_OWNERSHIP': SERVICE.gateway_ownership(), **over}
    for name in [name for name, value in over.items() if value is None]:
        env.pop(name, None)
    return env


def compose_exe():
    """A docker CLI that has the compose plugin (a PATH shim may lack it while Docker Desktop's own CLI has it)."""
    for candidate in (shutil.which('docker'), 'C:/Users/imcas/AppData/Local/Programs/DockerDesktop/resources/bin/docker.exe'):
        if candidate and Path(candidate).exists():
            try:
                if subprocess.run([candidate, 'compose', 'version'], capture_output=True, timeout=30).returncode == 0:
                    return candidate
            except (OSError, subprocess.SubprocessError):
                pass
    return None


def compose_config(files=COMPOSE_FILES, **over) -> subprocess.CompletedProcess:
    exe = compose_exe()
    if exe is None:
        raise unittest.SkipTest('docker compose CLI not found')
    args = [exe, 'compose']
    for name in files:
        args += ['-f', name]
    done = subprocess.run([*args, 'config', '--format', 'json'], cwd=ROOT, env=compose_env(**over), capture_output=True,
                          text=True, timeout=120)
    if 'unknown command' in done.stderr or "'compose' is not a docker command" in done.stderr:
        raise unittest.SkipTest('docker compose plugin not available')
    return done


def targets(service: dict) -> dict:
    return {Path(item['target']).as_posix(): Path(item['source']).name for item in service.get('volumes', [])
            if item.get('type') == 'bind'}


class ComposeAssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        done = compose_config()
        if done.returncode:
            raise AssertionError('assembled compose config is invalid: ' + done.stderr[-500:])
        cls.config = json.loads(done.stdout)
        cls.gateway = cls.config['services']['gateway']

    def test_gateway_runs_the_evidence_conf_with_evidence_and_origin_scripts(self):
        mounts = targets(self.gateway)
        self.assertEqual('nginx.evidence.conf', mounts['/etc/nginx/templates/nginx.conf.template'])
        self.assertEqual('evidence.js', mounts['/etc/nginx/njs/evidence.js'])
        self.assertEqual('origin.js', mounts['/etc/nginx/njs/origin.js'])
        for name in ('evidence.js', 'origin.js', 'nginx.evidence.conf'):
            self.assertTrue((GATEWAY / name).is_file(), name)

    def test_reputation_mounts_survive_and_match_the_includes_of_the_evidence_conf(self):
        mounts = targets(self.gateway)
        self.assertEqual('reputation.js', mounts['/etc/nginx/njs/reputation.js'])
        self.assertEqual('reputation.conf', mounts['/etc/nginx/ap-eye-http.d/reputation.conf'])
        self.assertEqual('reputation-location.conf', mounts['/etc/nginx/ap-eye-location.d/reputation.conf'])
        self.assertEqual('reputation-server.conf', mounts['/etc/nginx/ap-eye-server.d/reputation.conf'])
        includes = lambda name: set(re.findall(r'^\s*include (\S+);', (GATEWAY / name).read_text(encoding='utf-8'), re.M))
        self.assertEqual(includes('nginx.conf'), includes('nginx.evidence.conf'))  # latest develop includes kept

    def test_both_correlation_headers_come_from_one_pinned_value(self):
        text = (GATEWAY / 'nginx.evidence.conf').read_text(encoding='utf-8')
        self.assertIn('add_header X-Request-ID $ap_eye_request_id always;', text)
        self.assertIn('add_header X-AP-EYE-Request-ID $ap_eye_request_id always;', text)
        self.assertNotIn('$request_id always', text)  # a second read would mint a different ID than the log line
        for header in ('X-Request-ID', 'X-AP-EYE-Request-ID'):
            self.assertIn(f'proxy_hide_header {header};', text)

    def test_gateway_ownership_is_the_json_string_of_the_repo_config_not_a_path(self):
        value = self.gateway['environment']['AP_EYE_OWNERSHIP']
        self.assertEqual(json.loads(OWNERSHIP_FILE.read_text(encoding='utf-8')), json.loads(value))
        self.assertFalse(value.endswith('.json'))
        # ops keeps reading the same file by path
        self.assertEqual('/config/ownership-vulnshop.json', self.config['services']['ops']['environment']['AP_EYE_OWNERSHIP'])

    def test_stage2_preview_opt_in_does_not_change_gateway_logging(self):
        for value, expected in ((None, '0'), ('1', '1')):
            with self.subTest(value=value):
                done = compose_config(AP_EYE_STAGE2_PREFIX_PREVIEWS=value)
                self.assertEqual(done.returncode, 0, done.stderr[-300:])
                services = json.loads(done.stdout)['services']
                self.assertEqual(services['gateway']['environment']['AP_EYE_PREFIX_PREVIEWS'], '1')
                self.assertEqual(services['ops']['environment']['AP_EYE_STAGE2_PREFIX_PREVIEWS'], expected)

    def test_ml_mode_request_is_set_for_the_isolated_service_only(self):
        self.assertEqual('request', self.config['services']['ops']['environment']['AP_EYE_ML_MODE'])
        for name in ('docker-compose.yml', 'docker-compose.demo.yml'):
            self.assertNotIn('AP_EYE_ML_MODE', (SRC / name).read_text(encoding='utf-8'), name)  # default stays window
        base = compose_config(files=COMPOSE_FILES[:2])
        self.assertEqual(0, base.returncode, base.stderr[-300:])
        self.assertNotIn('AP_EYE_ML_MODE', json.dumps(json.loads(base.stdout)))

    def test_ollama_keeps_the_same_16k_runner_loaded_after_warmup(self):
        ollama = self.config['services']['ollama']['environment']
        self.assertEqual('16384', ollama['OLLAMA_CONTEXT_LENGTH'])
        self.assertEqual('-1', ollama['OLLAMA_KEEP_ALIVE'])
        self.assertEqual('1', ollama['OLLAMA_FLASH_ATTENTION'])
        self.assertEqual('q8_0', ollama['OLLAMA_KV_CACHE_TYPE'])
        self.assertEqual('1', ollama['OLLAMA_NUM_PARALLEL'])
        self.assertEqual('/tmp/ap-eye-model-ready',
                         self.config['services']['ops']['environment']['AP_EYE_STAGE2_WORKER_GATE'])

    def test_service_elasticsearch_heap_leaves_room_for_the_16k_runner(self):
        elasticsearch = self.config['services']['elasticsearch']['environment']
        self.assertEqual('-Xms256m -Xmx256m', elasticsearch['ES_JAVA_OPTS'])

    def test_missing_ownership_is_refused_not_silently_dropped(self):
        done = compose_config(AP_EYE_SERVICE_GATEWAY_OWNERSHIP=None)
        self.assertNotEqual(0, done.returncode)
        self.assertIn('AP_EYE_SERVICE_GATEWAY_OWNERSHIP', done.stderr)

    def published(self, name, **over):
        done = compose_config(**over)
        self.assertEqual(0, done.returncode, done.stderr[-500:])
        service = json.loads(done.stdout)['services'][name]
        return [(p['host_ip'], int(p['published']), p['target']) for p in service['ports']]

    def test_default_host_ports_are_unchanged_and_gateway_has_no_inherited_duplicate(self):
        self.assertEqual([('127.0.0.1', 58083, 8080)], self.published('gateway'))
        self.assertEqual([('127.0.0.1', 58084, 8080)], self.published('vulnshop-web'))

    def test_host_ports_can_be_overridden_while_container_ports_stay_fixed(self):
        over = {'AP_EYE_SERVICE_GATEWAY_PORT': '58283', 'AP_EYE_SERVICE_WEB_PORT': '58284'}
        self.assertEqual([('127.0.0.1', 58283, 8080)], self.published('gateway', **over))
        self.assertEqual([('127.0.0.1', 58284, 8080)], self.published('vulnshop-web', **over))
        done = compose_config(**over)
        config = json.loads(done.stdout)['services']
        self.assertEqual('vulnshop:3000', config['gateway']['environment']['AP_EYE_UPSTREAM'])
        self.assertNotIn('ports', config['vulnshop'])

    def test_base_gateway_is_unchanged(self):
        base = json.loads(compose_config(files=COMPOSE_FILES[:1]).stdout)['services']['gateway']
        self.assertEqual('nginx.conf', targets(base)['/etc/nginx/templates/nginx.conf.template'])
        self.assertEqual('log.js', targets(base)['/etc/nginx/njs/log.js'])
        self.assertNotIn('AP_EYE_OWNERSHIP', base['environment'])


class LauncherTests(unittest.TestCase):
    def test_service_smoke_retries_only_temporary_startup_failures(self):
        class Reply(io.BytesIO):
            headers = {'X-AP-EYE-Request-ID': 'a' * 32}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        class Opener:
            def __init__(self, replies):
                self.replies = iter(replies)
                self.calls = 0

            def open(self, *_args, **_kwargs):
                self.calls += 1
                reply = next(self.replies)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        temporary = URLError(socket.gaierror(socket.EAI_AGAIN, 'temporary failure'))
        opener = Opener([temporary, Reply(b'{}')])
        with patch.object(service_smoke.time, 'sleep') as waited:
            payload, request_id = service_smoke._open_json(opener, Request('http://gateway:8080/api/products'))
        self.assertEqual(payload, {})
        self.assertEqual(request_id, 'a' * 32)
        self.assertEqual(opener.calls, 2)
        waited.assert_called_once_with(1)

        permanent = Opener([URLError(socket.gaierror(socket.EAI_NONAME, 'not found'))])
        with self.assertRaises(URLError):
            service_smoke._open_json(permanent, Request('http://gateway:8080/api/products'))
        self.assertEqual(permanent.calls, 1)

        temporary_server = Opener([HTTPError('http://gateway/api/products', 500, 'temporary', {}, None), Reply(b'{}')])
        with patch.object(service_smoke.time, 'sleep') as waited:
            payload, _request_id = service_smoke._open_json(
                temporary_server, Request('http://gateway:8080/api/products'))
        self.assertEqual(payload, {})
        self.assertEqual(temporary_server.calls, 2)
        waited.assert_called_once_with(2)

        permanent_server = Opener([HTTPError('http://gateway/api/products', 400, 'bad request', {}, None)])
        with self.assertRaises(HTTPError):
            service_smoke._open_json(permanent_server, Request('http://gateway:8080/api/products'))
        self.assertEqual(permanent_server.calls, 1)

    def test_staged_start_builds_then_warms_the_model_before_the_full_stack(self):
        compose = ['docker', 'compose', '-f', 'service.yml']
        env = {'COMPOSE_PROJECT_NAME': 'isolated'}
        calls = []
        with patch.object(SERVICE, 'run', side_effect=lambda args, env=None: calls.append((args, env))):
            SERVICE.start_service(compose, env)
        self.assertEqual([
            [*compose, 'stop'],
            [*compose, 'create', '--build'],
            [*compose, 'up', '-d', '--no-build', '--force-recreate', '--wait', '--wait-timeout', '180',
             'postgres', 'ops', 'ollama'],
            [*compose, 'exec', '-T', 'ollama', 'ollama', 'pull', SERVICE.LOCAL_MODEL],
            [*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_model_warmup'],
            [*compose, 'up', '-d', '--no-build', '--wait', '--wait-timeout', '240'],
            [*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_worker_release'],
        ], [args for args, _env in calls])
        self.assertTrue(all(call_env is env for _args, call_env in calls))

    def test_up_and_restart_validate_the_target_before_stopping(self):
        for command in ('up', 'restart'):
            order = []
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(SERVICE, 'STATE', Path(tmp)), \
                    patch.object(SERVICE, 'compose_base', return_value=['docker', 'compose']), \
                    patch.object(SERVICE, 'prepare_target', side_effect=lambda env: order.append('prepare')), \
                    patch.object(SERVICE, 'start_service', side_effect=lambda compose, env: order.append('start')), \
                    patch.object(SERVICE, 'run'), patch.object(SERVICE, 'run_ml_smoke'), \
                    patch.object(SERVICE.sys, 'argv', ['service.py', command]):
                SERVICE.main()
            self.assertEqual(['prepare', 'start'], order)

    def test_restart_refuses_a_changed_target_before_stopping_the_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'vulnshop').mkdir()
            with patch.object(SERVICE, 'STATE', state), \
                    patch.object(SERVICE, 'compose_base', return_value=['docker', 'compose']), \
                    patch.object(SERVICE.subprocess, 'check_output', return_value='wrong-revision\n'), \
                    patch.object(SERVICE, 'start_service') as start, \
                    patch.object(SERVICE.sys, 'argv', ['service.py', 'restart']):
                with self.assertRaisesRegex(SystemExit, 'VulnShop revision must be'):
                    SERVICE.main()
        start.assert_not_called()

    def test_reload_ops_recreates_its_shared_ollama_network_and_warms_it(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'settings.json').write_text(json.dumps({
                'admin_password': 'p' * 24, 'log_key': 'k' * 64,
            }), encoding='utf-8')
            with patch.object(SERVICE, 'STATE', state), \
                    patch.object(SERVICE, 'compose_base', return_value=['docker', 'compose']), \
                    patch.object(SERVICE, 'run', side_effect=lambda args, env=None: calls.append(args)), \
                    patch.object(SERVICE.sys, 'argv', ['service.py', 'reload-ops']):
                SERVICE.main()
        self.assertIn('--force-recreate', calls[0])
        self.assertEqual(['ops', 'ollama'], calls[0][-2:])
        self.assertEqual('ap_eye.tests.run_service_model_warmup', calls[1][-1])
        prefix = calls[0][:calls[0].index('up')]
        self.assertEqual([*prefix, 'up', '-d', '--no-build', '--wait', '--wait-timeout', '240'], calls[2])
        self.assertEqual('ap_eye.tests.run_service_worker_release', calls[3][-1])

    def test_ownership_string_is_compact_valid_json_the_ops_loader_accepts(self):
        from ap_eye.screening.ownership import Ownership
        text = SERVICE.gateway_ownership()
        self.assertNotIn('\n', text)
        self.assertEqual(json.loads(OWNERSHIP_FILE.read_text(encoding='utf-8')), json.loads(text))
        Ownership(json.loads(text))

    def test_bad_configs_raise_fixed_messages_that_never_echo_the_content(self):
        secret = 'SECRET-POINTER-VALUE'
        cases = ['not json ' + secret, json.dumps([secret]), json.dumps({'extra': secret}),
                 json.dumps({'owners': {'GET /a': {'owner': secret}}}),
                 json.dumps({'owners': {'GET /a': {'owner': '/x', 'bogus': secret}}}),
                 json.dumps({'owners': {'a-no-method': {'owner': '/x'}}}),
                 json.dumps({'owners': {'GET /a': {'owner': '/' + 'x' * SERVICE.OWNERSHIP_LIMIT}}})]
        for case in cases:
            with self.subTest(case=case[:40]), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'o.json'
                path.write_text(case, encoding='utf-8')
                with self.assertRaises(ValueError) as caught:
                    SERVICE.gateway_ownership(path)
                self.assertNotIn(secret, str(caught.exception))
        with self.assertRaises(ValueError):
            SERVICE.gateway_ownership(Path('no-such-file.json'))

    def test_settings_pass_the_ownership_string_without_printing_it(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(SERVICE, 'STATE', Path(tmp)), \
                patch('builtins.print') as printed:
            env = SERVICE.settings()
        self.assertEqual(SERVICE.gateway_ownership(), env['AP_EYE_SERVICE_GATEWAY_OWNERSHIP'])
        printed.assert_not_called()

    def test_host_ports_default_override_and_reject_bad_values_without_echo(self):
        self.assertEqual({'gateway': 58083, 'web': 58084}, SERVICE.host_ports({}))
        self.assertEqual({'gateway': 58283, 'web': 58284},
                         SERVICE.host_ports({'AP_EYE_SERVICE_GATEWAY_PORT': '58283', 'AP_EYE_SERVICE_WEB_PORT': ' 58284 '}))
        for env in ({'AP_EYE_SERVICE_GATEWAY_PORT': 'secret-x'}, {'AP_EYE_SERVICE_WEB_PORT': '70000'},
                    {'AP_EYE_SERVICE_WEB_PORT': '80'}, {'AP_EYE_SERVICE_GATEWAY_PORT': '58084'},
                    {'AP_EYE_SERVICE_GATEWAY_PORT': '60000', 'AP_EYE_SERVICE_WEB_PORT': '60000'}):
            with self.subTest(env=env), self.assertRaises(ValueError) as caught:
                SERVICE.host_ports(env)
            self.assertNotIn('secret-x', str(caught.exception))

    def test_settings_export_selected_ports_and_up_prints_them_without_credentials(self):
        over = {'AP_EYE_SERVICE_GATEWAY_PORT': '58283', 'AP_EYE_SERVICE_WEB_PORT': '58284'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(SERVICE, 'STATE', Path(tmp)),                 patch.dict(os.environ, over), patch.object(SERVICE, 'run'), patch.object(SERVICE, 'prepare_frontend'),                 patch.object(SERVICE, 'compose_base', return_value=['docker']),                 patch.object(SERVICE.subprocess, 'check_output', return_value=TARGET_REV_STUB),                 patch.object(SERVICE.sys, 'argv', ['service.py', 'up']), patch('builtins.print') as printed:
            env = SERVICE.settings()
            SERVICE.main()
            printed_text = ' '.join(str(a) for call in printed.call_args_list for a in call.args)
        self.assertEqual(('58283', '58284'), (env['AP_EYE_SERVICE_GATEWAY_PORT'], env['AP_EYE_SERVICE_WEB_PORT']))
        self.assertIn('http://127.0.0.1:58283', printed_text)
        self.assertIn('http://127.0.0.1:58284', printed_text)
        self.assertNotIn(env['AP_EYE_SERVICE_ADMIN_PASSWORD'], printed_text)
        self.assertNotIn(env['AP_EYE_SERVICE_LOG_KEY'], printed_text)

    def run_command(self, command):
        calls = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(SERVICE, 'STATE', Path(tmp)), \
                patch.object(SERVICE, 'run', side_effect=lambda args, env=None: calls.append(args)), \
                patch.object(SERVICE.sys, 'argv', ['service.py', command]):
            SERVICE.main()
        return [call[call.index('exec') + 4:] if 'exec' in call else call[-3:] for call in calls]

    def test_verify_runs_the_existing_smoke_then_the_ml_smoke_and_verify_ml_only_the_latter(self):
        modules = [call[-1] for call in self.run_command('verify') if call and call[-1].startswith('ap_eye')]
        self.assertEqual(['ap_eye.tests.run_service_smoke', 'ap_eye.tests.run_service_ml_smoke'], modules)
        only = [call[-1] for call in self.run_command('verify-ml') if call and call[-1].startswith('ap_eye')]
        self.assertEqual(['ap_eye.tests.run_service_ml_smoke'], only)


    def test_compose_base_prefers_the_plugin_else_standalone_else_plugin_default(self):
        ok, bad = subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)
        with patch.object(SERVICE.subprocess, 'run', return_value=ok),                 patch.object(SERVICE.shutil, 'which', return_value='C:/x/docker-compose.exe'):
            self.assertEqual(['docker', 'compose'], SERVICE.compose_base())
        with patch.object(SERVICE.subprocess, 'run', return_value=bad),                 patch.object(SERVICE.shutil, 'which', return_value='C:/x/docker-compose.exe'):
            self.assertEqual(['C:/x/docker-compose.exe'], SERVICE.compose_base())
        with patch.object(SERVICE.subprocess, 'run', side_effect=OSError), patch.object(SERVICE.shutil, 'which', return_value=None):
            self.assertEqual(['docker', 'compose'], SERVICE.compose_base())

    def test_every_command_uses_the_selected_compose_prefix(self):
        for command in ('up', 'stop', 'restart', 'verify', 'verify-ml'):
            calls = []
            with tempfile.TemporaryDirectory() as tmp, patch.object(SERVICE, 'STATE', Path(tmp)), \
                    patch.object(SERVICE, 'compose_base', return_value=['docker-compose']), \
                    patch.object(SERVICE, 'run', side_effect=lambda args, env=None: calls.append(args)), \
                    patch.object(SERVICE, 'prepare_frontend'), \
                    patch.object(SERVICE.subprocess, 'check_output', return_value=TARGET_REV_STUB), \
                    patch.object(SERVICE.sys, 'argv', ['service.py', command]):
                SERVICE.main()
            compose_calls = [c for c in calls if c[0] != 'git']
            self.assertTrue(compose_calls, command)
            self.assertTrue(all(c[0] == 'docker-compose' for c in compose_calls), command)


def dockerignore_includes(rules, path):
    """Minimal .dockerignore evaluation: last matching rule wins, '!' re-includes, '*' stays in one segment, '**' spans."""
    def regex(pattern):
        out, i = '', 0
        while i < len(pattern):
            if pattern.startswith('**/', i):
                out, i = out + '(?:.*/)?', i + 3
            elif pattern.startswith('**', i):
                out, i = out + '.*', i + 2
            elif pattern[i] == '*':
                out, i = out + '[^/]*', i + 1
            else:
                out, i = out + re.escape(pattern[i]), i + 1
        return re.compile(out.rstrip('/') + '(?:/.*)?$')
    included = True
    for rule in rules:
        negate = rule.startswith('!')
        if regex(rule[1:] if negate else rule).match(path):
            included = negate
    return included


class OpsBuildContextTests(unittest.TestCase):
    """Dockerfile.ops builds from src/ with its own .dockerignore; every module the launcher execs in ops must be in it."""

    def rules(self):
        lines = (SRC / 'Dockerfile.ops.dockerignore').read_text(encoding='utf-8').splitlines()
        return [line.strip() for line in lines if line.strip() and not line.startswith('#')]

    def test_matcher_sanity(self):
        rules = self.rules()
        self.assertFalse(dockerignore_includes(rules, 'ap_eye/tests/test_service_request_evidence.py'))
        self.assertFalse(dockerignore_includes(rules, 'ap_eye/gateway/__pycache__/x.pyc'))
        self.assertTrue(dockerignore_includes(rules, 'ap_eye/ops.py'))

    def test_every_module_the_launcher_runs_in_ops_is_in_the_build_context(self):
        modules = set(re.findall(r"'-m', '(ap_eye\.[\w.]+)'", SERVICE_SCRIPT.read_text(encoding='utf-8')))
        self.assertIn('ap_eye.tests.run_service_ml_smoke', modules)
        self.assertIn('ap_eye.tests.run_service_model_warmup', modules)
        self.assertIn('ap_eye.tests.run_service_worker_release', modules)
        self.assertIn('ap_eye.tests.run_service_smoke', modules)
        for module in modules:
            path = module.replace('.', '/') + '.py'
            self.assertTrue((SRC / path).is_file(), path)
            self.assertTrue(dockerignore_includes(self.rules(), path), f'{path} is excluded by Dockerfile.ops.dockerignore')

    def test_service_smoke_imports_stay_in_the_build_context(self):
        for name in ('run_service_smoke', 'run_service_reputation', 'run_service_ml_smoke', 'run_demo_smoke'):
            self.assertTrue(dockerignore_includes(self.rules(), f'ap_eye/tests/{name}.py'), name)

    def test_demo_compose_builds_ops_from_src_with_this_dockerignore(self):
        compose = (SRC / 'docker-compose.demo.yml').read_text(encoding='utf-8')
        self.assertIn('dockerfile: Dockerfile.ops', compose)
        self.assertTrue((SRC / 'Dockerfile.ops.dockerignore').is_file())


class EnvironmentIsolationTests(unittest.TestCase):
    """The request-mode test modules must give AP_EYE_ML_MODE back from tearDownModule itself (pytest skips module cleanups)."""

    def test_each_module_restores_the_previous_value_or_absence(self):
        from ap_eye.tests import (test_live_analysis_ml, test_live_analysis_routing, test_ml_request_review_fixes,
                                  test_ml_request_unit)
        for module in (test_live_analysis_ml, test_live_analysis_routing, test_ml_request_review_fixes, test_ml_request_unit):
            for before in (None, 'window'):
                with self.subTest(module=module.__name__, before=before), patch.dict(os.environ):
                    os.environ.pop('AP_EYE_ML_MODE', None)
                    if before is not None:
                        os.environ['AP_EYE_ML_MODE'] = before
                    module.setUpModule()
                    self.assertEqual('request', os.environ['AP_EYE_ML_MODE'])
                    module.tearDownModule()
                    self.assertEqual(before, os.environ.get('AP_EYE_ML_MODE'))


class ModelWarmupTests(unittest.TestCase):
    CONFIG = {'backend': 'ollama', 'model': 'qwen3:1.7b', 'endpoint': 'http://127.0.0.1:11434',
              'timeout_seconds': 300}

    def test_warmup_uses_the_production_16k_tool_selection_contract(self):
        class Backend:
            def select_tool(self, tool):
                self.tool = tool
                return {'tool_calls': [{'function': {'name': 'read_session', 'arguments': {}}}]}

        backend = Backend()
        result = model_warmup.warm(self.CONFIG, backend)
        self.assertEqual(16384, result['context_tokens'])
        self.assertEqual('read_session', result['tool'])
        self.assertEqual('read_session', backend.tool['function']['name'])
        self.assertEqual({'type': 'object', 'properties': {}, 'additionalProperties': False},
                         backend.tool['function']['parameters'])

    def test_warmup_rejects_a_model_that_does_not_call_the_tool(self):
        class NoCall:
            def select_tool(self, _tool):
                return {'content': 'done'}

        with self.assertRaisesRegex(RuntimeError, 'read_session exactly once'):
            model_warmup.warm(self.CONFIG, NoCall())

    def test_warmup_and_worker_release_are_separate_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = Path(tmp) / 'ready'
            with patch.dict(os.environ, {'AP_EYE_STAGE2_WORKER_GATE': str(gate)}), \
                    patch.object(model_warmup, 'warm', return_value={'status': 'ok'}), \
                    patch('builtins.print'):
                model_warmup.main()
                self.assertFalse(gate.exists())
                result = worker_release.release()
            self.assertEqual('released', result['gate'])
            self.assertEqual('ready\n', gate.read_text(encoding='utf-8'))

    def test_stage2_worker_waits_for_the_warmup_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = Path(tmp) / 'ready'
            stopped = threading.Event()
            called = threading.Event()

            def worker(_dsn, _stopped, **kwargs):
                self.assertEqual('observed', kwargs['environment'])
                called.set()

            thread = threading.Thread(target=ops_server._run_stage2_after_gate,
                                      args=(worker, 'dsn', stopped, gate),
                                      kwargs={'environment': 'observed'})
            thread.start()
            self.assertFalse(called.wait(0.2))
            gate.write_text('ok', encoding='utf-8')
            self.assertTrue(called.wait(1))
            thread.join(timeout=1)
            self.assertFalse(thread.is_alive())


class SmokeHelperTests(unittest.TestCase):
    def journal(self, **over):
        run_id = 'c' * 32
        value = {'version': smoke.JOURNAL_VERSION, 'run_id': run_id, 'model_id': 'f' * 32,
                 'fixture_name': f'{smoke.FIXTURE_NAME} [{run_id}]',
                 'previous_model_id': 'a' * 32, 'previous_revision': 'd' * 32,
                 'activation_revision': 'e' * 32,
                 'source_name': SOURCE, 'started_at': '2026-12-17T00:00:00+00:00'}
        return {**value, **over}

    def test_fresh_bundle_upload_has_a_cold_start_timeout(self):
        self.assertGreaterEqual(smoke.REQUEST_TIMEOUT_SECONDS, 60)

    def test_ml_smoke_retries_only_temporary_docker_dns(self):
        class Reply(io.BytesIO):
            headers = {'X-AP-EYE-Request-ID': 'b' * 32}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        class Opener:
            def __init__(self, replies):
                self.replies = iter(replies)
                self.calls = 0

            def open(self, *_args, **_kwargs):
                self.calls += 1
                reply = next(self.replies)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        temporary = URLError(socket.gaierror(socket.EAI_AGAIN, 'temporary failure'))
        opener = Opener([temporary, Reply(b'{}')])
        with patch.object(smoke.time, 'sleep') as waited:
            payload, headers = smoke._open_json(opener, Request('http://gateway:8080/api/users/1'))
        self.assertEqual(payload, {})
        self.assertEqual(headers['X-AP-EYE-Request-ID'], 'b' * 32)
        self.assertEqual(opener.calls, 2)
        waited.assert_called_once_with(1)

        permanent = Opener([URLError(socket.gaierror(socket.EAI_NONAME, 'not found'))])
        with self.assertRaises(URLError):
            smoke._open_json(permanent, Request('http://gateway:8080/api/users/1'))
        self.assertEqual(permanent.calls, 1)

    def test_ml_smoke_refuses_a_concurrent_run_before_model_mutation(self):
        class Result:
            def fetchone(self):
                return {'locked': False}

        class Connection:
            def __init__(self):
                self.calls = []

            def execute(self, sql, params):
                self.calls.append((sql, params))
                return Result()

        conn = Connection()
        with self.assertRaisesRegex(RuntimeError, 'still running'):
            smoke.acquire_run_lock(conn)
        self.assertEqual((smoke.RUN_LOCK,), conn.calls[0][1])

    def test_ml_smoke_recovers_only_the_journal_model_and_previous_selection(self):
        journal = self.journal()
        calls = []

        def call(_base, path, body=None, method=None):
            calls.append((path, body, method))
            if path.endswith('?limit=1'):
                return {'active_model_id': journal['model_id'], 'active_revision': 'e' * 32}, {}
            return {}, {}

        conn = object()
        with patch.object(smoke, 'read_journal', return_value=journal), \
                patch.object(smoke, 'journal_model_exists', return_value=True), \
                patch.object(smoke, 'clear_journal') as cleared:
            smoke.recover_interrupted_run(call, conn, SOURCE)
        self.assertIn((f"/api/analyzers/ml-models/{journal['previous_model_id']}/activate",
                       {'active_revision': 'e' * 32}, None), calls)
        self.assertIn((f"/api/analyzers/ml-models/{journal['model_id']}", None, 'DELETE'), calls)
        cleared.assert_called_once_with(conn, journal['run_id'])

    def test_ml_smoke_recovery_preserves_a_newer_external_selection(self):
        journal = self.journal()
        external = 'b' * 32
        calls = []

        def call(_base, path, body=None, method=None):
            calls.append((path, body, method))
            if path.endswith('?limit=1'):
                return {'active_model_id': external, 'active_revision': 'e' * 32}, {}
            return {}, {}

        conn = object()
        with patch.object(smoke, 'read_journal', return_value=journal), \
                patch.object(smoke, 'journal_model_exists', return_value=True), \
                patch.object(smoke, 'clear_journal') as cleared:
            smoke.recover_interrupted_run(call, conn, SOURCE)
        self.assertEqual([
            ('/api/analyzers/ml-models?limit=1', None, None),
            (f"/api/analyzers/ml-models/{journal['model_id']}", None, 'DELETE'),
        ], calls)
        cleared.assert_called_once_with(conn, journal['run_id'])

    def test_ml_smoke_recovery_does_not_overwrite_a_reselected_fixture(self):
        journal = self.journal()
        calls = []

        def call(_base, path, body=None, method=None):
            calls.append((path, body, method))
            if path.endswith('?limit=1'):
                return {'active_model_id': journal['model_id'], 'active_revision': 'b' * 32}, {}
            return {}, {}

        with patch.object(smoke, 'read_journal', return_value=journal), \
                patch.object(smoke, 'journal_model_exists', return_value=True), \
                patch.object(smoke, 'clear_journal') as cleared:
            with self.assertRaisesRegex(RuntimeError, 'recovery failed'):
                smoke.recover_interrupted_run(call, object(), SOURCE)
        self.assertEqual([('/api/analyzers/ml-models?limit=1', None, None)], calls)
        cleared.assert_not_called()

    def test_ml_smoke_recovery_retains_journal_when_cleanup_fails(self):
        journal = self.journal()
        calls = []

        def call(_base, path, body=None, method=None):
            calls.append((path, body, method))
            if path.endswith('?limit=1'):
                return {'active_model_id': journal['model_id'], 'active_revision': 'e' * 32}, {}
            if path.endswith('/activate'):
                raise ValueError('restore failed')
            if method == 'DELETE':
                raise ValueError('fixture remains active')
            return {}, {}

        with patch.object(smoke, 'read_journal', return_value=journal), \
                patch.object(smoke, 'journal_model_exists', return_value=True), \
                patch.object(smoke, 'clear_journal') as cleared:
            with self.assertRaisesRegex(RuntimeError, 'recovery failed'):
                smoke.recover_interrupted_run(call, object(), SOURCE)
        self.assertIn((f"/api/analyzers/ml-models/{journal['model_id']}", None, 'DELETE'), calls)
        cleared.assert_not_called()

    def test_ml_smoke_journal_requires_exact_run_owned_model_identity(self):
        journal = self.journal()

        class Result:
            def fetchone(self):
                return {'exists': 1}

        class Connection:
            def __init__(self):
                self.call = None

            def execute(self, sql, params):
                self.call = (sql, params)
                return Result()

        conn = Connection()
        self.assertTrue(smoke.journal_model_exists(conn, journal))
        self.assertIn("payload->>'name'=%s", conn.call[0])
        self.assertEqual((journal['model_id'], SOURCE, journal['fixture_name']), conn.call[1])
        self.assertIsNone(smoke._validate_journal({**journal, 'activation_revision': None}, SOURCE)
                          ['activation_revision'])
        with self.assertRaisesRegex(RuntimeError, 'journal is invalid'):
            smoke._validate_journal({**journal, 'fixture_name': smoke.FIXTURE_NAME}, SOURCE)

    def test_ml_smoke_records_the_exact_activation_revision(self):
        class Result:
            rowcount = 1

        class Connection:
            def __init__(self):
                self.call = None
                self.commits = 0

            def execute(self, sql, params):
                self.call = (sql, params)
                return Result()

            def commit(self):
                self.commits += 1

        journal = self.journal()
        conn = Connection()
        smoke.mark_journal_activated(conn, journal['run_id'], journal['model_id'], journal['activation_revision'])
        self.assertIn("payload->>'activation_revision' IS NULL", conn.call[0])
        self.assertEqual((smoke.JOURNAL_ID, smoke.JOURNAL_KIND, journal['run_id'], journal['model_id']),
                         conn.call[1][1:])
        self.assertEqual(1, conn.commits)

    def test_ml_smoke_commits_each_recovery_journal_boundary(self):
        class Result:
            rowcount = 1

        class Connection:
            def __init__(self):
                self.calls = []
                self.commits = 0

            def execute(self, sql, params):
                self.calls.append((sql, params))
                return Result()

            def commit(self):
                self.commits += 1

        journal = self.journal()
        conn = Connection()
        smoke.write_journal(conn, journal, SOURCE)
        self.assertEqual(1, conn.commits)
        smoke.mark_journal_activated(
            conn, journal['run_id'], journal['model_id'], journal['activation_revision'])
        self.assertEqual(2, conn.commits)
        smoke.clear_journal(conn, journal['run_id'])
        self.assertEqual(3, conn.commits)

    def test_ml_smoke_cleanup_still_deletes_after_restore_failure(self):
        calls = []

        def call(_base, path, body=None, method=None):
            calls.append((path, body, method))
            if path.endswith('?limit=1'):
                return {'active_model_id': 'fixture', 'active_revision': 'r1'}, {}
            if path.endswith('/real/activate'):
                raise ValueError('restore failed')
            return {}, {}

        errors, active_after = smoke.cleanup_fixture(call, 'fixture', 'real', 'r1')
        self.assertEqual(1, len(errors))
        self.assertEqual('restore failed', str(errors[0]))
        self.assertEqual('fixture', active_after)
        self.assertIn(('/api/analyzers/ml-models/fixture', None, 'DELETE'), calls)

    def test_ml_smoke_cleanup_retries_only_server_errors(self):
        replies = iter((HTTPError('http://ops', 500, 'temporary', {}, None), ({}, {})))

        def call(*_args, **_kwargs):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        with patch.object(smoke.time, 'sleep') as waited:
            self.assertEqual(({}, {}), smoke._cleanup_call(call, smoke.OPS, '/state'))
        waited.assert_called_once_with(1)

    @classmethod
    def setUpClass(cls):
        cls.data = smoke.fixture_bundle_bytes()

    def test_fixture_is_a_real_activatable_owner_aware_request_bundle(self):
        from ap_eye.analyzers.ml_bundle import load_bundle_bytes
        from ap_eye.analyzers.ml_request_scoring import activation_problem
        bundle = load_bundle_bytes(self.data, detector_name='iforest')
        self.assertIsNone(activation_problem(bundle))
        self.assertEqual((smoke.API_ID, 'request'), (bundle.api_id, bundle.unit))

    def test_fixture_scores_a_live_shaped_request_with_known_ownership(self):
        from ap_eye.analyzers.ml_bundle import load_bundle_bytes
        from ap_eye.analyzers.ml_request_scoring import score_requests
        bundle = load_bundle_bytes(self.data, detector_name='iforest')
        item = smoke.fixture_projections()[0]
        result = score_requests(bundle, [item])
        self.assertEqual(('ok', 1, 1), (result['status'], result['request_count'], result['scored_count']))
        self.assertEqual(1, result['coverage']['owner_known'])

    def payload(self, **over):
        import hashlib
        request_id = 'a' * 32
        ml = {'status': 'ok', 'unit': 'request', 'request_count': 1, 'scored_count': 1, 'anomalous': False, 'score': -0.1,
              'threshold': 0.2, 'requests': [{'request_key': smoke.request_key(request_id), 'status': 'ok'}],
              'coverage': {'owner_known': 1, 'owner_other': 0, 'owner_unknown': 0},
              'detail': {'model_id': 'm1', 'model_source': 'uploaded', 'model_name': 'n', 'bundle_sha256': 'f' * 64}}
        payload = {'environment': 'test', 'source_name': SOURCE, 'anchor_request_id': request_id, 'ml_mode': 'request',
                   'rule_result': {'status': 'ok', 'alert': False}, 'routing': {'state': 'no_signal', 'reason': 'both_clear'},
                   'ml_result': ml, 'request_coverage': {'evaluated_requests': 1}}
        return {**payload, **over}, request_id

    def check(self, payload, request_id, **kw):
        return smoke.check_analysis(payload, request_id=request_id, model_id='m1', bundle_sha256='f' * 64, source=SOURCE, **kw)

    def scoped(self, source_id='local:63869abc'):
        """Payload shaped like live auto-ingest: source_id present, key namespaced by it."""
        payload, rid = self.payload()
        ml = {**payload['ml_result'], 'requests': [{'request_key': smoke.request_key(rid, source_id), 'status': 'ok'}]}
        return {**payload, 'source_id': source_id, 'ml_result': ml}, rid

    def test_request_key_matches_the_real_auto_ingest_formula(self):
        import hashlib
        from ap_eye.analyzers.ml_request_adapter import _hash
        rid, sid = 'a' * 32, 'local:63869abc'
        base = _hash('rid:' + rid)
        self.assertEqual(base, smoke.request_key(rid))
        self.assertEqual(hashlib.sha256((sid + '\0' + base).encode()).hexdigest()[:32], smoke.request_key(rid, sid))
        self.assertNotEqual(base, smoke.request_key(rid, sid))
        src = (Path(smoke.__file__).parents[1] / 'ops' / 'auto_ingest.py').read_text(encoding='utf-8')
        self.assertIn(r"""hashlib.sha256((file_source_id + '\0' + item['request_key']).encode()).hexdigest()[:32]""", src)

    def test_check_analysis_uses_the_payload_source_id_for_the_live_key(self):
        payload, rid = self.scoped()
        self.assertEqual(smoke.request_key(rid, 'local:63869abc'), self.check(payload, rid)['request_key'])
        raw = {**payload, 'ml_result': {**payload['ml_result'], 'requests': [{'request_key': smoke.request_key(rid), 'status': 'ok'}]}}
        with self.assertRaises(AssertionError):  # the old raw-key expectation must fail on a live payload
            self.check(raw, rid)

    def test_unscoped_payload_needs_explicit_allowance(self):
        payload, rid = self.payload()
        with self.assertRaises(AssertionError):
            self.check(payload, rid)
        self.assertEqual(smoke.request_key(rid), self.check(payload, rid, allow_unscoped=True)['request_key'])

    def test_upload_uses_raw_key_only_in_direct_import_harness(self):
        payload, rid = self.payload(source_id='upload:' + 'a' * 64)
        self.assertEqual(smoke.request_key(rid), self.check(payload, rid, allow_unscoped=True)['request_key'])
        with self.assertRaises(AssertionError):
            self.check(payload, rid)
        with self.assertRaises(AssertionError):
            self.check({**payload, 'source_id': 'local:63869abc'}, rid, allow_unscoped=True)

    def test_check_analysis_accepts_a_scored_clear_window_and_reports_the_evidence(self):
        payload, request_id = self.scoped()
        report = self.check(payload, request_id)
        self.assertEqual(('m1', -0.1, 0.2), (report['model_id'], report['score'], report['threshold']))

    def test_check_analysis_rejects_every_way_the_chain_can_silently_not_score(self):
        payload, rid = self.payload()
        broken = {
            'window mode': {'ml_mode': 'window'}, 'other scope': {'environment': 'observed'},
            'wrong anchor': {'anchor_request_id': 'b' * 32}, 'rule hit': {'rule_result': {'alert': True}},
            'held': {'ml_result': {**payload['ml_result'], 'status': 'unavailable'}},
            'other model': {'ml_result': {**payload['ml_result'], 'detail': {**payload['ml_result']['detail'], 'model_id': 'x'}}},
            'owner unknown': {'ml_result': {**payload['ml_result'], 'coverage': {'owner_known': 0, 'owner_other': 0, 'owner_unknown': 1}}},
            'nan score': {'ml_result': {**payload['ml_result'], 'score': float('nan')}},
        }
        for name, over in broken.items():
            with self.subTest(name), self.assertRaises(AssertionError):
                self.check({**payload, **over}, rid)

    def test_log_record_check_requires_same_id_evidence_and_no_raw_values(self):
        record = {'request_id': 'a' * 32, 'evidence': {'schema': 'ap-eye.request-evidence/1', 'owners': {'status': 'ok'}}}
        smoke.check_log_record(record, 'a' * 32, forbidden=('password123',))
        for bad in ({**record, 'request_id': 'b' * 32}, {**record, 'evidence': {}},
                    {**record, 'evidence': {**record['evidence'], 'owners': {'status': 'not_configured'}}},
                    {**record, 'leak': 'password123'}):
            with self.assertRaises(AssertionError):
                smoke.check_log_record(bad, 'a' * 32, forbidden=('password123',))
        self.assertEqual('a' * 32, smoke.find_log_line(['junk', json.dumps(record)], 'a' * 32)['request_id'])
        self.assertIsNone(smoke.find_log_line(['junk'], 'a' * 32))

    def test_smoke_only_runs_against_the_isolated_service(self):
        text = Path(smoke.__file__).read_text(encoding='utf-8')
        self.assertIn("== 'ap_eye_demo_test'", text)
        self.assertIn("AP_EYE_ML_MODE') == 'request'", text)
        self.assertNotIn('AP_EYE_ML_MODE=', json.dumps(os.environ.get('AP_EYE_ML_MODE')))  # importing sets nothing


STUB = """events {}
http {
    default_type application/json;
    access_log off;
    server {
        listen 127.0.0.1:9000;
        location = /api/auth/login { return 200 '{"token":"STUBTOKEN-abc","user":{"id":7,"email":"owner@example.com"}}'; }
        location /api/users/ { return 200 '{"user":{"id":7,"email":"owner@example.com"}}'; }
    }
}
"""


@unittest.skipUnless(docker_ready(), 'set AP_EYE_RUN_NGINX_PROBE=1 with a running Docker daemon and the nginx image to run')
class AssembledGatewayChainTests(unittest.TestCase):
    """Real compose-assembled gateway -> storage -> service rule clear -> fixture request score -> persisted read-back."""
    PASSWORD = 'plain-login-password-123'

    @classmethod
    def docker(cls, *args, check=False):
        done = subprocess.run([cls.exe, *args], capture_output=True, text=True, timeout=120)
        if check and done.returncode:
            raise AssertionError(done.stderr)
        return done.stdout + done.stderr

    @classmethod
    def curl(cls, *args):
        out = cls.docker('exec', cls.name, 'curl', '-s', '-i', '-m', '10', *args).replace('\r\n', '\n')
        head = out.split('\n\n')[0]
        return {line.split(': ', 1)[0].lower(): line.split(': ', 1)[1] for line in head.splitlines()[1:] if ': ' in line}, out

    @classmethod
    def setUpClass(cls):
        cls.exe = docker_exe()
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        (base / 'logs').mkdir()
        (base / 'stub.conf').write_text(STUB, encoding='utf-8', newline='\n')
        done = compose_config()
        if done.returncode:
            raise unittest.SkipTest('compose config unavailable: ' + done.stderr[-200:])
        gateway = json.loads(done.stdout)['services']['gateway']
        cls.name = 'apeye-svc-evidence-' + uuid.uuid4().hex[:12]
        args = ['run', '-d', '--name', cls.name, '--label', 'apeye.owner=service-evidence-test',
                '--add-host', 'reputation:127.0.0.1']  # unreachable lookup service: outage must not block requests
        env = {**gateway['environment'], 'AP_EYE_UPSTREAM': '127.0.0.1:9000', 'AP_EYE_LOG_KEY': 'chain-test-key-0123456789abcdef'}
        for key, value in env.items():
            args += ['-e', f"{key}={value.replace('$$', '$')}"]
        for item in gateway['volumes']:
            if item['target'] == '/var/log/ap_eye':
                args += ['-v', f"{(base / 'logs').as_posix()}:/var/log/ap_eye"]
            else:
                args += ['-v', f"{Path(item['source']).as_posix()}:{item['target']}:ro"]
        cls.docker(*args, NGINX_IMAGE, check=True)
        cls.docker('run', '-d', '--name', cls.name + '-stub', '--label', 'apeye.owner=service-evidence-test',
                   '--network', f'container:{cls.name}', '-v', f"{(base / 'stub.conf').as_posix()}:/etc/nginx/nginx.conf:ro",
                   NGINX_IMAGE, check=True)
        for _ in range(40):
            if cls.curl('http://127.0.0.1:8080/api/users/7')[1].startswith('HTTP/1.1 200'):
                break
            time.sleep(0.5)
        else:
            raise AssertionError('gateway did not start: ' + cls.docker('logs', cls.name))
        (base / 'logs' / 'access.log').write_text('', encoding='utf-8')
        cls.request_id = uuid.uuid4().hex
        login_headers, login_out = cls.curl('-X', 'POST', '-H', 'Content-Type: application/json', '-d',
                                            json.dumps({'username': 'john_doe', 'password': cls.PASSWORD}),
                                            'http://127.0.0.1:8080/api/auth/login')
        cls.token = 'STUBTOKEN-abc'
        cls.read_headers, _ = cls.curl('-H', 'Authorization: Bearer ' + cls.token, '-H', 'X-Request-ID: ' + cls.request_id,
                                       'http://127.0.0.1:8080/api/users/7')
        time.sleep(1)
        cls.raw_log = (base / 'logs' / 'access.log').read_text(encoding='utf-8')
        cls.container_output = cls.docker('logs', cls.name)

    @classmethod
    def tearDownClass(cls):
        cls.docker('rm', '-f', cls.name + '-stub')  # only the containers this class created (unique name + label)
        cls.docker('rm', '-f', cls.name)
        cls.tmp.cleanup()

    def test_one_id_on_both_headers_and_in_the_log_line_and_no_raw_secrets_logged(self):
        self.assertEqual(self.request_id, self.read_headers.get('x-request-id'))
        self.assertEqual(self.request_id, self.read_headers.get('x-ap-eye-request-id'))
        self.assertEqual(1, [name for name in self.read_headers].count('x-request-id'))
        record = smoke.find_log_line(self.raw_log.splitlines(), self.request_id)
        self.assertIsNotNone(record)
        smoke.check_log_record(record, self.request_id, forbidden=(self.PASSWORD, self.token, 'owner@example.com'))
        self.assertEqual('unavailable', record['client']['reputation']['status'])  # reputation include is active
        self.assertNotIn(self.PASSWORD, self.raw_log + self.container_output)

    def test_nginx_generated_id_keeps_the_old_header_compatible(self):
        headers, _ = self.curl('http://127.0.0.1:8080/api/users/7')
        self.assertRegex(headers['x-ap-eye-request-id'], r'^[0-9a-f]{32}$')
        self.assertEqual(headers['x-ap-eye-request-id'], headers['x-request-id'])


try:
    from ap_eye.inventory.store import connect
    from ap_eye.ops import auth
    from ap_eye.ops.server import create_app
    from ap_eye.tests import test_ops
    from ap_eye.tests.test_inventory_store import DSN, database_up
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover - dependency-light environments
    database_up = lambda: False


@unittest.skipUnless(docker_ready() and database_up(), 'needs AP_EYE_RUN_NGINX_PROBE=1, Docker, nginx image and the *_test database')
class ServiceScoringChainTests(unittest.TestCase):
    """The same assertions as the in-service smoke, against the persisted analysis of the isolated *_test database."""

    @classmethod
    def setUpClass(cls):  # own gateway fixture, so this class also runs alone (-k / single test)
        AssembledGatewayChainTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        AssembledGatewayChainTests.tearDownClass()

    @staticmethod
    def wait_window_complete():
        from datetime import datetime, timezone
        first = json.loads(AssembledGatewayChainTests.raw_log.splitlines()[0])['time']
        moment = datetime.fromisoformat(first).astimezone(timezone.utc).timestamp()
        time.sleep(max(0.0, (moment // 15 + 1) * 15 + 1 - time.time()))  # service rules use 15 s windows

    def setUp(self):
        for key, value in (('AP_EYE_ML_MODE', 'request'), ('AP_EYE_OWNERSHIP', str(OWNERSHIP_FILE))):
            patcher = patch.dict(os.environ, {key: value})
            patcher.start()
            self.addCleanup(patcher.stop)  # restored after each test: no suite-global environment change
        from ap_eye.analyzers.rule_config import validate_rules
        rules = validate_rules(json.loads((SRC / 'examples' / 'service-rules.json').read_text(encoding='utf-8')))
        patcher = patch('ap_eye.ops.operations.load_rules', lambda *a, **k: rules)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = create_app(DSN, test_source=SOURCE)
        with connect(DSN) as conn:
            auth.ensure_schema(conn)
            conn.execute('TRUNCATE apis, api_changes, users, sessions, audit_log, ops_records')
            auth.create_user(conn, 'root', test_ops.PASSWORD, 'admin')
        self.admin = TestClient(self.app, base_url='http://127.0.0.1', follow_redirects=False)
        self.assertEqual(200, self.admin.post('/api/login', json={'username': 'root', 'password': test_ops.PASSWORD}).status_code)
        spec = (SRC / 'examples' / 'vulnshop.openapi.json').read_text(encoding='utf-8')
        self.assertEqual(200, self.admin.post('/api/inputs/spec', json={'text': spec}).status_code)

    def test_gateway_log_is_stored_rule_cleared_and_scored_per_request_by_the_fixture_model(self):
        models = '/api/analyzers/ml-models'
        data = smoke.fixture_bundle_bytes()
        import base64
        import hashlib
        created = self.admin.post(models, json={'name': smoke.FIXTURE_NAME, 'detector_name': 'iforest',
                                                'bundle_b64': base64.b64encode(data).decode('ascii')})
        self.assertEqual(200, created.status_code, created.text)
        model_id = created.json()['model']['id']
        revision = self.admin.get(models).json()['active_revision']
        self.assertEqual(200, self.admin.post(f'{models}/{model_id}/activate', json={'active_revision': revision}).status_code)

        # Real gateway lines (class fixture) -> real storage, once the 15 s window is complete.
        self.wait_window_complete()
        imported = self.admin.post('/api/inputs/gateway', json={'text': AssembledGatewayChainTests.raw_log})
        self.assertEqual(200, imported.status_code, imported.text)
        request_id = AssembledGatewayChainTests.request_id
        rows = [row['payload'] for row in self.admin.get('/api/operations').json()['analyses']
                if row['payload'].get('anchor_request_id') == request_id]
        self.assertEqual(1, len(rows), 'exactly one persisted analysis for the smoke request')
        report = smoke.check_analysis(rows[0], request_id=request_id, model_id=model_id,
                                      bundle_sha256=hashlib.sha256(data).hexdigest(), source=SOURCE,
                                      allow_unscoped=True)
        self.assertEqual(1, report['request_coverage']['evaluated_requests'])
        self.assertEqual('request', rows[0]['ml_mode'])

    def test_without_an_active_request_model_the_window_is_held_not_cleared(self):
        self.wait_window_complete()
        self.assertEqual(200, self.admin.post('/api/inputs/gateway', json={'text': AssembledGatewayChainTests.raw_log}).status_code)
        request_id = AssembledGatewayChainTests.request_id
        rows = [row['payload'] for row in self.admin.get('/api/operations').json()['analyses']
                if row['payload'].get('anchor_request_id') == request_id]
        self.assertEqual('unavailable', rows[0]['ml_result']['status'])
        self.assertNotEqual('no_signal', rows[0]['routing'].get('state'))


if __name__ == '__main__':
    unittest.main()
