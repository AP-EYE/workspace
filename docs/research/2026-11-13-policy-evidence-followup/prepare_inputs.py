"""Fetch immutable public inputs once; later experiments are offline (stdlib only)."""
import argparse
import base64
import hashlib
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def check_inputs(cache):
    lock = json.loads((HERE / 'inputs.lock.json').read_text(encoding='utf-8'))
    for entry in lock['files']:
        data = (cache / entry['path']).read_bytes()
        if sha256(data) != entry['sha256'] or len(data) != entry['bytes']:
            raise ValueError(f"Input changed: {entry['path']}")
    return lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=HERE / '.cache')
    args = parser.parse_args()
    lock = json.loads((HERE / 'inputs.lock.json').read_text(encoding='utf-8'))
    for entry in lock['files']:
        target = args.cache / entry['path']
        if target.exists():
            if sha256(target.read_bytes()) != entry['sha256']:
                raise ValueError(f'Refusing to overwrite changed input: {target}')
            continue
        # AP-EYE may be private; use the caller's existing gh authentication.
        reply = subprocess.run(['gh', 'api', entry['api']], check=True,
                               capture_output=True, timeout=60)
        data = base64.b64decode(json.loads(reply.stdout)['content'])
        if sha256(data) != entry['sha256'] or len(data) != entry['bytes']:
            raise ValueError(f"Download mismatch: {entry['path']}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(data)
        print(entry['path'])
    check_inputs(args.cache)
    print(f"Verified {len(lock['files'])} pinned inputs; no models invoked.")


if __name__ == '__main__':
    main()
