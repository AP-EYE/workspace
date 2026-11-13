#!/usr/bin/env python3
"""E1: build selection-relaxed copies of the 3 stock BOLA templates (read-only from Mongo).

Only selection changes; execute and validate blocks stay byte-identical to stock.
Writes run/e1/templates/<NEW_ID>.yaml and run/e1/templates/changes.json.
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

RUN = Path(r'C:/Users/SJH/AppData/Local/Temp/claude/D--SJH-Data-Projects-workspace/9dabcd47-f95b-4b6a-a6f3-86f01cb784ec/scratchpad/akto-a/run')
DST = RUN / 'e1' / 'templates'
STOCK_SHA = {  # baseline A run-manifest.json
    'ADD_USER_ID': '08f7e6abdee4817ce9015ea3507d88619fe76b1085e0b55ecfcb2495a9d53827',
    'FUZZ_USER_ID': 'bd85d981d6acbebf166f13fead3365085625a6a8eb5b8705985401c1649eb7a1',
    'REPLACE_AUTH_TOKEN': '87358aae387b9f36d3e6556bb758dcdc0b41e8ab2123dd65cf7c1613b321d359'}
AUTH = 'auth:\n  authenticated: true\n'
PVC = '  private_variable_context:\n    gt: 0\n'


def stock(tid):
    out = subprocess.run(['docker', 'exec', 'apeye-akto-a-mongo-1', 'mongosh', '--quiet', '--eval',
                          "print(EJSON.stringify(db.getSiblingDB('1000000').yaml_templates.findOne({_id:'%s'}).content))" % tid],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out.strip().splitlines()[-1])
    assert hashlib.sha256(s.encode()).hexdigest() == STOCK_SHA[tid], tid
    return s


def tail(s, key):
    return s[s.index('\n' + key + ':'):]


def build(tid, s):
    new = 'E1_' + tid
    changes = []
    t = s.replace(f'id: {tid}\n', f'id: {new}\n', 1)
    t = t.replace(f'  subCategory: {tid}\n', f'  subCategory: {new}\n', 1)
    t = re.sub(r'\n  name: "?([^"\n]*)"?\n', r'\n  name: "[E1] \1"\n', t, count=1)
    changes.append('id, info.name, info.subCategory renamed (E1_ prefix)')
    assert t.count(AUTH) == 1
    t = t.replace(AUTH, '')
    changes.append('removed `auth: authenticated: true` (pre-execution check that skips APIs answering 2xx without the auth header)')
    if tid == 'REPLACE_AUTH_TOKEN':
        assert t.count(PVC) == 1
        t = t.replace(PVC, '')
        changes.append('removed api_selection_filters.private_variable_context: gt 0')
    if tid == 'FUZZ_USER_ID':
        n = t.count('regex: "^UserId$|')
        assert n == 3, n
        t = t.replace('regex: "^UserId$|', 'regex: "^creatorId$|^UserId$|')
        changes.append('added ^creatorId$ to the user-id key regex in api_selection_filters.or (request_payload, query_param) and wordLists.random_ids '
                       '(the key is extracted as userKey and used by execute, so the filter cannot be dropped)')
    if tid == 'ADD_USER_ID':
        changes.append('param_context (param: user|customer, extract: user_context) kept: execute needs user_context, '
                       'and stock already passes it on every Memos case (stock skips come from the auth check)')
    assert tail(s, 'execute') == tail(t, 'execute'), tid  # execute + validate unchanged
    return new, t, changes


def main():
    DST.mkdir(parents=True, exist_ok=True)
    out = {}
    for tid in STOCK_SHA:
        new, t, changes = build(tid, stock(tid))
        (DST / f'{new}.yaml').write_text(t, encoding='utf-8', newline='\n')
        out[new] = {'from': tid, 'stock_sha256': STOCK_SHA[tid], 'e1_sha256': hashlib.sha256(t.encode()).hexdigest(),
                    'changes': changes}
    (DST / 'changes.json').write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v['changes'] for k, v in out.items()}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
