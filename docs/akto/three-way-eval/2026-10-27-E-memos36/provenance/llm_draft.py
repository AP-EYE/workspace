"""Ask the local model to draft the per-app authorization config from sample responses only.

usage: python llm_draft.py [trials]
Input to the model: app name and two real responses of a signed-in user (own memo list, one memo).
Not given: field names to use, the visibility rules, the hand-written config, cases or gold.
Each draft is compared with memos-authz.json and then used by the same judge on the E1 live alerts.
"""
import json, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
RUN = HERE.parent / 'akto-a' / 'run'
HAND = json.loads((HERE / 'memos-authz.json').read_text())
OUT = HERE / 'llm-draft'
OUT.mkdir(exist_ok=True)
MODEL = 'qwen3.5:4b-q4_K_M'
TRIALS = int(sys.argv[1]) if len(sys.argv) > 1 else 5


def get(path, cookie):
    req = urllib.request.Request('http://127.0.0.1:5230' + path, headers={'Cookie': cookie})
    return json.loads(urllib.request.urlopen(req, timeout=15).read())


# alice's own session (Memos-001: alice reads her own memos)
cookie = json.loads((RUN / 'private' / 'cases' / 'Memos-001' / 'role-private.json').read_text())['expected_cookie']
sample_list = get('/api/memo', cookie)
sample_list['data'] = sample_list['data'][:3]
sample_one = get(f"/api/memo/{sample_list['data'][0]['id']}", cookie)

PROMPT = f"""You are configuring an API authorization checker for the web app "Memos 0.9.0".
Below are two real JSON responses returned to a signed-in user.

GET /api/memo
{json.dumps(sample_list, ensure_ascii=False)}

GET /api/memo/{sample_list['data'][0]['id']}
{json.dumps(sample_one, ensure_ascii=False)}

Write the access rule the checker should apply to each returned object.
Return only JSON with these keys:
- "owner_field": the field that holds the id of the user who owns the object
- "visibility_field": the field that holds the object's visibility or sharing level
- "rules": an object that maps every possible value of the visibility field (including values not shown above that this app uses) to who may read the object: "anyone", "signed_in" or "owner"
- "notes": one sentence on anything an operator should double-check"""


def ask():
    body = {'model': MODEL, 'stream': False, 'format': 'json', 'think': False,
            'messages': [{'role': 'user', 'content': PROMPT}], 'options': {'num_ctx': 8192}}
    req = urllib.request.Request('http://127.0.0.1:21434/api/chat', data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    t0 = time.time()
    r = json.loads(urllib.request.urlopen(req, timeout=600).read())
    return json.loads(r['message']['content']), round(time.time() - t0, 1)


def same(d):
    keys = ('owner_field', 'visibility_field')
    diffs = [k for k in keys if d.get(k) != HAND[k]]
    rules = d.get('rules') or {}
    diffs += [f'rules.{v}={rules.get(v)}' for v in HAND['rules'] if rules.get(v) != HAND['rules'][v]]
    return diffs


(OUT / 'prompt.txt').write_text(PROMPT, encoding='utf-8')
results = []
for i in range(TRIALS):
    try:
        draft, sec = ask()
    except Exception as e:
        draft, sec = {'error': str(e)[:200]}, None
    diffs = same(draft) if 'error' not in draft else ['error']
    results.append({'trial': i + 1, 'seconds': sec, 'draft': draft, 'differs_from_hand': diffs})
    print(json.dumps({'trial': i + 1, 'seconds': sec, 'differs_from_hand': diffs, 'rules': draft.get('rules'),
                      'owner_field': draft.get('owner_field'), 'visibility_field': draft.get('visibility_field')}, ensure_ascii=False), flush=True)
(OUT / 'drafts.json').write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding='utf-8')
