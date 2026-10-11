"""Validate BACScan-listed Memos 0.9.0's real visibility policy and list response."""
import json, os, subprocess, time
from pathlib import Path
import requests
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'validation/evidence'
name='apeye-validation-memos'; base='http://127.0.0.1:18753'
rows=[]; image='neosmemo/memos:0.9.0'
def call(session,method,path,body=None):
    # Original server sets Secure cookies. On isolated loopback HTTP, replay
    # the authentic server-issued cookie explicitly; session verification runs.
    cookie='; '.join(c.name+'='+c.value for c in session.cookies)
    r=session.request(method,base+path,json=body,headers={'Cookie':cookie} if cookie else {},timeout=10)
    try: b=r.json()
    except ValueError: b={'non_json':r.text[:200]}
    return r.status_code,b
try:
    subprocess.check_call(['docker','run','-d','--rm','--name',name,'-p','127.0.0.1:18753:5230',image],stdout=subprocess.DEVNULL)
    for _ in range(100):
        try:
            if requests.get(base+'/api/status',timeout=1).status_code==200: break
        except requests.RequestException: pass
        time.sleep(.1)
    else: raise RuntimeError('startup timeout')
    alice,bob,anon=requests.Session(),requests.Session(),requests.Session()
    password=os.urandom(16).hex()
    status,body=call(alice,'POST','/api/auth/signup',{'username':'alice','password':password,'role':'HOST'})
    assert status==200,(status,body)
    status,body=call(alice,'POST','/api/auth/signin',{'username':'alice','password':password})
    assert status==200,(status,body)
    ids={'alice':body['data']['id']}
    status,body=call(alice,'POST','/api/user',{'username':'bobby','password':password,'role':'USER'})
    assert status==200,(status,body)
    status,body=call(bob,'POST','/api/auth/signin',{'username':'bobby','password':password})
    assert status==200,(status,body)
    ids['bob']=body['data']['id']
    sessions={'alice':alice,'bob':bob,'anonymous':anon}; fixtures={}
    for owner in ('alice','bob'):
        fixtures[owner]={}
        for visibility in ('PUBLIC','PROTECTED','PRIVATE'):
            marker=f'{owner}-{visibility}-synthetic'
            status,body=call(sessions[owner],'POST','/api/memo',{'content':marker,'visibility':visibility})
            assert status==200,(status,body)
            fixtures[owner][visibility]=body['data']['id']
    for requester,session in sessions.items():
        for owner,memos in fixtures.items():
            allowed=[mid for vis,mid in memos.items() if vis=='PUBLIC' or (vis=='PROTECTED' and requester!='anonymous') or requester==owner]
            for vis,mid in memos.items():
                path=f'/api/memo/{mid}'
                status,body=call(session,'GET',path)
                expected=200 if mid in allowed else 403
                assert status==expected,(requester,path,status,body)
                if expected==200: assert body['data']['id']==mid
                rows.append(dict(requester=requester,owner=owner,path=path,visibility=vis,status=status,response=body,gold_bola=False,kind='detail control'))
            for suffix in ('','&visibility=PRIVATE','&visibility=PUBLIC,PROTECTED,PRIVATE'):
                path=f'/api/memo?creatorId={ids[owner]}'+suffix
                status,body=call(session,'GET',path)
                assert status==200,(path,status,body)
                returned=[item['id'] for item in body['data']]
                if not suffix:
                    # v0.9.0 explicitly restricts a creatorId projection to
                    # PUBLIC/PROTECTED even for the owner. No private disclosure.
                    projected=[mid for vis,mid in memos.items() if vis=='PUBLIC' or (vis=='PROTECTED' and requester!='anonymous')]
                    assert set(returned)==set(projected),(requester,path,returned,projected)
                forbidden=list(set(returned)-set(allowed))
                rows.append(dict(requester=requester,owner=owner,path=path,status=status,response=body,allowed_ids=allowed,returned_ids=returned,forbidden_ids=forbidden,gold_bola=bool(forbidden),kind='list visibility override' if suffix else 'list control'))
    result=dict(image=image,image_id=subprocess.check_output(['docker','image','inspect',image,'--format','{{.Id}}'],text=True).strip(),source_tag_commit=subprocess.check_output(['git','-C',str(ROOT/'upstream/Memos'),'rev-parse','HEAD'],text=True).strip(),scope='unchanged official app, loopback HTTP, real session cookies; normal visibility and crafted GET list; not a claim to reproduce all five paper cases',cases=rows,count=len(rows),violations=sum(r['gold_bola'] for r in rows))
    (OUT/'memos-http.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='cases'}))
finally:
    subprocess.run(['docker','stop',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
