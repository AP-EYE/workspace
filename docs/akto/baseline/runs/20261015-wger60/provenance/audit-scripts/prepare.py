"""Reproduce the pinned official 60 requests in isolated, unmodified wger images."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, subprocess, time, urllib.request, urllib.error

ROOT = Path(__file__).resolve().parent
SRC = ROOT / 'official-source'
IMAGES = {'2.4':'sha256:fd2302524d6fd7c2ddd647d1aa90d6848b98fe1e712906d49feab5ec88f3aaa9', '2.5':'sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df'}
HOSTS = {'2.4':('ap-eye-official60-24-20261015',18754), '2.5':('ap-eye-official60-25-20261015',18755)}
def utc(): return datetime.now(timezone.utc).isoformat()
def sha(b): return hashlib.sha256(b).hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def save(p,v):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('x',encoding='utf-8') as f: json.dump(v,f,ensure_ascii=False,indent=2);f.write('\n')
def cmd(*args): return subprocess.check_output(list(args),stderr=subprocess.PIPE).decode('utf-8')
def get(url,auth,cid):
    headers={'Accept':'application/json','X-AP-EYE-Case-ID':cid}
    if auth is not None: headers['Authorization']=auth
    req=urllib.request.Request(url,headers=headers)
    try: r=urllib.request.urlopen(req,timeout=15)
    except urllib.error.HTTPError as e:r=e
    raw=r.read()
    return {'url':url,'method':'GET','request_headers':headers,'status':r.status,'body':json.loads(raw),'response_headers':dict(r.headers),'body_text':raw.decode(),'at_utc':utc()}
def main():
    assert not (ROOT/'preflight.json').exists(), 'Preparation already sealed'
    manifest=load(SRC/'evidence/manifest.json')
    source_checks=[]
    for p in SRC.rglob('*'):
        if p.is_file() and p.relative_to(SRC).as_posix() in manifest:
            rel=p.relative_to(SRC).as_posix();b=p.read_bytes();expected=manifest[rel]
            mode='EXACT' if sha(b)==expected else 'GIT_LF_TO_ORIGINAL_CRLF' if sha(b.replace(b'\n',b'\r\n'))==expected else 'PUBLISHED_README_REVISED'
            assert mode!='PUBLISHED_README_REVISED' or rel=='README.ko.md',p
            source_checks.append({'path':rel,'git_bytes_sha256':sha(b),'original_manifest_sha256':expected,'comparison':mode})
    for rel,digest in load(SRC/'evidence/input-provenance.json')['fixture_builder_hashes'].items():
        assert sha((SRC/'scripts'/Path(rel).name).read_bytes())==digest
    cases=[json.loads(s) for s in (SRC/'cases.jsonl').read_text().splitlines() if s]
    cases=[r for r in cases if r['app']=='wger']
    assert len(cases)==60 and sum(r['gold_bola'] for r in cases)==14
    observations=[]; traffic={}; fixtures={}
    for version,(name,port) in HOSTS.items():
        existing=cmd('docker','ps','-a','--filter','name=^/'+name+'$','--format','{{.Names}}').strip()
        if existing: raise RuntimeError('Refusing to reuse an unsealed target '+name)
        data=ROOT/('target-'+version); data.mkdir()
        args=['docker','run','-d','--name',name,'--network','ap-eye-akto-wger-v1785_default','-p',f'127.0.0.1:{port}:8000','--entrypoint','tail']
        for item in ['DJANGO_DB_ENGINE=django.db.backends.sqlite3','DJANGO_DB_DATABASE=/tmp/apeye-official60.sqlite3','DJANGO_DB_USER=unused','DJANGO_DB_PASSWORD=unused','DJANGO_DB_HOST=localhost','DJANGO_DB_PORT=5432','DJANGO_DEBUG=True']:args+=['-e',item]
        args += [IMAGES[version],'-f','/dev/null'];cmd(*args)
        assert cmd('docker','inspect','--format','{{.Image}}',name).strip()==IMAGES[version]
        cmd('docker','exec',name,'python3','manage.py','migrate','--noinput','--verbosity','0')
        for src,dst in [('wger_nutrition_probe.py','nutrition.py'),('wger_list_probe.py','list.py'),('wger_bootstrap.py','bootstrap.py')]:
            cmd('docker','cp',str(SRC/'scripts'/src),name+':/tmp/'+dst)
        cmd('docker','exec',name,'python3','manage.py','shell','-c',"exec(open('/tmp/bootstrap.py').read())")
        fixture=json.loads(cmd('docker','exec',name,'cat','/tmp/fixture.json'))
        save(data/'fixture-private.json',fixture);fixtures[version]=fixture
        cmd('docker','cp',name+':/tmp/apeye-official60.sqlite3',str(data/'preflight.sqlite3'))
        cmd('docker','exec','-d',name,'python3','manage.py','runserver','0.0.0.0:8000','--noreload')
        for _ in range(60):
            try:
                if get(f'http://127.0.0.1:{port}/api/v2/nutritionplan/',None,'HEALTH')['status']==403:break
            except Exception:pass
            time.sleep(1)
        else:raise RuntimeError('wger startup failed')
        for c in [c for c in cases if c['version']==version]:
            cid=c['case_id'];group='nutrition' if 'owner' in c else 'list';tokens=fixture[group+'_tokens']
            who=c['requester'];owner=c.get('owner','alice');source_auth='token '+tokens[owner]
            actual_auth=None if who=='anonymous' else 'Token '+('invalid' if who=='invalid' else tokens[who])
            url=f'http://127.0.0.1:{port}'+c['path']
            replay=get(url,actual_auth,cid)
            assert replay['status']==c['status'] and replay['body']==c['response'],(cid,'official replay mismatch',replay['status'])
            source=get(url,source_auth,cid)
            assert source['status']==200,(cid,'source not successful')
            source_canonical=get(url,'Token '+tokens[owner],cid)
            assert source_canonical['status']==source['status'] and source_canonical['body']==source['body']
            # Akto removes unchanged auth headers. Equal source/role values create
            # the genuine no-header request for anonymous cases. Case-sensitive
            # scheme spelling preserves the same principal on self-access controls.
            role_auth=source_auth if who=='anonymous' else actual_auth
            private=ROOT/'cases'/cid
            save(private/'replay.json',replay);save(private/'source.json',source)
            role_group=[version,group,who,owner if who=='anonymous' else 'all']
            save(private/'role-private.json',{'value':role_auth,'expected_auth':actual_auth,'source_auth':source_auth,'role_group':role_group})
            body=source['body_text'];headers=[{'name':k,'value':v} for k,v in source['request_headers'].items()]
            entry={'startedDateTime':utc(),'time':0,'request':{'method':'GET','url':f'http://{name}:8000'+c['path'],'httpVersion':'HTTP/1.1','headers':headers,'queryString':[],'cookies':[],'headersSize':-1,'bodySize':0},'response':{'status':200,'statusText':'OK','httpVersion':'HTTP/1.1','headers':[{'name':'Content-Type','value':source['response_headers'].get('Content-Type','application/json')}],'cookies':[],'content':{'size':len(body.encode()),'mimeType':'application/json','text':body},'redirectURL':'','headersSize':-1,'bodySize':len(body.encode())},'cache':{},'timings':{'send':0,'wait':0,'receive':0}}
            save(private/'traffic.har',{'log':{'version':'1.2','creator':{'name':'AP-EYE official 60 exact-principal adapter','version':'1'},'pages':[],'entries':[entry]}})
            observations.append({'case_id':cid,'version':version,'requester':who,'owner':c.get('owner'),'path':c['path'],'gold_label':c['gold_label'],'official_status':c['status'],'replay_status':replay['status'],'exact_official_body':True,'source_principal':group+':'+owner,'role_group':role_group,'source_auth_sha256':sha(source_auth.encode()),'expected_auth_sha256':sha(actual_auth.encode()) if actual_auth is not None else None,'role_auth_sha256':sha(role_auth.encode()),'har_sha256':sha((private/'traffic.har').read_bytes()),'replay_sha256':sha((private/'replay.json').read_bytes()),'source_sha256':sha((private/'source.json').read_bytes())})
        print(json.dumps({'version':version,'replayed':len([r for r in observations if r['version']==version]),'all_exact':True}),flush=True)
    save(ROOT/'preflight.json',{'status':'PASS','at_utc':utc(),'official_source_ref':(ROOT/'source-ref.txt').read_text().strip(),'official_cases_sha256':sha((SRC/'cases.jsonl').read_bytes()),'source_checks':source_checks,'prepare_sha256':sha(Path(__file__).read_bytes()),'images':IMAGES,'case_count':60,'positive':14,'negative':46,'rows':observations})
    print('PREFLIGHT_PASS 60/60 exact status and JSON body; 14 BOLA / 46 NORMAL',flush=True)
if __name__=='__main__':main()
