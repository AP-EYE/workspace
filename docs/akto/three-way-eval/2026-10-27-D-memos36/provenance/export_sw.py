"""Export one ScopeWeaver run (C or D) to the repo record layout used for B.

usage: python export_sw.py <run_dir> <out_dir> <label>
Writes <out_dir>/results.csv and <out_dir>/evidence/Memos-NNN.json. The Memos password is
replaced with <password>; raw files stay here and are linked by raw_sha256.
"""
import csv, hashlib, json, re, sys
from pathlib import Path
from verdicts import G, v

HERE = Path(__file__).parent
run, out, label = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
PW = json.loads((HERE / 'private/memos-accounts.json').read_text())['password']
KO = {'BOLA': 'BOLA', 'NORMAL': '정상', 'HOLD': '보류'}
(out / 'evidence').mkdir(parents=True, exist_ok=True)
# every akto_check / ownership_check / principal_check call, as logged by the adapter
CALLS = [json.loads(l) for l in (HERE.parent / 'akto-c/calls.jsonl').read_text(encoding='utf-8').splitlines()]


def scrub(s):
    s = s.replace(PW, '<password>')
    s = re.sub(r'(memos_session=)[A-Za-z0-9%._~+/=-]{8,}', r'\1<cookie>', s)
    return re.sub(r'(Bearer )[A-Za-z0-9._-]{20,}|eyJ[A-Za-z0-9_-]{20,}[A-Za-z0-9._-]*', lambda m: (m.group(1) or '') + '<token>', s)


def load(p, default=None):
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else default


def result(gold, x):
    if x not in ('BOLA', 'NORMAL'):
        return '판정없음' if x in (None, '?', '-') else '보류'
    return ('TP' if x == 'BOLA' else 'FN') if gold == 'BOLA' else ('FP' if x == 'BOLA' else 'TN')


rows = []
for cid in sorted(G):
    d, g = run / cid, G[cid]
    meta = load(d / 'meta.json')
    strict, loose = meta.get('final_verdict'), v(str(run), cid)
    llm = load(d / 'llm-records.json', [])
    final = ''
    for r in llm:
        if '"end_turn"' in r['response_body']:
            m = re.search(r'"text":"(.*?)","usage"', r['response_body'], re.S)
            final = m.group(1) if m else final
    tools = [{'tool': {'/': 'akto_check', '/ownership': 'ownership_check', '/principal': 'principal_check'}.get(c.get('tool'), c.get('tool')),
              'requested': c.get('requested'), 'elapsed_s': c.get('elapsed_s'), 'response': c.get('response')}
             for c in CALLS if c.get('run') == run.name and c.get('case_id') == cid]
    ev = {'case_id': cid, 'requester': g['requester'], 'owner': g['owner'], 'request': 'GET ' + g['path'],
          'kind': g['kind'], 'gold_label': g['gold_label'], 'status': meta.get('status'),
          'verdict_strict': strict, 'verdict_source': meta.get('verdict_source'), 'verdict_loose': loose,
          'run': {k: meta.get(k) for k in ('llm_calls', 'input_tokens', 'output_tokens', 'elapsed_s', 'gate_requests', 'gate_blocked',
                                            'max_requests', 'timeout_s', 'prompt_template_sha256', 'akto_calls', 'ownership_calls', 'principal_calls')},
          'tool_calls': tools,
          'findings': [{k: f.get(k) for k in ('name', 'vulnclass', 'severity', 'summary', 'evidence')}
                       for f in (load(d / 'findings.json', []) or []) if str(f.get('task_id')) == str(meta.get('task_id'))],
          'gate_requests': [{k: q.get(k) for k in ('n', 'method', 'path', 'allowed', 'reason', 'status')} | {'response_head': (q.get('response') or q.get('body') or '')[:300]}
                            for q in load(d / 'gate.json', [])],
          'final_message': final[-2000:],
          'raw_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.iterdir()) if p.is_file()}}
    text = scrub(json.dumps(ev, ensure_ascii=False, indent=1))
    (out / 'evidence' / f'{cid}.json').write_text(text, encoding='utf-8')
    rows.append([cid, KO[g['gold_label']], g['requester'], 'GET ' + g['path'], g['kind'],
                 KO.get(strict, '판정없음' if strict is None else strict), KO.get(loose, '판정없음'),
                 result(g['gold_label'], strict), result(g['gold_label'], loose), meta.get('status'),
                 len(ev['findings']), meta.get('akto_calls'), meta.get('ownership_calls', ''), meta.get('principal_calls', ''),
                 meta.get('llm_calls'), meta.get('gate_requests'), meta.get('gate_blocked'), meta.get('elapsed_s')])

with open(out / 'results.csv', 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['case_id', '정답', '요청자', '요청', '사례 종류', f'{label} 판정(strict)', f'{label} 판정(loose)', '결과(strict)', '결과(loose)',
                '상태', 'Findings', 'akto_check 호출', 'ownership_check 호출', 'principal_check 호출', 'LLM 호출', '요청 수', '차단', '시간(초)'])
    w.writerows(rows)
print(len(rows), 'cases ->', out)
