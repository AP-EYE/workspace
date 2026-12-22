#!/usr/bin/env python3
"""#383: build variant templates from the stock REPLACE_AUTH_TOKEN exported from Akto 1.78.5.

T1 MID_NO_PRIVATE_GATE   : midterm (10/22) fix. Stock minus `private_variable_context: gt 0` only.
T2 APEYE_OWNER_RESP      : AP-EYE owner rule, owner in response. Selection: gate removed, generic
                           business words dropped from not_contains (keep auth-failure phrases only),
                           response must carry an owner key; extract its original value.
                           Validate: attacker's replay must return the SAME owner value (= someone
                           else's object came back), on top of stock response checks.
T3 APEYE_OWNER_REQ       : AP-EYE owner rule, owner in request (query/path) and not in response
                           (e.g. getNote?username=). Validate stays percentage_match >= 90.
T4 APEYE_OWNER_RESP_POLICY: T2 + AP-EYE endpoint policy (owner_only=false APIs excluded by URL).
                           App-specific config, not a generic contribution.
Execute blocks stay identical to stock (replace_auth_header: true).
"""
import hashlib
import json
from pathlib import Path

RUN = Path(__file__).resolve().parent
OUT = RUN / 'templates'
STOCK = (RUN / 'stock_REPLACE_AUTH_TOKEN.yaml').read_text(encoding='utf-8').rstrip('\n') + '\n'

GATE = '  private_variable_context:\n    gt: 0\n'
# auth-failure phrases kept; generic words that also appear in business data are dropped
# (#339/#383: VulnBank payments carry payment_status "failed" and failure_reason "invalid_cvv")
DROP = ['Error', 'Failed', 'invalid', 'bad request', 'validation error']
OWNER_KEYS = '^(owner|owner_?id|user_?id|username|user_?name|merchant_?id|account_?id|customer_?id|creator_?id)$'  # no email: VulnBank debug_info echoes the requester email (#309/#375 trap)
POLICY_PUBLIC_URL = '/api/user/'  # AP-EYE #339 policy: DVAPI GET /api/user/{username} owner_only=false


def head(tid, name):
    t = STOCK.replace('id: REPLACE_AUTH_TOKEN\n', f'id: {tid}\n', 1)
    t = t.replace('  subCategory: REPLACE_AUTH_TOKEN\n', f'  subCategory: {tid}\n', 1)
    i = t.index('  name:')
    j = t.index('\n', i)
    t = t[:i] + f'  name: "{name}"' + t[j:]
    return t


def split(t):
    a = t.index('\napi_selection_filters:')
    b = t.index('\nexecute:')
    c = t.index('\nvalidate:')
    return t[:a + 1], t[a + 1:b + 1], t[b + 1:c + 1], t[c + 1:]


def drop_words(block):
    lines = block.splitlines(keepends=True)
    return ''.join(l for l in lines if l.strip() not in {f'- {w}' for w in DROP})


def t1():
    t = head('APEYE383_MID_NO_PRIVATE_GATE', '[383] Midterm fix: REPLACE_AUTH_TOKEN without private variable gate')
    assert t.count(GATE) == 1
    return t.replace(GATE, '')


def owner_resp(tid, name, policy=False, owner_only_validate=False):
    pre, sel, exe, val = split(head(tid, name))
    assert sel.count(GATE) == 1
    sel = drop_words(sel.replace(GATE, ''))
    # response_payload block already exists in stock selection; add owner key extraction to it
    anchor = '  response_payload:\n'
    assert sel.count(anchor) == 1
    sel = sel.replace(anchor, anchor + '    for_one:\n      key:\n'
                      f'        regex: "{OWNER_KEYS}"\n        extract: owner_key\n'
                      '      value:\n        extract: owner_value\n', 1)
    if policy:
        sel += f'  url:\n    not_contains:\n      - "{POLICY_PUBLIC_URL}"\n'
    val = drop_words(val)
    anchor = '  response_payload:\n'
    assert val.count(anchor) == 1
    val = val.replace(anchor, anchor + '    for_one:\n      key:\n        eq: ${owner_key}\n'
                      '      value:\n        eq: ${owner_value}\n', 1)
    if owner_only_validate:
        # AP-EYE judges by owner identity, not by overall similarity: requester-dependent fields
        # (VulnBank debug_info echoes the caller) pull percentage_match below 90 on a real leak (#383 p1, V1 76%).
        block = '    percentage_match:\n      gte: 90\n'
        assert val.count(block) == 1
        val = val.replace(block, '')
    return pre + sel + exe + val


def owner_req():
    pre, sel, exe, val = split(head('APEYE383_OWNER_REQ', '[383] AP-EYE owner rule: owner in request, attacker token'))
    sel = drop_words(sel.replace(GATE, ''))
    sel += (f'  query_param:\n    for_one:\n      key:\n        regex: "{OWNER_KEYS}"\n')
    val = drop_words(val)
    return pre + sel + exe + val


def main():
    OUT.mkdir(exist_ok=True)
    built = {
        'APEYE383_MID_NO_PRIVATE_GATE': t1(),
        'APEYE383_OWNER_RESP': owner_resp('APEYE383_OWNER_RESP', '[383] AP-EYE owner rule: owner in response, attacker token'),
        'APEYE383_OWNER_REQ': owner_req(),
        'APEYE383_OWNER_RESP_POLICY': owner_resp('APEYE383_OWNER_RESP_POLICY',
                                                 '[383] AP-EYE owner rule + endpoint policy (app config)', policy=True),
        'APEYE383_OWNER_RESP2': owner_resp('APEYE383_OWNER_RESP2', '[383] AP-EYE owner rule v2: owner value decides, no similarity threshold',
                                           owner_only_validate=True),
        'APEYE383_OWNER_RESP2_POLICY': owner_resp('APEYE383_OWNER_RESP2_POLICY', '[383] AP-EYE owner rule v2 + endpoint policy (app config)',
                                                  policy=True, owner_only_validate=True),
    }
    meta = {'stock_REPLACE_AUTH_TOKEN_sha256': hashlib.sha256(STOCK.encode()).hexdigest()}
    for tid, text in built.items():
        assert text.endswith('\n') and '\nexecute:\n  type: single\n  requests:\n    - req:\n        - replace_auth_header: true\n' in text
        (OUT / f'{tid}.yaml').write_text(text, encoding='utf-8', newline='\n')
        meta[tid] = hashlib.sha256(text.encode()).hexdigest()
    (OUT / 'sha256.json').write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(meta, indent=1))


if __name__ == '__main__':
    main()
