"""Secrets/PII scan for files committed under this directory, with built-in positive controls.

usage: python secrets_scan.py --self-test          # prove every pattern fires on known-bad strings (and not on clean ones)
       python secrets_scan.py PATH [PATH ...]      # scan files/dirs; exit 1 on any hit
Card candidates (13-19 digits, optional space/dash separators) are reported with a Luhn flag; digit runs that are part of a
decimal fraction/exponent (e.g. 0.016666666666666666) are not card candidates.
"""
from __future__ import annotations

import pathlib
import re
import sys
import tempfile

PATTERNS = {
    "bearer_header": re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    "authorization_header": re.compile(r"(?i)\bauthorization\"?\s*[:=]"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"),
    "password_kv": re.compile(r"(?i)\b(password|passwd|passphrase|pwd)\"?\s*[:=]\s*\"?[^\s\",}{]{1,}"),
    "secret_kv": re.compile(r"(?i)\b(api[_-]?key|secret|access[_-]?token|refresh[_-]?token|token)\"?\s*[:=]\s*\"?[A-Za-z0-9._~+/=-]{8,}"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "card_13_19_digits": re.compile(r"(?<![\d.eE+-])(?:\d[ -]?){12,18}\d(?![\d.eE])"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    # fixture-account identifiers that must never appear in public files (names are assembled from pieces so this file does not spell them)
    "forbidden_fixture_account": re.compile(r"(?i)\b(?:" + "pilo" + "tt|tr" + r"\." + "01" + r")\b"),
    "windows_user_path": re.compile(r"(?i)(?:[A-Z]:[\/]+Users[\/]|/c/Users/)"),
    "canary_marker": re.compile(r"CANARY-NOTE-\w+"),
    "account_secret_file": re.compile(r"opt1x_accounts"),
}


def luhn(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        s += d
        alt = not alt
    return s % 10 == 0


def scan_text(text: str) -> list[tuple[str, int, str]]:
    hits = []
    for name, rx in PATTERNS.items():
        for m in rx.finditer(text):
            frag = m.group(0)
            if name == "card_13_19_digits":
                digits = re.sub(r"\D", "", frag)
                if not 13 <= len(digits) <= 19:
                    continue
                name_out = name + ("+luhn" if luhn(digits) else "")
            else:
                name_out = name
            line = text.count("\n", 0, m.start()) + 1
            hits.append((name_out, line, frag[:60]))
    return hits


def scan_paths(paths) -> dict:
    out = {}
    for p in paths:
        p = pathlib.Path(p)
        for f in ([p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())):
            if f.suffix == ".joblib" or f.name == "secrets_scan.py":
                continue  # binary model (no free text; scanned separately as bytes) / this file holds the control strings
            out[str(f)] = scan_text(f.read_text(encoding="utf-8", errors="replace"))
    return out


CONTROLS = {
    "bearer_header": "Authorization: Bearer abcdef0123456789abcdef",
    "authorization_header": '"authorization": "x"',
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig_abc123",
    "password_kv": '{"password": "hunter2"}',
    "secret_kv": "api_key=sk_live_0123456789abcdef",
    "email": "alice.smith@example.com",
    "card_13_19_digits": "card 4111111111111111 exp 12/30",
    "card_13_19_digits+spaces": "card 4111 1111 1111 1111",
    "private_key": "-----BEGIN RSA PRIVATE KEY-----",
    "forbidden_fixture_account": "account " + "pilo" + "tt created",
    "forbidden_fixture_account+dotted": "user tr" + "." + "01",
    "windows_user_path": "C:" + "/Users/someone/x",
    "canary_marker": "note=CANARY-NOTE-" + "gB1",
    "account_secret_file": "private/opt1x_" + "accounts.json",
}
CLEAN = ['{"request_count": 12, "requests_per_second": 0.016666666666666666, "x": 1.2345678901234567e-05}', "actor d74cf19cd2"]


def self_test() -> int:
    ok = True
    for name, sample in CONTROLS.items():
        hits = scan_text(sample)
        fired = any(h[0].startswith(name.split("+")[0]) for h in hits)
        print(f"positive-control {name:28s} -> {'DETECTED' if fired else 'MISSED'}")
        ok &= fired
    for sample in CLEAN:
        hits = scan_text(sample)
        print(f"negative-control {sample[:40]!r:44s} -> {'clean' if not hits else 'FALSE POSITIVE ' + str(hits)}")
        ok &= not hits
    with tempfile.TemporaryDirectory() as d:  # end-to-end through scan_paths
        f = pathlib.Path(d) / "planted.json"
        f.write_text('{"a": 1}\nBearer zzzzzzzzzzzzzzzz\n', encoding="utf-8")
        e2e = scan_paths([d])
        fired = bool(e2e[str(f)])
        print(f"end-to-end planted-file scan -> {'DETECTED' if fired else 'MISSED'}")
        ok &= fired
    print("SELF-TEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv) -> int:
    if argv and argv[0] == "--self-test":
        return self_test()
    res = scan_paths(argv)
    total = 0
    for f, hits in res.items():
        print(f"{f}: {len(hits)} hit(s)")
        for h in hits:
            print("   ", h)
        total += len(hits)
    print(f"files scanned: {len(res)}  total hits: {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
