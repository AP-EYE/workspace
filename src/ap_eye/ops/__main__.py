"""운영 화면 실행과 계정 만들기.

    python -m ap_eye.ops                                   운영 화면 (http://127.0.0.1:52180)
    python -m ap_eye.ops create-user <이름> <역할>          계정 추가. 비밀번호는 실행할 때 입력한다

역할: admin, analyst, viewer. 저장소는 AP_EYE_DATABASE_URL.
"""

from __future__ import annotations

import getpass
import os
import sys

from ap_eye.inventory.store import connect

from . import auth
from .server import serve


def main(argv: list[str]) -> int:
    dsn = os.environ.get("AP_EYE_DATABASE_URL")
    if not dsn:
        print("AP_EYE_DATABASE_URL을 설정하세요", file=sys.stderr)
        return 2
    if argv[:1] == ["create-user"] and len(argv) == 3:
        password = getpass.getpass("비밀번호(10자 이상): ")
        if password != getpass.getpass("비밀번호 확인: "):
            print("비밀번호가 서로 다릅니다", file=sys.stderr)
            return 1
        with connect(dsn) as conn:
            auth.ensure_schema(conn)
            auth.create_user(conn, argv[1], password, argv[2])
            auth.audit(conn, None, "create-user", "ok", argv[1], {"role": argv[2], "via": "cli"})
        print(f"{argv[1]} ({argv[2]}) 계정을 만들었습니다")
        return 0
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    serve(dsn, int(os.environ.get("AP_EYE_OPS_PORT", "52180")),
          host=os.environ.get("AP_EYE_OPS_HOST", "127.0.0.1"),
          test_source=os.environ.get('AP_EYE_OPS_TEST_SOURCE') or None)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
