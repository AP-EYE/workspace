"""Verify saved execution evidence and freeze reusable case labels offline."""
import hashlib,json,subprocess
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]; DIR=ROOT/'validation'; OUT=DIR/'evidence'
v=json.loads((OUT/'vampi-http.json').read_text()); w=json.loads((OUT/'wger-http.json').read_text()); m=json.loads((OUT/'memos-http.json').read_text())
assert v['count']==40 and v['violations']==4
assert w['count']==80 and set(r['version'] for r in w['cases'])=={'2.4','2.5'}
assert w['violations']==14 and w['excluded']==8
assert m['count']==36 and m['violations']==8
log=(OUT/'wger-public-tests.log').read_text(encoding='utf8')
assert 'Ran 8 tests' in log and '\nOK\n' in log
gold=[]; excluded=[]
for app,result,use in [('VAmPI',v,'functional regression'),('wger',w,'real application evaluation'),('Memos',m,'real application evaluation')]:
    for n,row in enumerate(result['cases'],1):
        entry={'case_id':f'{app}-{n:03}', 'app':app,'use':use,**row}
        if app=='wger' and '/mealitem/' in row['path']:
            entry['exclusion']='entire route excluded: positive responses fail upstream JSON serialization; do not use only its successful negatives'
            excluded.append(entry); continue
        assert isinstance(row['gold_bola'],bool)
        entry['gold_label']='BOLA' if row['gold_bola'] else 'NORMAL'
        # These are independent policy labels, not AP-EYE/Akto predictions.
        entry['detector_verdict']=None
        gold.append(entry)
assert len(gold)==136 and len(excluded)==20
(DIR/'cases.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in gold),encoding='utf8')
(DIR/'excluded.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in excluded),encoding='utf8')
audit=json.loads((OUT/'candidate-audit.json').read_text(encoding='utf8'))
for repo in ('VAmPI','Memos','BolaZ','BACScan','MusicWebsite','Mall','IceCMS','BookStore','OnlineExam'):
    subprocess.check_call(['git','-C',str(ROOT/'upstream'/repo),'diff','--exit-code'],stdout=subprocess.DEVNULL)
    subprocess.check_call(['git','-C',str(ROOT/'upstream'/repo),'diff','--cached','--exit-code'],stdout=subprocess.DEVNULL)
summary={'executed_http_requests':156,'upstream_public_tests_passed':8,'usable_cases':len(gold),'real_app_cases':96,'functional_regression_cases':40,'labels':dict(Counter(r['gold_label'] for r in gold)),'real_app_labels':dict(Counter(r['gold_label'] for r in gold if r['use']=='real application evaluation')),'actual_server_errors':8,'whole_route_excluded_cases':20,'independent_applications':2,'independent_positive_causes':'wger two CVE families + Memos one observed visibility-override cause; endpoint/query/subject variations are not independent vulnerabilities','readiness_decisions':audit['decision'],'not_run':['Akto full scanner','AP-EYE full scanner','BolaZ full runtime','remaining BACScan apps/paper cases','explicit recipient-specific sharing'],'scoring_boundary':'NORMAL includes allowed reads and safe denial; record those separately for normal-type false-positive rates. A server error is not a correct normal verdict. No detector performance was measured.'}
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
files=[p for p in DIR.rglob('*') if p.is_file() and '.venv' not in p.parts and p.name!='manifest.json']
manifest={str(p.relative_to(DIR)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}
(OUT/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
print(json.dumps(summary,ensure_ascii=False,indent=2))
