"""Run the local VulnShop ML experiment without feeding its corpus into the live queue."""
from pathlib import Path
import json
import secrets
import subprocess
from datetime import datetime, timezone

import service

ROOT = Path(__file__).resolve().parents[1]


def main():
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + secrets.token_hex(3)
    output = ROOT / '.runtime/ml-evaluation' / run_id
    raw = output / 'private'
    raw.mkdir(parents=True)
    (output.parent / 'latest.json').write_text(json.dumps({'run_id': run_id, 'path': str(output)}))
    gateway, beat = 'ap-eye-ml-' + run_id.lower(), 'ap-eye-ml-beat-' + run_id.lower()
    env = {**service.settings(), 'AP_EYE_LOG_KEY': secrets.token_hex(32),
           'AP_EYE_UPSTREAM': 'vulnshop:3000', 'ES_HOST': 'http://elasticsearch:9200',
           'ES_PASSWORD': 'ap_eye_demo_only'}

    def run(args):
        subprocess.run(args, cwd=ROOT, env=env, check=True)

    started = []
    try:
        args = ['docker', 'run', '-d', '--name', gateway, '--network', 'ap-eye-service_default',
                '-e', 'AP_EYE_LOG_KEY', '-e', 'AP_EYE_UPSTREAM',
                '-e', 'NGINX_ENVSUBST_OUTPUT_DIR=/etc/nginx', '-e', 'NGINX_ENVSUBST_FILTER=^AP_EYE_UPSTREAM$']
        for source, target in [('nginx.conf', '/etc/nginx/templates/nginx.conf.template'),
                               ('log.js', '/etc/nginx/njs/log.js'), ('origin.js', '/etc/nginx/njs/origin.js')]:
            args += ['-v', f'{ROOT / "src/ap_eye/gateway" / source}:{target}:ro']
        args += ['-v', f'{raw}:/var/log/ap_eye', 'nginx:1.31.5-alpine']
        run(args)
        started.append(gateway)
        run(['docker', 'run', '-d', '--name', beat, '--network', 'ap-eye-service_default',
             '-e', 'ES_HOST', '-e', 'ES_PASSWORD', '-e', 'FILEBEAT_FINGERPRINT_LENGTH=64',
             '-v', f'{raw}:/var/log/ap_eye:ro',
             '-v', f'{ROOT / "src/ap_eye/gateway/filebeat/filebeat.yml"}:/usr/share/filebeat/filebeat.yml:ro',
             'docker.elastic.co/beats/filebeat:9.5.6', '-e', '--strict.perms=false'])
        started.append(beat)
        print(f'Experiment: {output}', flush=True)
        run(['docker', 'run', '--rm', '--network', 'container:ap-eye-service-ops-1',
             '-e', 'PYTHONPATH=/repo/src', '-e', 'AP_EYE_SERVICE_ADMIN_PASSWORD', '-e', 'ES_HOST', '-e', 'ES_PASSWORD',
             '-v', f'{ROOT}:/repo', '-w', '/repo/src', 'ap-eye-service-ops',
             'python', '-m', 'ap_eye.experiments.traffic_ml_eval',
             '--gateway', f'http://{gateway}:8080', '--output', '/repo/' + output.relative_to(ROOT).as_posix(),
             '--run-id', run_id])
    finally:
        for name in reversed(started):
            subprocess.run(['docker', 'rm', '-f', name], cwd=ROOT, env=env, check=False, stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    main()
