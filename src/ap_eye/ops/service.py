"""Bootstrap the isolated, persistent service database; never modify the normal DB."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from psycopg.types.json import Jsonb

from ap_eye.analyzers.rule_config import validate_rules
from ap_eye.inventory.openapi import import_spec
from ap_eye.inventory.store import connect, list_apis
from . import auth
from .operations import latest


def bootstrap():
    dsn = os.environ['AP_EYE_DATABASE_URL']
    from psycopg.conninfo import conninfo_to_dict
    if conninfo_to_dict(dsn).get('dbname') != 'ap_eye_demo_test':
        raise ValueError('service bootstrap requires its isolated ap_eye_demo_test database')
    with connect(dsn) as conn, conn.transaction():
        auth.ensure_schema(conn)
        conn.execute('SELECT pg_advisory_xact_lock(229250)')
        if not conn.execute("SELECT 1 FROM users WHERE username='admin'").fetchone():
            auth.create_user(conn, 'admin', os.environ['AP_EYE_SERVICE_ADMIN_PASSWORD'], 'admin')
            auth.audit(conn, 'admin', 'service.bootstrap', 'ok')
        # Seed once. Restarts preserve operator-edited specs, rules and passwords.
        if not list_apis(conn):
            failures = import_spec(conn, json.loads(Path('/config/openapi.json').read_text()))
            if failures:
                raise ValueError('service API specification is invalid')
        if not latest(conn, 'rules'):
            config = validate_rules(json.loads(Path('/config/rules.json').read_text()))
            conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES ('service-initial-rules','rules','admin',%s)",
                         (Jsonb({'config': config}),))
    print('Service database ready (existing accounts and settings preserved).')


if __name__ == '__main__':
    if sys.argv[1:] != ['bootstrap']:
        raise SystemExit('usage: python -m ap_eye.ops.service bootstrap')
    bootstrap()
