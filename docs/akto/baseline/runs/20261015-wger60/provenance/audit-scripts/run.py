"""Run pinned stock Akto templates; verify emitted request identity before scoring."""
from pathlib import Path
from collections import defaultdict
import argparse, json, sys, time
from urllib.parse import urlsplit
from prepare import ROOT, utc, sha, load, save, cmd
OLD=ROOT.parent/'akto-baseline-20261009'
sys.path.insert(0,str(OLD))
import akto_local_api
TEMPLATES=['ADD_USER_ID','FUZZ_USER_ID','REPLACE_AUTH_TOKEN']
MONGO='ap-eye-akto-wger-v1785-mongo-1'
def api(path,payload):return akto_local_api.request(path,payload)
def mongo(js):return json.loads(cmd('docker','exec',MONGO,'mongosh','--quiet','--eval',"var d=db.getSiblingDB('1000000');"+js).strip().splitlines()[-1])
def oid(v):return v.get('$oid') if isinstance(v,dict) else v
def live_templates():return mongo("print(EJSON.stringify(Object.fromEntries(['ADD_USER_ID','FUZZ_USER_ID','REPLACE_AUTH_TOKEN'].map(id=>[id,d.yaml_templates.findOne({_id:id}).content]))))")
def freeze():
    pre=load(ROOT/'preflight.json');assert pre['status']=='PASS' and len(pre['rows'])==60
    templates=live_templates();assert templates==load(OLD/'akto-v1785-bola-templates.json')
    if not (ROOT/'run-manifest.json').exists():
        backup=mongo("print(EJSON.stringify(d.test_roles.findOne({name:'ATTACKER_TOKEN_ALL'})))")
        assert backup and backup.get('authWithCondList')
        save(ROOT/'original-role-private.json',backup)
        save(ROOT/'stock-templates.json',templates)
        save(ROOT/'run-manifest.json',{'status':'FROZEN_BEFORE_SCANNER','at_utc':utc(),'runner_sha256':sha(Path(__file__).read_bytes()),'preflight_sha256':sha((ROOT/'preflight.json').read_bytes()),'template_sha256':{k:sha(v.encode()) for k,v in templates.items()},'templates':TEMPLATES,'cases':[x['case_id'] for x in pre['rows']],'repeats':1,'scope':'official wger 60: exact requester, path, method and expected response; 3 unmodified stock templates','identity_adapter':'Successful owner seed uses lowercase token scheme. Authenticated role uses canonical Token scheme; same-principal controls therefore retain authentication. Anonymous role equals source string so stock removeAuthIfNotChanged removes the header. Emitted request auth/path/status/body checked against independent replay. No YAML, view, model or authorization source changed.','scoring':'A real matched emitted request is ALERT or NO_ALERT. Selection rejection is NOT_SELECTED, never NORMAL. Other identity/response mismatch is fatal and no result is published.'})
    lock=load(ROOT/'run-manifest.json')
    assert lock['runner_sha256']==sha(Path(__file__).read_bytes())
    assert lock['preflight_sha256']==sha((ROOT/'preflight.json').read_bytes())
    assert lock['template_sha256']=={k:sha(v.encode()) for k,v in templates.items()}
    return pre,lock
def set_role(row):
    role=load(ROOT/'cases'/row['case_id']/'role-private.json')
    r=api('/api/updateAuthInRole',{'roleName':'ATTACKER_TOKEN_ALL','index':0,'authAutomationType':'HARDCODED','authParamData':[{'where':'HEADER','key':'Authorization','value':role['value']}],'reqData':None,'apiCond':{},'recordedLoginFlowInput':None})
    selected=r['selectedRole']['authWithCondList'][0]
    assert selected['headerKVPairs']=={}
    with (ROOT/'role-history-private.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps({'at_utc':utc(),'case_group':row['role_group'],'value_sha256':sha(role['value'].encode()),'selectedRole':r['selectedRole']})+'\n')
def start(row):
    folder=ROOT/'cases'/row['case_id']; label='AP-EYE OFFICIAL60 20261015 '+row['case_id']
    if (folder/'completed.json').exists():return None
    if (folder/'started.json').exists():return load(folder/'started.json')['run_id']
    if (folder/'start-intent.json').exists():raise RuntimeError('Ambiguous start '+row['case_id'])
    har=folder/'traffic.har';assert sha(har.read_bytes())==row['har_sha256']
    if not (folder/'collection.json').exists():
        if (folder/'collection-intent.json').exists():raise RuntimeError('Ambiguous collection '+row['case_id'])
        save(folder/'collection-intent.json',{'name':label,'at_utc':utc()})
        c=api('/api/createCollection',{'collectionName':label})['apiCollections'][0]['id']
        save(folder/'collection.json',{'collection_id':c,'name':label,'at_utc':utc()})
    c=load(folder/'collection.json')['collection_id']
    if not (folder/'upload.json').exists():
        r=api('/api/uploadHar',{'apiCollectionId':c,'harString':har.read_text(encoding='utf-8')});assert not r.get('harErrors')
        inv=api('/api/fetchApiInfosForCollection',{'apiCollectionId':c})
        assert len(inv.get('apiInfoList',[]))==1
        save(folder/'upload.json',{'collection_id':c,'har_sha256':row['har_sha256'],'inventory_size':1,'at_utc':utc()})
    config=load(ROOT.parent/'akto-baseline-20261010-full/config.json')
    config.update(apiCollectionId=c,testName=label)
    assert config['selectedTests']==TEMPLATES and not config['sendSlackAlert']
    save(folder/'effective-config.json',config)
    save(folder/'start-intent.json',{'at_utc':utc(),'config_sha256':sha((folder/'effective-config.json').read_bytes())})
    result=api('/api/startTest',config);rid=result['testingRunHexId'];assert len(rid)==24 and all(x in '0123456789abcdef' for x in rid)
    save(folder/'started.json',{'run_id':rid,'collection_id':c,'at_utc':utc()})
    return rid
def capture(row):
    folder=ROOT/'cases'/row['case_id'];started=load(folder/'started.json');rid=started['run_id']
    raw=mongo("var r=d.testing_run.findOne({_id:ObjectId('"+rid+"')});var s=d.testing_run_result_summaries.findOne({testingRunId:r._id});print(EJSON.stringify({parent_run:r,summary:s,run_config:d.testing_run_config.findOne({_id:r.testIdConfig}),results:s?d.testing_run_result.find({testRunResultSummaryId:s._id}).toArray():[]}))")
    if not raw['summary'] or raw['summary']['state']!='COMPLETED':return False
    assert raw['parent_run']['state']=='COMPLETED'
    assert oid(raw['summary']['testingRunId'])==rid
    assert raw['parent_run']['testingEndpoints']['apiCollectionId']==started['collection_id']
    assert set(raw['run_config']['testSubCategoryList'])==set(TEMPLATES)
    assert len(raw['results'])==3 and {x['testSubType'] for x in raw['results']}==set(TEMPLATES)
    raw['captured_at_utc']=utc()
    if not (folder/'mongo-evidence.json').exists():save(folder/'mongo-evidence.json',raw)
    role=load(folder/'role-private.json');replay=load(folder/'replay.json');checks=[]
    for r in raw['results']:
        assert len(r['testResults'])==1,(row['case_id'],'non-single template result')
        child=r['testResults'][0];errors=child.get('errors',[]);message=child.get('message')
        if message:
            m=json.loads(message) if isinstance(message,str) else message
            # Akto stores the actual emitted request and response together.
            req=m['request'];resp=m['response'];headers=req['headers']
            if isinstance(headers,str):headers=json.loads(headers)
            h={k.lower():v for k,v in headers.items()};auth=h.get('authorization')
            if isinstance(auth,list):assert len(auth)==1;auth=auth[0]
            path=urlsplit(req['url']).path
            body=resp['body'];body=json.loads(body) if isinstance(body,str) else body
            status=int(resp['statusCode'])
            exact=(auth==role['expected_auth'] and req['method']=='GET' and path==row['path'] and not urlsplit(req['url']).query and status==replay['status'] and body==replay['body'])
            check={'template':r['testSubType'],'result_id':oid(r['_id']),'stage':'ALERT' if r['vulnerable'] else 'NO_ALERT','exact_case_request_and_response':exact,'actual_auth_sha256':sha(auth.encode()) if auth is not None else None,'actual_path':path,'actual_status':status,'message_keys':list(m)}
            checks.append(check)
            if not exact:
                save(folder/'identity-mismatch.json',check)
                raise RuntimeError('Emitted request mismatch '+row['case_id']+' '+r['testSubType']+' (raw evidence retained)')
        else:
            assert errors and any('api_selection_filters' in str(e) for e in errors),(row['case_id'],'unclassified missing request',errors)
            checks.append({'template':r['testSubType'],'result_id':oid(r['_id']),'stage':'NOT_SELECTED','reason':errors,'message_absent':True})
    save(folder/'completed.json',{'run_id':rid,'summary_id':oid(raw['summary']['_id']),'state':'COMPLETED','at_utc':utc(),'raw_sha256':sha((folder/'mongo-evidence.json').read_bytes()),'checks':checks})
    print(json.dumps({'case_id':row['case_id'],'state':'VERIFIED','stages':{x['template']:x['stage'] for x in checks}}),flush=True)
    return True
def main():
    args=argparse.ArgumentParser();args.add_argument('--cases',nargs='*');opt=args.parse_args()
    pre,lock=freeze();groups=defaultdict(list)
    for row in pre['rows']:
        if not opt.cases or row['case_id'] in opt.cases:groups[tuple(row['role_group'])].append(row)
    for group,rows in groups.items():
        pending=[r for r in rows if not (ROOT/'cases'/r['case_id']/'completed.json').exists()]
        if not pending:continue
        set_role(pending[0]);inflight=[]
        for row in pending:
            start(row);inflight.append((row,time.monotonic()))
            if len(inflight)>=4:
                while inflight:
                    inflight=[(r,t) for r,t in inflight if not capture(r)]
                    assert all(time.monotonic()-t<600 for r,t in inflight),'Scanner timeout'
                    if inflight:time.sleep(2)
        while inflight:
            inflight=[(r,t) for r,t in inflight if not capture(r)]
            assert all(time.monotonic()-t<600 for r,t in inflight),'Scanner timeout'
            if inflight:time.sleep(2)
    print(json.dumps({'complete':sum((ROOT/'cases'/r['case_id']/'completed.json').exists() for r in pre['rows']),'total':60}),flush=True)
if __name__=='__main__':main()
