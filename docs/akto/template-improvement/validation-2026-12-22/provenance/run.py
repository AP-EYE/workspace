"""Paired local development-data experiment. All raw evidence stays private."""
import argparse,collections,gzip,hashlib,json,sys,time,traceback,subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import urlsplit
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'outputs/issue335-full-20261217'))
sys.path.insert(0,str(HERE))
import run_full_akto as old
from bootstrap import ROLE,PREFIX,STOCK,VARIANTS
PRIVATE=HERE/'private'
TESTS=[PREFIX+t for t in STOCK+VARIANTS]

def emit(**values):
    line=json.dumps(dict(at=time.strftime('%Y-%m-%dT%H:%M:%S'),**values))
    print(line,flush=True)
    with (HERE/'progress.jsonl').open('a',encoding='utf8') as f:f.write(line+'\n')

def save(path,obj):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(obj,ensure_ascii=False),encoding='utf8')
    temp.replace(path)

def role_auth(src):
    # Akto 1.78.5 replace_auth_header:true resolves ATTACKER_TOKEN_ALL.
    # Keep that shared role unchanged and verify its snapshot before each group.
    before=json.loads((PRIVATE/'roles-before.json').read_text(encoding='utf8'))
    original=next(r for r in before['testRoles'] if r['name']=='ATTACKER_TOKEN_ALL')
    current=next(r for r in old.api_request('/api/fetchTestRoles',{})['testRoles'] if r['name']=='ATTACKER_TOKEN_ALL')
    assert current['authWithCondList']==original['authWithCondList'],'shared role changed during experiment'
    return
    state_file=PRIVATE/'role-configured.json'
    if state_file.exists() and time.time()-state_file.stat().st_mtime<900:return
    r=json.loads((PRIVATE/'role.json').read_text(encoding='utf8'))
    roles=old.api_request('/api/fetchTestRoles',{})
    r=next(x for x in roles['testRoles'] if x['name']==ROLE)
    count=len(r.get('authWithCondList') or [])
    tokens={}
    for i,app in enumerate(old.PORTS):
        token=src.role_auth(app);tokens[app]=token
        params={'roleName':ROLE,'index':i,'authAutomationType':'HARDCODED',
                'authParamData':[{'where':'HEADER','key':'Authorization','value':token}],
                'reqData':None,'apiCond':{} if i==0 else {'x-ap-eye-app':app},'recordedLoginFlowInput':None}
        # Default is crAPI, conditional rules apply to each other app.
        endpoint='/api/updateAuthInRole' if i<count else '/api/addAuthToRole'
        r=old.api_request(endpoint,params)['selectedRole']
        count=len(r['authWithCondList'])
    save(PRIVATE/'role-configured.json',{'role':r,'tokens':tokens,'time':time.time()})
    emit(event='role_refreshed')

def replay_entry(src,rid):
    try:
        ent,equal=src.har_entry(rid)
        return rid,ent,{'status':'ok','dataset_hash_equal':equal}
    except Exception as e:
        return rid,None,{'status':'replay_failed','error_type':type(e).__name__,'error':str(e)[:160]}

def import_batch(src,batch):
    file=PRIVATE/f'import-{batch:04d}.json'
    if file.exists():return json.loads(file.read_text(encoding='utf8'))
    if (HERE/'reuse-all.json').exists():
        past=ROOT/'outputs/issue335-full-20261217/private'/f'batch-{batch:04d}.json'
        b=json.loads(past.read_bytes())
        assert b['selected']==src.selected(batch)
        out={'batch':batch,'selected':b['selected'],'collection':b['collection_id'],'by_url':b['sample_index'],'statuses':{},'reused':True}
        save(file,out)
        return out
    rids=src.selected(batch)
    with ThreadPoolExecutor(max_workers=4) as pool:values=list(pool.map(lambda rid:replay_entry(src,rid),rids))
    entries=[e for rid,e,st in values if e]
    statuses={rid:st for rid,e,st in values}
    old_file=ROOT/'outputs/issue335-full-20261217/private'/f'{"batch" if batch<19 else "import"}-{batch:04d}.har'
    original=json.loads(old_file.read_bytes())['log']['entries']
    def cid(e):return next(h['value'] for h in e['request']['headers'] if h['name'].lower()=='x-ap-eye-case-id')
    before={cid(e):e for e in original}
    assert set(before)==set(rids)
    for rid,ent,st in values:
        if ent:
            st['historical_input_equal']=ent['response']['content']['text']==before[rid]['response']['content']['text']
            st['http']=ent['response']['status']
    if not entries:
        out={'batch':batch,'selected':rids,'statuses':statuses,'collection':None,'by_url':{}}
        save(file,out);return out
    collection=old.api_request('/api/createCollection',{'collectionName':f'AP-EYE 383 rerun 20261222 batch {batch}'})['apiCollections'][0]['id']
    har=json.dumps({'log':{'version':'1.2','creator':{'name':'AP-EYE 383 paired rerun','version':'1'},'pages':[],'entries':entries}},ensure_ascii=False)
    (PRIVATE/f'input-{batch:04d}.har').write_text(har,encoding='utf8')
    reply=old.api_request('/api/uploadHar',{'apiCollectionId':collection,'harString':har})
    if reply.get('harErrors'):raise RuntimeError('HAR errors')
    expected=sum(e['response']['status']==200 for e in entries)
    info=None
    for _ in range(100):
        info=old.api_request('/api/fetchApiInfosForCollection',{'apiCollectionId':collection})
        if len(info.get('apiInfoList') or [])==expected:break
        time.sleep(.2)
    else:raise RuntimeError('inventory count mismatch')
    index=old.sample_index(collection)
    by_url={s['url']:s['case_id'] for s in index}
    if len(by_url)!=expected or len(set(by_url.values()))!=expected:raise RuntimeError('sample collision')
    assert set(by_url.values())<=set(rids)
    for rid in rids:
        statuses[rid]['imported']=rid in by_url.values()
        if statuses[rid].get('http')==200:assert statuses[rid]['imported']
    out={'batch':batch,'selected':rids,'collection':collection,'by_url':by_url,'statuses':statuses,'har_sha256':hashlib.sha256(har.encode()).hexdigest()}
    save(file,out)
    if batch%10==0:emit(event='import',batch=batch,requests=len(rids),imported=expected)
    return out

def parse(value):
    if isinstance(value,str):
        try:return json.loads(value)
        except ValueError:return {}
    return value or {}

def capture(sid,group,imports):
    key={(b['collection'],url):rid for b in imports for url,rid in b['by_url'].items()}
    query=json.dumps({'testRunResultSummaryId':{'$oid':sid}})
    exported=subprocess.run(['docker','exec','ap-eye-akto-wger-v1785-mongo-1','mongoexport','--quiet','--db','1000000','--collection','testing_run_result','--query',query,'--jsonArray','--fields','apiInfoKey,testSubType,testResults'],capture_output=True,check=True,timeout=180)
    raw=json.loads(exported.stdout)
    with gzip.open(PRIVATE/f'evidence-{group:04d}.json.gz','wt',encoding='utf8') as f:json.dump(raw,f)
    rows=[];seen=set()
    for r in raw:
        cid=r['apiInfoKey']['apiCollectionId'];url=r['apiInfoKey']['url'];t=r['testSubType']
        rid=key[cid,url];assert t in TESTS and (rid,t) not in seen;seen.add((rid,t))
        tests=[]
        for child in r.get('testResults') or []:
            original=parse(child.get('originalMessage'));probe=parse(child.get('message'))
            headers=parse(original.get('requestHeaders'))
            original_id=next((v for k,v in headers.items() if k.lower()=='x-ap-eye-case-id'),None)
            assert original_id in (None,rid)
            tests.append({'alert':bool(child.get('vulnerable')),'emitted':bool(child.get('message')),
                          'errors':child.get('errors') or [],'test_status':probe.get('response',{}).get('statusCode'),
                          'percentage_match':child.get('percentageMatch')})
        rows.append({'rid':rid,'template':t.removeprefix(PREFIX),'tests':tests})
    assert seen=={(rid,t) for rid in key.values() for t in TESTS},(len(seen),len(key)*len(TESTS))
    save(PRIVATE/f'results-{group:04d}.json',{'summary_id':sid,'group':group,'batches':[b['batch'] for b in imports],'rows':rows})
    return collections.Counter('alert' if any(t['alert'] for t in r['tests']) else 'tested_no_alert' if any(t['emitted'] for t in r['tests']) else 'skipped' for r in rows)

def test_group(src,start,imports):
    done=PRIVATE/f'results-{start:04d}.json'
    if done.exists():return
    role_auth(src)
    cfg=json.loads((old.AKTO/'akto-v1785-start-wger24.json').read_text(encoding='utf8'))['request']
    role=json.loads((PRIVATE/'role.json').read_text(encoding='utf8'))
    setting=dict(cfg,type='CUSTOM',apiInfoKeyList=[{'apiCollectionId':b['collection'],'url':u,'method':'GET'} for b in imports for u in b['by_url']],selectedTests=TESTS,testRoleId='',testName=f'AP-EYE 383 paired {start}',maxConcurrentRequests=5)
    setting.pop('apiCollectionId',None)
    pending=PRIVATE/f'pending-{start:04d}.json'
    if pending.exists():run=json.loads(pending.read_text())['run']
    else:
        run=old.api_request('/api/startTest',setting)['testingRunHexId']
        save(pending,{'run':run,'setting':setting})
    emit(event='test_started',group=start,imports=len(imports))
    began=time.monotonic()
    while True:
        time.sleep(1)
        result=old.api_request('/api/fetchTestingRunResultSummaries',{'testingRunHexId':run})
        summaries=result.get('testingRunResultSummaries') or []
        if summaries and summaries[0]['state']=='COMPLETED':
            count=capture(summaries[0]['hexId'],start,imports)
            emit(event='test_complete',group=start,states=dict(count),elapsed=round(time.monotonic()-began,2))
            return
        if summaries and summaries[0]['state'] in ['FAILED','STOPPED']:raise RuntimeError('test failed')
        if time.monotonic()-began>1800:raise RuntimeError('test timeout')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--stop',type=int,default=1759);ap.add_argument('--group-size',type=int,default=25);opt=ap.parse_args()
    src=old.Sources()
    cache=PRIVATE/'auth-cache.json'
    if cache.exists():src.auth_cache.update({tuple(k):v for k,v in json.loads(cache.read_text(encoding='utf8'))})
    assert sum(map(len,src.lanes.values()))==7929
    emit(event='start',stop=opt.stop,templates=len(TESTS))
    for start in range(0,opt.stop,opt.group_size):
        stop=min(start+opt.group_size,opt.stop)
        if (PRIVATE/f'results-{start:04d}.json').exists():continue
        imports=[import_batch(src,i) for i in range(start,stop)]
        test_group(src,start,imports)
    emit(event='complete',batches=opt.stop)

if __name__=='__main__':
    try:main()
    except Exception as exc:
        emit(event='failed',type=type(exc).__name__)
        (PRIVATE/'last-error.txt').write_text(traceback.format_exc(),encoding='utf8')
        raise SystemExit(1)
