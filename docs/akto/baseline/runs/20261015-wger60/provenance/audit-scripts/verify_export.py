"""Independent raw-result audit, exact postflight replay, allowlist-only public export."""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv, hashlib, json, re, shutil, subprocess, sys
from urllib.parse import urlsplit
from prepare import ROOT, HOSTS, IMAGES, load, save, sha, get, cmd, utc

PUBLIC=ROOT.parents[1]/'team_hub/outputs/official-wger60-20261015'
REF='6909e77d8765c4dbcfdc979c549335b033a19daa'
PRREF='16dbf33def95ea73bfa07d16fd98d1957e18f927'
AKTOREF='5fe41695d196528a2b75e981dd783c3c0d92ea30'
def oid(v):return v['$oid'] if isinstance(v,dict) else v
def write(p,v):
    p.parent.mkdir(parents=True,exist_ok=True)
    if isinstance(v,str):p.write_text(v,encoding='utf-8')
    else:p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def csvwrite(p,rows):
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def jsonl(p,rows):write(p,''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
def main():
    pre=load(ROOT/'preflight.json');lock=load(ROOT/'run-manifest.json')
    assert sha((ROOT/'run.py').read_bytes())==lock['runner_sha256']
    assert sha((ROOT/'preflight.json').read_bytes())==lock['preflight_sha256']
    assert sha((ROOT/'prepare.py').read_bytes())==pre['prepare_sha256']
    official=[json.loads(s) for s in (ROOT/'official-source/cases.jsonl').read_text().splitlines()]
    lines={r['case_id']:i+1 for i,r in enumerate(official)}
    official=[r for r in official if r['app']=='wger'];assert len(official)==60
    assert {r['case_id'] for r in official}==set(lock['cases'])=={r['case_id'] for r in pre['rows']}
    assert len(list((ROOT/'cases').glob('*/completed.json')))==60,'NO_EXPORT: incomplete run'
    assert not list((ROOT/'cases').glob('*/identity-mismatch.json')),'NO_EXPORT: identity mismatch'
    preby={r['case_id']:r for r in pre['rows']}
    results=[];evidence=[];postflight=[];runids=set();resultids=set();template_counts=defaultdict(Counter)
    for c in official:
        cid=c['case_id'];f=ROOT/'cases'/cid;r=load(f/'mongo-evidence.json');start=load(f/'started.json');done=load(f/'completed.json');role=load(f/'role-private.json');p=preby[cid]
        assert sha((f/'mongo-evidence.json').read_bytes())==done['raw_sha256']
        assert sha((f/'traffic.har').read_bytes())==p['har_sha256']
        assert sha((f/'replay.json').read_bytes())==p['replay_sha256']
        assert sha((f/'source.json').read_bytes())==p['source_sha256']
        rid=oid(r['parent_run']['_id']);sid=oid(r['summary']['_id'])
        assert rid==start['run_id']==done['run_id']==oid(r['summary']['testingRunId'])
        assert sid==done['summary_id'] and rid not in runids;runids.add(rid)
        assert r['parent_run']['state']==r['summary']['state']=='COMPLETED'
        assert r['parent_run']['testingEndpoints']['apiCollectionId']==start['collection_id']==load(f/'collection.json')['collection_id']
        assert len(r['results'])==3 and set(r['run_config']['testSubCategoryList'])==set(lock['templates'])
        cfg=load(f/'effective-config.json');assert cfg['apiCollectionId']==start['collection_id'] and cfg['selectedTests']==lock['templates']
        replay=load(f/'replay.json');assert replay['status']==c['status'] and replay['body']==c['response']
        # Repeat each original request after measurement. The detector never sets gold.
        name,port=HOSTS[c['version']]
        response=get(f'http://127.0.0.1:{port}'+c['path'],role['expected_auth'],cid)
        assert response['status']==c['status'] and response['body']==c['response'],(cid,'postflight drift')
        postflight.append({'case_id':cid,'method':'GET','path':c['path'],'requester':c['requester'],'status':response['status'],'body':response['body'],'exact_official_match':True,'at_utc':response['at_utc']})
        stages={};typed=[]
        for item in r['results']:
            tid=item['testSubType'];iid=oid(item['_id']);assert iid not in resultids;resultids.add(iid)
            assert oid(item['testRunResultSummaryId'])==sid
            assert oid(item['testRunId'])==sid  # This Akto version stores summary ID here.
            assert item['apiInfoKey']['apiCollectionId']==start['collection_id']
            assert len(item['testResults'])==1
            child=item['testResults'][0];errors=child.get('errors') or [];message=child.get('message')
            actual=None
            if message:
                assert not errors and not child.get('requiresConfig')
                msg=json.loads(message) if isinstance(message,str) else message;req=msg['request'];resp=msg['response']
                headers=json.loads(req['headers']) if isinstance(req['headers'],str) else req['headers']
                h={k.lower():v for k,v in headers.items()}
                ah=h.get('authorization');ah=ah[0] if isinstance(ah,list) else ah
                u=urlsplit(req['url']);body=json.loads(resp['body']) if isinstance(resp['body'],str) else resp['body']
                assert req['method']=='GET' and u.path==c['path'] and not u.query and not req.get('queryParams')
                assert ah==role['expected_auth'],(cid,'actual principal mismatch')
                assert int(resp['statusCode'])==c['status'] and body==c['response'],(cid,'actual response mismatch')
                stage='ALERT' if item['vulnerable'] else 'NO_ALERT'
                actual={'method':'GET','path':u.path,'authorization_present':ah is not None,'authenticated_principal':c['requester'],'response_status':resp['statusCode'],'response_body':body,'matches_official_requester_and_response':True}
            else:
                assert errors and errors[0]=='Request API failed to satisfy api_selection_filters block, skipping execution'
                assert not item['vulnerable']
                stage='NOT_SELECTED'
            stages[tid]=stage;template_counts[tid][stage]+=1
            typed.append({'template_id':tid,'result_id':iid,'stage':stage,'errors':errors,'replay_message_present':bool(message),'actual':actual,'raw_vulnerable':item['vulnerable'],'start_timestamp_utc':item.get('startTimestamp'),'end_timestamp_utc':item.get('endTimestamp')})
        assert set(stages)==set(lock['templates'])
        claim={x['template']:x['stage'] for x in done['checks']};assert stages==claim
        stage='ALERT' if 'ALERT' in stages.values() else 'NO_ALERT' if 'NO_ALERT' in stages.values() else 'NOT_SELECTED'
        truth=c['gold_label'];score=('TP' if truth=='BOLA' else 'FP') if stage=='ALERT' else ('FN_EXECUTED' if truth=='BOLA' else 'TN') if stage=='NO_ALERT' else ('FN_NOT_SELECTED' if truth=='BOLA' else 'NA_NOT_SELECTED')
        officialurl=f'https://github.com/AP-EYE/workspace/blob/{REF}/docs/dataset/validation-2026-10-06/cases.jsonl#L{lines[cid]}'
        result={'case_id':cid,'version':c['version'],'requester':c['requester'],'owner':c.get('owner',''), 'method':'GET','path':c['path'],'operation':'DETAIL' if 'owner' in c else 'LIST','gold_label':truth,'official_http_status':c['status'],'akto_stage':stage,'akto_verdict':{'ALERT':'BOLA','NO_ALERT':'무경고','NOT_SELECTED':'미검사'}[stage],'comparison':score,'REPLACE_AUTH_TOKEN':stages['REPLACE_AUTH_TOKEN'],'FUZZ_USER_ID':stages['FUZZ_USER_ID'],'ADD_USER_ID':stages['ADD_USER_ID'],'run_id':rid,'summary_id':sid,'collection_id':start['collection_id'],'raw_sha256':done['raw_sha256'],'original_case_source':officialurl,'evidence_file':'evidence/cases/'+cid+'.json'}
        results.append(result)
        ev={'case':result,'gold_source':{k:v for k,v in c.items() if k!='detector_verdict'},'independent_replay_before_scanner':{'status':replay['status'],'body':replay['body'],'at_utc':replay['at_utc'],'exact_official_match':True},'independent_replay_after_scanner':postflight[-1],'akto_run_state':'COMPLETED','akto_start_timestamp_utc':r['summary']['startTimestamp'],'akto_end_timestamp_utc':r['summary']['endTimestamp'],'source_principal':p['source_principal'],'identity_adapter':lock['identity_adapter'],'template_results':typed,'private_raw_sha256':done['raw_sha256'],'private_har_sha256':p['har_sha256'],'extraction':'Allowlist fields only. Credentials, cookies, raw headers and user email omitted. Synthetic response bodies retained.'}
        evidence.append(ev)
    counts=Counter(x['comparison'] for x in results);assert sum(counts.values())==60
    sys.path.insert(0,str(ROOT/'pr22-source/docs/akto/baseline'));import compute_results
    src=list(csv.DictReader((ROOT/'pr22-source/docs/akto/baseline/answer-key.csv').open(encoding='utf-8-sig')))
    src=[r for r in src if r['앱']=='wger'];assert len(src)==60
    by={r['case_id']:r for r in results}
    for row in src:
        cid=row['근거'].rsplit('#',1)[-1];v=by[cid]
        assert row['객체/엔드포인트']==v['path'] and row['버전/모드']==v['version']
        assert compute_results.normalize_gt(row[compute_results.GT_COL])==('BOLA' if v['gold_label']=='BOLA' else '정상')
        row['Akto판정']={'ALERT':'BOLA','NO_ALERT':'정상','NOT_SELECTED':'미검사'}[v['akto_stage']]
        row['근거']=v['original_case_source']+' ; '+v['evidence_file']
        row['비고']+='; case_id='+cid+'; run_id='+v['run_id']+'; stage='+v['akto_stage']
        if v['comparison']=='FP':row['비고']+='; same-principal control: request-level FP, not an independently confirmed product defect'
    stats=compute_results.evaluate(src)
    assert stats['미입력']==0 and stats['TP']==counts['TP'] and stats['TN']==counts['TN'] and stats['오탐']==counts['FP'] and stats['놓침']==counts['FN_EXECUTED']+counts['FN_NOT_SELECTED']
    images={name:cmd('docker','inspect','--format','{{.Image}}',name).strip() for name,_ in HOSTS.values()}
    assert all(images[name]==IMAGES[version] for version,(name,_) in HOSTS.items())
    for name,digest in [('ap-eye-akto-wger-v1785-akto-api-security-dashboard-1','sha256:9d29015de04c11ad715e75fd23fb82cd35db1452f92ab43ae7a3b3fef09c6f64'),('ap-eye-akto-wger-v1785-akto-api-security-testing-1','sha256:a53205e44f55feb3f7e00d963cb591c66f34c32d9ec3c3d10a4bfa4b2e7157e3')]:
        images[name]=cmd('docker','inspect','--format','{{.Image}}',name).strip();assert images[name]==digest
    import run
    assert {k:sha(v.encode()) for k,v in run.live_templates().items()}==lock['template_sha256']
    PUBLIC.mkdir(parents=True,exist_ok=True)
    for ev in evidence:write(PUBLIC/'evidence/cases'/f"{ev['case']['case_id']}.json",ev)
    csvwrite(PUBLIC/'wger60-results.csv',results);csvwrite(PUBLIC/'wger60-for-pr22.csv',src)
    jsonl(PUBLIC/'evidence/all-cases.jsonl',evidence);jsonl(PUBLIC/'evidence/postflight-replay.jsonl',postflight)
    summary={'status':'COMPLETE_AND_VERIFIED','at_utc':utc(),'cases':60,'gold':dict(Counter(c['gold_label'] for c in official)),'case_stages':dict(Counter(r['akto_stage'] for r in results)),'comparison':dict(counts),'template_stages':{k:dict(v) for k,v in template_counts.items()},'pr22_scorer_head':PRREF,'pr22_exact_scorer_stats':stats,'interpretation':'Request-level 60-case adapter protocol; same-principal controls are included. Precision is not an unqualified product-quality estimate. Normal cases skipped by Akto remain NA, never TN. Positive skips are end-to-end FN, not execution-stage FN.'}
    write(PUBLIC/'summary.json',summary)
    write(PUBLIC/'provenance/run-manifest.json',lock);write(PUBLIC/'provenance/preflight.json',pre);write(PUBLIC/'provenance/image-digests.json',images)
    for name in ['prepare.py','run.py','verify_export.py']:
        dest=PUBLIC/'provenance/audit-scripts'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,dest)
    for name in ['wger_bootstrap.py','wger_nutrition_probe.py','wger_list_probe.py']:
        dest=PUBLIC/'provenance/fixture-scripts'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/'official-source/scripts'/name,dest)
    shutil.copyfile(ROOT/'pr22-source/docs/akto/baseline/compute_results.py',PUBLIC/'provenance/pr22-compute_results.py')
    old=load(ROOT.parents[1]/'team_hub/outputs/reply-evidence-20261015-134448/verified-evidence.json')
    historical={k:old[k] for k in ['checked_at_kst','cases','raw_template_records','raw_hash_matches_with_published_local_score_rows','stage_counts','replace_token_skips_by_operation_and_derived_gold','comparison_errors','representative_records','environment','memos_screenshot_review']}
    historical['scope']='Historical expansion ONLY. Separate from official60 measured on 2026-10-15; its derived gold still awaited human approval.'
    for record in historical['representative_records']:
        raw=ROOT.parents[1]/record['source_relative_to_project'];assert sha(raw.read_bytes())==record['source_sha256']
    write(PUBLIC/'evidence/historical-expansion-audit.json',historical)
    gate={'status':'PASS','at_utc':utc(),'official_ids_exact':60,'original_gold_unchanged':60,'preflight_exact_http_and_json':60,'postflight_exact_http_and_json':60,'unique_akto_run_ids':len(runids),'unique_template_result_ids':len(resultids),'raw_hash_and_link_checks':60,'executed_request_identity_path_status_body_verified':sum(x['akto_stage']!='NOT_SELECTED' for x in results),'skipped_cases_with_explicit_filter_rejection':sum(x['akto_stage']=='NOT_SELECTED' for x in results),'unknown_or_missing_results':0,'tbd_in_wger_handoff':0,'unmodified_templates':3,'images_match_pins':True,'independent_pr22_scorer_agrees':True,'human_independent_review':'Not performed; no claim of peer approval','scope':'This gate validates evidence integrity and complete case correspondence, not a desirable detector score or generalization.'}
    write(PUBLIC/'quality-gate.json',gate)
    print(json.dumps(summary,ensure_ascii=False,indent=2));print('EXPORT_PASS',PUBLIC)
if __name__=='__main__':main()
