"""One-command local service. Python 3.10+, Git, Docker Desktop/Compose required."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.runtime' / 'service'
TARGET_REV = '1da4c184a4b47dc3c0e01c8723d86ed64efe32d0'


def run(args, *, env=None):
    subprocess.run(args, cwd=ROOT, env=env, check=True)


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
    target = Path(os.environ.get('AP_EYE_VULNSHOP_DIR', STATE / 'vulnshop')).resolve()
    return {**os.environ, 'AP_EYE_VULNSHOP_DIR': target.as_posix(),
            'AP_EYE_SERVICE_STATE': STATE.as_posix(),
            'AP_EYE_SERVICE_UID': str(os.getuid() if hasattr(os, 'getuid') else 65534),
            'AP_EYE_SERVICE_ADMIN_PASSWORD': value['admin_password'], 'AP_EYE_SERVICE_LOG_KEY': value['log_key']}


def prepare_frontend(target):
    # Keep the pinned target unchanged; override only its localhost API address at runtime.
    original = (target / 'frontend' / 'js' / 'app.js').read_text(encoding='utf-8')
    old = "const API_URL = 'http://localhost:3001/api';"
    if original.count(old) != 1:
        raise ValueError('Unexpected VulnShop API configuration')
    (STATE / 'vulnshop-app.js').write_text(original.replace(old, "const API_URL = '/api';"), encoding='utf-8')


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ''
    if command not in ('up', 'stop', 'status', 'logs', 'verify', 'restart'):
        raise SystemExit('python scripts/service.py [up|stop|status|logs|verify|restart]')
    env = settings()
    compose = ['docker', 'compose', '-f', 'src/docker-compose.yml', '-f', 'src/docker-compose.demo.yml',
               '-f', 'src/docker-compose.service.yml']
    if command == 'up':
        target = Path(env['AP_EYE_VULNSHOP_DIR'])
        if not target.exists():
            run(['git', 'clone', 'https://github.com/sr33jih/vulnshop.git', str(target)])
            run(['git', '-C', str(target), 'checkout', '--detach', TARGET_REV])
        revision = subprocess.check_output(['git', '-C', str(target), 'rev-parse', 'HEAD'], text=True).strip()
        if revision != TARGET_REV:
            raise SystemExit(f'VulnShop revision must be {TARGET_REV}. Set AP_EYE_VULNSHOP_DIR to a pinned checkout.')
        prepare_frontend(target)
        run([*compose, 'up', '-d', '--build', '--wait', '--wait-timeout', '240'], env=env)
        run([*compose, 'exec', '-T', 'ollama', 'ollama', 'pull', 'qwen3:1.7b'], env=env)
        guide = STATE / 'login.txt'
        guide.write_text('http://127.0.0.1:52183/traffic\nID: admin\nPassword: ' + env['AP_EYE_SERVICE_ADMIN_PASSWORD'] + '\n', encoding='utf-8')
        guide.chmod(0o600)
        print(f'Dashboard: http://127.0.0.1:52183/traffic\nInitial login: {guide}\nVulnShop: http://127.0.0.1:58084\nGateway: http://127.0.0.1:58083', flush=True)
        run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_smoke'], env=env)
        run([*compose, 'cp', 'ops:/tmp/ap-eye-service-check.json', str(STATE / 'last-check.json')], env=env)
    elif command == 'verify':
        run([*compose, 'exec', '-T', 'ops', 'python', '-m', 'ap_eye.tests.run_service_smoke'], env=env)
        run([*compose, 'cp', 'ops:/tmp/ap-eye-service-check.json', str(STATE / 'last-check.json')], env=env)
    else:
        args = {'stop': ['stop'], 'status': ['ps'], 'logs': ['logs', '--tail', '80'],
                'restart': ['restart', '--wait', '--wait-timeout', '180']}[command]
        run([*compose, *args], env=env)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f'Service command failed ({error.returncode}). Run python scripts/service.py logs.') from None
