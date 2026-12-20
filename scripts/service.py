"""One-command local service. Python 3.10+, Git, Docker Desktop/Compose required."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.runtime' / 'service'
TARGET_REV = '1da4c184a4b47dc3c0e01c8723d86ed64efe32d0'
LOCAL_MODEL = 'qwen3:1.7b'
OWNERSHIP_SOURCE = ROOT / 'src' / 'examples' / 'ownership-vulnshop.json'
OWNERSHIP_LIMIT = 16384  # bytes of compact JSON passed through an environment variable


def run(args, *, env=None):
    subprocess.run(args, cwd=ROOT, env=env, check=True)


def compose_base():
    """`docker compose` when the plugin works, else the standalone `docker-compose` (a PATH shim may lack the plugin)."""
    try:
        if subprocess.run(['docker', 'compose', 'version'], capture_output=True, timeout=30).returncode == 0:
            return ['docker', 'compose']
    except (OSError, subprocess.SubprocessError):
        pass
    standalone = shutil.which('docker-compose')
    return [standalone] if standalone else ['docker', 'compose']


def gateway_ownership(path=OWNERSHIP_SOURCE):
    """The ownership config as the compact JSON STRING the request-evidence gateway reads (not a file path).

    The same repo file feeds ops (as a mounted path), so both sides see one configuration. Validated before it is put
    in an environment variable; the value is never printed. Raises ValueError with a fixed message on a bad file.
    """
    try:
        config = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise ValueError('Ownership config must be readable JSON') from None
    if not isinstance(config, dict) or set(config) - {'owners', 'logins'}:
        raise ValueError('Ownership config must be an object with owners and logins only')
    for section, keys in (('owners', ('owner', 'items', 'visibility', 'public', 'owner_only')), ('logins', ('token', 'user'))):
        rules = config.get(section, {})
        if not isinstance(rules, dict):
            raise ValueError('Ownership config section must be an object')
        for route, rule in rules.items():
            method, _, route_path = route.partition(' ')
            if not method.isupper() or not route_path.startswith('/') or not isinstance(rule, dict) or set(rule) - set(keys):
                raise ValueError('Ownership config has an invalid route rule')
            if any(isinstance(rule.get(name), str) and rule[name] not in ('',) and not rule[name].startswith('/')
                   for name in keys if name not in ('public', 'owner_only')):
                raise ValueError('Ownership config pointers must be JSON Pointers')
    text = json.dumps(config, separators=(',', ':'), ensure_ascii=True)
    if len(text.encode()) > OWNERSHIP_LIMIT:
        raise ValueError('Ownership config is too large for the gateway environment')
    return text


def settings():
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / 'reputation').mkdir(exist_ok=True)
    config = STATE / 'settings.json'
    if not config.exists():
        value = {'admin_password': secrets.token_urlsafe(24), 'log_key': secrets.token_hex(32)}
        # Exclusive creation avoids replacing credentials on concurrent starts.
        try:
            with config.open('x', encoding='utf-8') as out:
                json.dump(value, out)
            config.chmod(0o600)
        except FileExistsError:
            pass
    value = json.loads(config.read_text(encoding='utf-8'))
    ports = host_ports()
    target = Path(os.environ.get('AP_EYE_VULNSHOP_DIR', STATE / 'vulnshop')).resolve()
    return {**os.environ, 'AP_EYE_VULNSHOP_DIR': target.as_posix(),
            'AP_EYE_SERVICE_STATE': STATE.as_posix(),
            'AP_EYE_SERVICE_UID': str(os.getuid() if hasattr(os, 'getuid') else 65534),
            'AP_EYE_SERVICE_ADMIN_PASSWORD': value['admin_password'], 'AP_EYE_SERVICE_LOG_KEY': value['log_key'],
            'AP_EYE_SERVICE_GATEWAY_OWNERSHIP': gateway_ownership(),
            'AP_EYE_SERVICE_GATEWAY_PORT': str(ports['gateway']), 'AP_EYE_SERVICE_WEB_PORT': str(ports['web'])}


def host_ports(environ=None):
    """Host ports for the gateway and VulnShop web. Overridable for Windows excluded TCP ranges; container ports stay fixed."""
    environ = os.environ if environ is None else environ
    ports = {}
    for key, name, default in (('AP_EYE_SERVICE_GATEWAY_PORT', 'gateway', 58083), ('AP_EYE_SERVICE_WEB_PORT', 'web', 58084)):
        raw = (environ.get(key) or '').strip()
        if not raw:
            ports[name] = default
        elif raw.isascii() and raw.isdigit() and 1024 <= int(raw) <= 65535:
            ports[name] = int(raw)
        else:
            raise ValueError(f'{key} must be a port number from 1024 to 65535')
    if ports['gateway'] == ports['web']:
        raise ValueError('AP_EYE_SERVICE_GATEWAY_PORT and AP_EYE_SERVICE_WEB_PORT must differ')
    return ports


def prepare_frontend(target):
    # Keep the pinned target unchanged; override only its localhost API address at runtime.
    original = (target / 'frontend' / 'js' / 'app.js').read_text(encoding='utf-8')
    old = "const API_URL = 'http://localhost:3001/api';"
    if original.count(old) != 1:
        raise ValueError('Unexpected VulnShop API configuration')
    (STATE / 'vulnshop-app.js').write_text(original.replace(old, "const API_URL = '/api';"), encoding='utf-8')


def prepare_target(env):
    """Prepare and validate the pinned target before a running service is stopped."""
    target = Path(env['AP_EYE_VULNSHOP_DIR'])
    if not target.exists():
        run(['git', 'clone', 'https://github.com/sr33jih/vulnshop.git', str(target)])
        run(['git', '-C', str(target), 'checkout', '--detach', TARGET_REV])
    revision = subprocess.check_output(['git', '-C', str(target), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != TARGET_REV:
        raise SystemExit(f'VulnShop revision must be {TARGET_REV}. Set AP_EYE_VULNSHOP_DIR to a pinned checkout.')
    prepare_frontend(target)
    return target


def run_ml_smoke(compose, env):
    # Test-owned /2 scoring check: fixture model, isolated test scope only (no quality claim). See run_service_ml_smoke.
    run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_ml_smoke'], env=env)
    run([*compose, 'cp', 'ops:/tmp/ap-eye-service-ml-check.json', str(STATE / 'last-ml-check.json')], env=env)


def start_service(compose, env):
    """Build first, then load the 16K local model before the memory-heavier services."""
    run([*compose, 'stop'], env=env)
    run([*compose, 'create', '--build'], env=env)
    core = ['postgres', 'ops', 'ollama']
    # A fresh ops container starts without the model-ready gate file, so its
    # durable stage2 worker cannot consume pending jobs before warm-up succeeds.
    run([*compose, 'up', '-d', '--no-build', '--force-recreate', '--wait',
         '--wait-timeout', '180', *core], env=env)
    run([*compose, 'exec', '-T', 'ollama', 'ollama', 'pull', LOCAL_MODEL], env=env)
    run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_model_warmup'], env=env)
    run([*compose, 'up', '-d', '--no-build', '--wait', '--wait-timeout', '240'], env=env)
    run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_worker_release'], env=env)


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ''
    if command not in ('up', 'stop', 'status', 'logs', 'verify', 'verify-ml', 'restart', 'geo-demo', 'reload-ops'):
        raise SystemExit('python scripts/service.py [up|stop|status|logs|verify|verify-ml|restart|geo-demo|reload-ops]')
    if command == 'reload-ops' and not (STATE / 'settings.json').is_file():
        raise SystemExit('Run reload-ops from the checkout that already hosts the service.')
    try:
        env = settings()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    compose = [*compose_base(), '-f', 'src/docker-compose.yml', '-f', 'src/docker-compose.demo.yml',
               '-f', 'src/docker-compose.service.yml']
    if command in ('up', 'restart'):
        prepare_target(env)
    if command == 'up':
        start_service(compose, env)
        ports = host_ports(env)
        guide = STATE / 'login.txt'
        guide.write_text('http://127.0.0.1:52183/traffic\nID: admin\nPassword: ' + env['AP_EYE_SERVICE_ADMIN_PASSWORD'] + '\n', encoding='utf-8')
        guide.chmod(0o600)
        print(f'Dashboard: http://127.0.0.1:52183/traffic\nInitial login: {guide}\nVulnShop: http://127.0.0.1:{ports["web"]}\nGateway: http://127.0.0.1:{ports["gateway"]}', flush=True)
        run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_smoke'], env=env)
        run([*compose, 'cp', 'ops:/tmp/ap-eye-service-check.json', str(STATE / 'last-check.json')], env=env)
        run_ml_smoke(compose, env)
    elif command == 'reload-ops':
        # Ollama shares the ops network namespace. Recreating ops alone leaves the
        # existing runner attached to the old namespace and makes 127.0.0.1:11434 fail.
        run([*compose, 'up', '-d', '--no-deps', '--build', '--force-recreate', '--wait',
             '--wait-timeout', '180', 'ops', 'ollama'], env=env)
        run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_model_warmup'], env=env)
        run([*compose, 'up', '-d', '--no-build', '--wait', '--wait-timeout', '240'], env=env)
        run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_worker_release'], env=env)
    elif command == 'verify':
        run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_smoke'], env=env)
        run([*compose, 'cp', 'ops:/tmp/ap-eye-service-check.json', str(STATE / 'last-check.json')], env=env)
        run_ml_smoke(compose, env)
    elif command == 'geo-demo':
        # Recreates the gateway with the demo-only XFF trust, then replays scenarios from assumed public IPs.
        demo = [*compose, '-f', 'src/docker-compose.geo-demo.yml']
        run([*demo, 'up', '-d', '--no-build', '--wait', '--wait-timeout', '120', 'gateway'], env=env)
        run([*demo, '--profile', 'geo-demo', 'run', '--rm', 'geo-client'], env=env)
    elif command == 'verify-ml':
        run_ml_smoke(compose, env)
    elif command == 'restart':
        start_service(compose, env)
    else:
        args = {'stop': ['stop'], 'status': ['ps'], 'logs': ['logs', '--tail', '80']}[command]
        run([*compose, *args], env=env)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f'Service command failed ({error.returncode}). Run python scripts/service.py logs.') from None
