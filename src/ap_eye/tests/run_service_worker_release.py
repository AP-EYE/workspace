"""Release the integrated service's stage2 worker after every service is healthy."""
from __future__ import annotations

import json
import os
from pathlib import Path


def release(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    value = environ.get('AP_EYE_STAGE2_WORKER_GATE', '').strip()
    if not value:
        raise ValueError('Stage2 worker gate is not configured')
    gate = Path(value)
    if not gate.is_absolute():
        raise ValueError('Stage2 worker gate must be an absolute path')
    gate.write_text('ready\n', encoding='utf-8')
    return {'status': 'ok', 'worker': 'stage2', 'gate': 'released'}


def main():
    try:
        result = release()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
