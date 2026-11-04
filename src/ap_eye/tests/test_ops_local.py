"""Local Windows-friendly operations launcher: no shell-specific export or password in arguments."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from psycopg.conninfo import conninfo_to_dict

from ap_eye.ops.local import local_dsn, main


class LocalLauncherTests(unittest.TestCase):
    def test_compose_database_connection_uses_localhost(self):
        with tempfile.TemporaryDirectory() as directory:
            compose = Path(directory) / 'docker-compose.yml'
            compose.write_text('''services:\n  postgres:\n    environment:\n      POSTGRES_USER: example\n      POSTGRES_PASSWORD: sample_secret\n      POSTGRES_DB: example_db\n    ports:\n      - "127.0.0.1:55432:5432"\n''', encoding='utf-8')
            values = conninfo_to_dict(local_dsn(compose))
        self.assertEqual(values['host'], '127.0.0.1')
        self.assertEqual(values['port'], '55432')
        self.assertEqual(values['dbname'], 'example_db')
        self.assertEqual(values['user'], 'example')
        self.assertEqual(values['password'], 'sample_secret')

    def test_server_and_account_commands_receive_dsn_without_shell_export(self):
        for args in ([], ['create-user', 'admin', 'admin']):
            with self.subTest(args=args):
                with patch.dict(os.environ, {}, clear=True), patch('ap_eye.ops.local.ops_main', return_value=0) as run:
                    self.assertEqual(main(args), 0)
                    run.assert_called_once_with(args)
                    self.assertEqual(conninfo_to_dict(os.environ['AP_EYE_DATABASE_URL'])['dbname'], 'ap_eye')
