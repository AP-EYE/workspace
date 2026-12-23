"""Independent aggregation and raw alert review for a paired Akto rerun."""
import argparse,collections,csv,gzip,hashlib,json,sys
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from urllib.request import Request,urlopen
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1];P=HERE/'private'
sys.path[:0]=[str(HERE),str(ROOT/'outputs/issue335-full-20261217')]
import run_full_akto as old
from bootstrap import STOCK
import verify_all_probe_alerts as previous
sys.path.insert(0,str(previous.STUDY))
from verify_saved_probe_roles import signing_keys,verified_subject

def parse(v):
    if isinstance(v,str):
        try:return json.loads(v)
        except ValueError:return {}
    return v or {}
def headers(v):return {k.lower():x for k,x in parse(v).items()}
def token_snapshot():
    r=next(r for r in json.loads((P/'roles-before.json').read_text())['testRoles'] if r['name']=='ATTACKER_TOKEN_ALL')
    out={}
    for c in r['authWithCondList']:
        app=c.get('headerKVPairs',{}).get('x-ap-eye-app')
        if app:out[app]=next(x['value'] for x in c['authMechanism']['authParams'] if x['key'].lower()=='authorization')
    assert set(out)==set(old.PORTS)
    return out
def get_profile(token):
    with urlopen(Request('http://127.0.0.1:58103/api/profile',headers={'Authorization':token}),timeout=20) as r:
        assert r.status==200
        return json.load(r)['user']['username']
def scalar(v):return v[0] if isinstance(v,list) and v else v
def owners(app,api,b):
    if app in ['crapi','vulnshop']:return previous.response_owners(app,api,b)
    if app=='vuln-bank':
        if '/merchant_id/' in api:return [b.get('merchant_id')] if b.get('payments') else None
        return [(b.get('payment') or {}).get('merchant_id')]
    return None

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--partial',action='store_true');opt=ap.parse_args()
    inputs={r['request_id']:r for r in old.items(old.DATA/'development-input.jsonl.gz')}
    truth={r['request_id']:r for r in old.items(old.DATA/'development-truth.jsonl.gz')}
    policy=json.loads((old.DATA/'policy-observation-config.json').read_text())
    stock=STOCK
    groups={'baseline':stock,'mid':stock+['APEYE383_MID_NO_PRIVATE_GATE'],
            'owner':stock+['APEYE383_OWNER_REQ','APEYE383_OWNER_RESP2'],
            'policy':stock+['APEYE383_OWNER_REQ','APEYE383_OWNER_RESP2_POLICY'],
            'improved_only':['APEYE383_OWNER_REQ','APEYE383_OWNER_RESP2_POLICY']}
    secret,public,fingerprint=signing_keys('crapi-identity','ap-eye-dataset214-vulnshop-1')
    expected_tokens=token_snapshot()
    dvactor=get_profile(expected_tokens['dvapi'])
    classifications={};template_stats=collections.Counter();reasons=collections.Counter()
    rows={};old_agreement=collections.Counter();case_metadata={}
    for path in sorted(P.glob('results-*.json')):
        result=json.loads(path.read_bytes());start=result['group']
        raw=json.loads(gzip.decompress((P/f'evidence-{start:04d}.json.gz').read_bytes()))
        for b in result['batches']:
            orig=json.loads((ROOT/'outputs/issue335-full-20261217/private'/f'batch-{b:04d}.json').read_bytes())
            for rid in orig['selected']:case_metadata[rid]={'batch':b,'imported':rid in orig['sample_index'].values()}
            for rr in orig['baseline']['results']:
                new=next((x for x in result['rows'] if x['rid']==rr['case_id'] and x['template']==rr['template']),None)
                assert new is not None
                a='A' if any(t['vulnerable'] for t in rr['tests']) else 'N' if any(t['emitted'] for t in rr['tests']) else 'S'
                z='A' if any(t['alert'] for t in new['tests']) else 'N' if any(t['emitted'] for t in new['tests']) else 'S'
                old_agreement[a,z]+=1
        for rr in result['rows']:
            assert (rr['rid'],rr['template']) not in rows
            rows[rr['rid'],rr['template']]=rr
        for rr in raw:
            t=rr['testSubType'].removeprefix('R383_')
            for ci,c in enumerate(rr.get('testResults') or []):
                if not c.get('vulnerable'):continue
                source=parse(c.get('originalMessage'));probe=parse(c.get('message'))
                oh=headers(source.get('requestHeaders'));nh=headers(probe.get('request',{}).get('headers'))
                rid=oh.get('x-ap-eye-case-id');assert (rid,t) in rows
                case=inputs[rid];app=case['app'];api=case['api_id']
                assert nh.get('x-ap-eye-app')==app
                body=parse(probe.get('response',{}).get('body'));status=probe.get('response',{}).get('statusCode')
                rule=policy.get(app,{}).get('owners',{}).get(api)
                category='unverified';reason='insufficient_evidence'
                auth=nh.get('authorization')
                if probe.get('request',{}).get('method')!='GET' or status!=200:
                    reason='method_or_status'
                elif not rule or not rule['owner_only']:
                    if rule or truth[rid]['truth_status']=='allowed_public_read':
                        category='false_alert';reason='public_object'
                elif app in ['crapi','vulnshop']:
                    try:
                        subject=verified_subject(auth,app,secret,public)
                        own=owners(app,api,body)
                        if own and all(v is not None for v in own):
                            category='confirmed_bola' if any(str(v)!=str(subject) for v in own) else 'false_alert'
                            reason='signed_actor_vs_object_owner'
                    except Exception:reason='identity_or_owner_unverified'
                elif app=='dvapi':
                    rawq=probe['request'].get('queryParams')
                    q=parse(rawq) or (parse_qs(rawq) if isinstance(rawq,str) else {})
                    target=scalar(q.get('username')) or scalar(parse_qs(urlsplit(probe['request']['url']).query).get('username'))
                    if auth==expected_tokens[app] and target and body.get('note'):
                        category='confirmed_bola' if str(target)!=str(dvactor) else 'false_alert'
                        reason='authenticated_profile_vs_note_query'
                elif app=='vuln-bank':
                    actor=(body.get('debug_info',{}).get('looked_up_by_merchant') or {}).get('id')
                    own=owners(app,api,body)
                    if auth==expected_tokens[app] and actor is not None and own and all(v is not None for v in own):
                        category='confirmed_bola' if any(str(v)!=str(actor) for v in own) else 'false_alert'
                        reason='server_authenticated_merchant_vs_payment_owner'
                classifications.setdefault((rid,t),[]).append(category)
                template_stats[t,category]+=1;reasons[reason]+=1
    for (rid,t),r in rows.items():
        assert sum(x['alert'] for x in r['tests'])==len(classifications.get((rid,t),[]))
    imported={rid for rid,meta in case_metadata.items() if meta['imported']}
    assert len(rows)==len(imported)*9
    if not opt.partial:assert len(case_metadata)==7929 and len(imported)==7528 and len(rows)==67752
    report={'complete':not opt.partial,'source_count':len(case_metadata),'imported':len(imported),'result_rows':len(rows),
            'template_classification':{str(k):v for k,v in template_stats.items()},'audit_reasons':dict(reasons),
            'old_baseline_agreement':{str(k):v for k,v in old_agreement.items()},'groups':{},'by_api':{}}
    known={ (inputs[rid]['app'],inputs[rid]['api_id']) for rid in case_metadata if truth[rid]['truth_status']=='confirmed_exposure'}
    report['known_exposure_paths']=len(known)
    report['known_exposure_source_count']=sum(truth[rid]['truth_status']=='confirmed_exposure' for rid in case_metadata)
    for g,templates in groups.items():
        counts=collections.Counter();paths=set();byapi=collections.defaultdict(collections.Counter)
        for rid in imported:
            vals=[rows[rid,t] for t in templates]
            labels=[c for t in templates for c in classifications.get((rid,t),[])]
            state='alert' if labels else 'tested_no_alert' if any(x['emitted'] for v in vals for x in v['tests']) else 'skipped'
            key=(inputs[rid]['app'],inputs[rid]['api_id'])
            counts[state]+=1;byapi[key][state]+=1
            for label in set(labels):
                counts[label+'_cases']+=1;byapi[key][label+'_cases']+=1
            if 'confirmed_bola' in labels:paths.add(key)
            if 'confirmed_bola' in labels and 'false_alert' in labels:counts['mixed_cases']+=1
        counts['confirmed_paths']=len(paths)
        report['groups'][g]=dict(counts)
        report['by_api'][g]={str(k):dict(v) for k,v in byapi.items()}
    shared=ROOT/'outputs/issue339-share-20261221/private-share/files/01_339_7929/cases_339.csv'
    with shared.open(encoding='utf-8-sig',newline='') as f:public_index={(int(x['batch']),int(x['entry_1based'])):x['row_id'] for x in csv.DictReader(f)}
    pub_ids={}
    for b in {m['batch'] for m in case_metadata.values()}:
        original=json.loads((ROOT/'outputs/issue335-full-20261217/private'/f'batch-{b:04d}.json').read_bytes())
        for i,rid in enumerate(original['selected'],1):pub_ids[rid]=public_index[b,i]
    outname='partial-cases.csv' if opt.partial else 'cases.csv'
    with (HERE/outname).open('w',newline='',encoding='utf-8-sig') as f:
        fields=['row_id','app','api_id','original_truth','imported']+[g+'_'+s for g in groups for s in ['state','confirmed','false_alert','unverified']]
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for rid in sorted(case_metadata,key=lambda rid:int(pub_ids[rid])):
            record={'row_id':pub_ids[rid],'app':inputs[rid]['app'],'api_id':inputs[rid]['api_id'],'original_truth':truth[rid]['truth_status'],'imported':int(rid in imported)}
            for g,ts in groups.items():
                v=[rows[rid,t] for t in ts] if rid in imported else []
                labels=[c for t in ts for c in classifications.get((rid,t),[])]
                record[g+'_state']='not_imported' if rid not in imported else 'alert' if labels else 'tested_no_alert' if any(x['emitted'] for rr in v for x in rr['tests']) else 'skipped'
                for k,label in [('confirmed','confirmed_bola'),('false_alert','false_alert'),('unverified','unverified')]:
                    record[g+'_'+k]=int(label in labels)
            w.writerow(record)
    name='partial-audit.json' if opt.partial else 'audit.json'
    (HERE/name).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps({k:report[k] for k in ['complete','source_count','imported','result_rows','old_baseline_agreement','groups']},ensure_ascii=False),flush=True)
    with (P/'alert-classification.csv').open('w',newline='',encoding='utf8') as f:
        w=csv.writer(f);w.writerow(['source_id','template','child_index','classification'])
        for (rid,t),cs in classifications.items():
            for i,c in enumerate(cs):w.writerow([rid,t,i,c])
if __name__=='__main__':main()
