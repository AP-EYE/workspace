"""Read-only fixed #214 cases against a temporary code copy, without inference."""
import json,subprocess
from pathlib import Path
code=r'''
import hashlib,inspect,json
from ap_eye.collector import session,session_summary,exact_search,value_relations
from ap_eye.inventory.store import connect
from ap_eye.collector.session import es_search,group_session
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import prepare_session_input,session_refs,input_facts,ANALYZER_VERSION
def snapshot():
 with connect() as c:
  return c.execute("SELECT id,kind,at,payload FROM ops_records WHERE (kind='analysis' AND id LIKE 'issue214-eval-%%') OR (kind='stage2_job' AND payload->>'analysis_id' LIKE 'issue214-eval-%%') ORDER BY at,id").fetchall()
before=snapshot()
search=es_search('filebeat-eval-issue214-20261126',strict=True)
report=[]
for row in sorted((r for r in before if r['kind']=='analysis'),key=lambda r:r['id']):
 p=row['payload'];events=group_session(search,p['anchor_request_id'],through_anchor=True)
 prepared=prepare_session_input(p['result'],events=events)
 summary=prepared['session'];payload=json.dumps(prepared,ensure_ascii=False)
 assert events[-1]['anchor']
 assert 'hmac:' not in payload
 assert len(payload.encode())<=32768
 report.append({'case':row['id'],'events':len(events),'retained':len(summary['events']),
                'relations':len(summary.get('relations',{}).get('items',[])),
                'relation_kind':session_refs(summary).get('ev:session:relations'),
                'authorization_refs':sum(kind=='authorization' for kind in session_refs(summary).values()),
                'log_facts':input_facts(prepared),
                'bytes':len(payload.encode()),'summary_sha256':hashlib.sha256(payload.encode()).hexdigest()})
assert before==snapshot()
print(json.dumps({'analyzer_version':ANALYZER_VERSION,'cases':report,'records_unchanged':True,'model_calls':0,
 'code_sha256':{m.__name__:hashlib.sha256(inspect.getsource(m).encode()).hexdigest() for m in (session,session_summary,exact_search,value_relations)}},ensure_ascii=False,indent=2))
'''
result=json.loads(subprocess.check_output(['docker','exec','-e','PYTHONPATH=/tmp/issue280','-w','/tmp/issue280','ap-eye-service-ops-1','python','-c',code],text=True,encoding='utf-8'))
expected=[8,25,8,9,4,3]
print('Observed event counts:', [r['events'] for r in result['cases']])
assert [r['events'] for r in result['cases']]==expected
assert result['cases'][-1]['log_facts']=={'identity':'anonymous','access':'blocked'}
path=Path('docs/research/2026-12-01-app-independent-context/evidence.json')
path.parent.mkdir(parents=True,exist_ok=True)
path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps(result,ensure_ascii=False,indent=2))
