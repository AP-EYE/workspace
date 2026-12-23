import collections,hashlib,json,sys,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request,urlopen
from urllib.error import HTTPError
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
PORTS={'crapi':58101,'vuln-bank':58102,'dvapi':58103,'vulnshop':58104}
def check(item):
    batch,e=item
    headers={h['name']:h['value'] for h in e['request']['headers']}
    app=next(v for k,v in headers.items() if k.lower()=='x-ap-eye-app')
    rid=next(v for k,v in headers.items() if k.lower()=='x-ap-eye-case-id')
    out={'batch':batch,'app':app,'rid':rid,'original_http':e['response']['status']}
    try:
        url=f"http://127.0.0.1:{PORTS[app]}"+e['request']['url'].split(':8080',1)[1]
        try:r=urlopen(Request(url,headers=headers),timeout=20)
        except HTTPError as exc:r=exc
        with r:body=r.read();out['current_http']=r.status
        out['body_equal']=body.decode()==e['response']['content']['text']
        out['current_sha256']=hashlib.sha256(body).hexdigest()
    except Exception as exc:out['error']=type(exc).__name__
    return out
def main():
    base=ROOT/'outputs/issue335-full-20261217';summary=json.loads((base/'public/akto-full-summary.json').read_bytes())
    todo=[]
    for r in summary['runs']:
        b=r['batch'];f=base/'private'/f'{"batch" if b<19 else "import"}-{b:04d}.har'
        blob=f.read_bytes();assert hashlib.sha256(blob.replace(b'\r\n',b'\n')).hexdigest()==r['har_sha256']
        todo.extend((b,e) for e in json.loads(blob)['log']['entries'])
    assert len(todo)==7929
    rows=[];counts=collections.Counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for r in pool.map(check,todo):
            rows.append(r);counts[r['app'],r.get('original_http'),r.get('current_http'),r.get('body_equal')]+=1
            if len(rows)%1000==0:print(json.dumps({'validated':len(rows)}),flush=True)
    assert len({r['rid'] for r in rows})==7929
    (HERE/'private/reuse-all-rows.json').write_text(json.dumps(rows),encoding='utf8')
    all_ok=all(r.get('body_equal') and r['original_http']==r.get('current_http') for r in rows)
    report={'all_equal':all_ok,'count':len(rows),'counts':{str(k):v for k,v in counts.items()}}
    (HERE/'reuse-all.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps(report),flush=True)
if __name__=='__main__':main()
