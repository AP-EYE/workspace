"""Start the local operations console or create a local account without shell-specific exports.

From src/: python -m ap_eye.ops.local [create-user NAME ROLE]
Only for the loopback PostgreSQL configured by this checkout's docker-compose.yml.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml
from psycopg.conninfo import make_conninfo

from .__main__ import main as ops_main


def local_dsn(compose_file: Path) -> str:
    service = yaml.safe_load(compose_file.read_text(encoding='utf-8'))['services']['postgres']
    settings = service['environment']
    binding = service['ports'][0].split(':')
    if binding[0] != '127.0.0.1':
        raise ValueError('local PostgreSQL must be bound to 127.0.0.1')
    return make_conninfo('', host='127.0.0.1', port=binding[-2], user=settings['POSTGRES_USER'],
                         password=settings['POSTGRES_PASSWORD'], dbname=settings['POSTGRES_DB'])


def main(argv: list[str]) -> int:
    compose_file = Path(__file__).resolve().parents[2] / 'docker-compose.yml'
    os.environ['AP_EYE_DATABASE_URL'] = local_dsn(compose_file)
    return ops_main(argv)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
