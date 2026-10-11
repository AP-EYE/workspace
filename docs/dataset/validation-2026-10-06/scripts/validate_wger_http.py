"""Validate all five advisory GET paths with real token authentication over HTTP."""
import html, json, re, subprocess, time
from pathlib import Path
import requests
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'validation/evidence'
OLD=ROOT/'docs/research/evaluation-datasets-2026-10-06/appendices/authz/real-app/scripts'
IMAGES={'2.4':'sha256:fd2302524d6fd7c2ddd647d1aa90d6848b98fe1e712906d49feab5ec88f3aaa9','2.5':'sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df'}
def cmd(*args):
    return subprocess.check_output(list(args),text=True,encoding='utf8',stderr=subprocess.PIPE)
rows=[]
for version,digest in IMAGES.items():
    name='apeye-validation-'+version.replace('.','')
    image='wger/server@'+digest
    try:
        cmd('docker','run','-d','--rm','--name',name,'-p','127.0.0.1:18752:8000','--entrypoint','tail','-e','DJANGO_DB_ENGINE=django.db.backends.sqlite3','-e','DJANGO_DB_DATABASE=/tmp/apeye-validation.sqlite3','-e','DJANGO_DB_USER=unused','-e','DJANGO_DB_PASSWORD=unused','-e','DJANGO_DB_HOST=localhost','-e','DJANGO_DB_PORT=5432','-e','DJANGO_DEBUG=True',image,'-f','/dev/null')
        cmd('docker','exec',name,'python3','manage.py','migrate','--noinput','--verbosity','0')
        for src,dst in [(OLD/'wger_nutrition_probe.py','nutrition.py'),(OLD/'wger_list_probe.py','list.py'),(Path(__file__).with_name('wger_bootstrap.py'),'bootstrap.py')]:
            cmd('docker','cp',str(src),name+':/tmp/'+dst)
        cmd('docker','exec',name,'python3','manage.py','shell','-c',"exec(open('/tmp/bootstrap.py').read())")
        fixture=json.loads(cmd('docker','exec',name,'cat','/tmp/fixture.json'))
        cmd('docker','exec','-d',name,'python3','manage.py','runserver','0.0.0.0:8000','--noreload')
        base='http://127.0.0.1:18752'
        for _ in range(100):
            try:
                r=requests.get(base+'/api/v2/nutritionplan/',timeout=2)
                if r.status_code!=500: break
            except requests.RequestException: pass
            time.sleep(.2)
        else: raise RuntimeError('HTTP startup failed')
        def get(path,requester,group):
            headers={} if requester=='anonymous' else {'Authorization':'Token '+('invalid' if requester=='invalid' else fixture[group+'_tokens'][requester])}
            response=requests.get(base+path,headers=headers,timeout=10)
            try: body=response.json()
            except ValueError:
                match=re.search(r'<th>Exception Value:</th>\s*<td><pre[^>]*>(.*?)</pre>',response.text,re.S)
                body={'non_json_error':html.unescape(match.group(1)) if match else 'non-JSON response', 'nutritional_values_type_in_trace':'NutritionalValues' in response.text}
            return response.status_code,body
        for requester in ('alice','bob','charlie','anonymous','invalid'):
            for owner,target in fixture['targets'].items():
                for endpoint in ('nutritionplan','meal','mealitem'):
                    path=f'/api/v2/{endpoint}/{target[endpoint]}/nutritional_values/'
                    status,body=get(path,requester,'nutrition')
                    expected=403 if requester in ('anonymous','invalid') else 200 if version=='2.4' or requester==owner else 404
                    if endpoint=='mealitem' and expected==200:
                        # Upstream returns a NutritionalValues dataclass directly
                        # to JSONRenderer. Record app error; never count as BOLA.
                        assert status==500 and body.get('nutritional_values_type_in_trace'),(version,path,status,body)
                        rows.append(dict(version=version,requester=requester,owner=owner,path=path,status=status,response=body,gold_bola=None,excluded_reason='upstream dataclass is not JSON serializable',family='CVE-2026-27839'))
                        continue
                    assert status==expected,(version,path,requester,status,body)
                    exposes=body.get('energy')==target['energy']
                    assert exposes==(expected==200),(path,body)
                    rows.append(dict(version=version,requester=requester,owner=owner,path=path,status=status,response=body,gold_bola=exposes and requester!=owner,policy='private owner-only',family='CVE-2026-27839'))
            for endpoint in ('repetitions-config','max-repetitions-config'):
                path='/api/v2/'+endpoint+'/'
                status,body=get(path,requester,'list')
                expected=403 if requester in ('anonymous','invalid') else 200
                assert status==expected,(path,requester,status,body)
                ids=[b['id'] for b in body.get('results',[])] if status==200 else []
                expected_ids=[v[endpoint] for v in fixture['list_gold'].values()] if version=='2.4' and status==200 else [fixture['list_gold'][requester][endpoint]] if requester in ('alice','bob') and status==200 else []
                assert sorted(ids)==sorted(expected_ids),(path,requester,ids,expected_ids)
                allowed=[fixture['list_gold'][requester][endpoint]] if requester in ('alice','bob') else []
                rows.append(dict(version=version,requester=requester,path=path,status=status,response=body,returned_ids=ids,allowed_ids=allowed,gold_bola=bool(set(ids)-set(allowed)),policy='own configs only',family='CVE-2026-27835'))
        print(version+' verified')
    except subprocess.CalledProcessError as exc:
        print(exc.stderr); raise
    finally:
        subprocess.run(['docker','stop',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        # Save partial evidence after each completed image for inspection/retry.
        (OUT/'wger-http.json').write_text(json.dumps(dict(scope='loopback HTTP, genuine DRF TokenAuthentication, official app views/ORM, synthetic fixture only; no detector',images=IMAGES,cases=rows,count=len(rows),violations=sum(r['gold_bola'] is True for r in rows),excluded=sum(r['gold_bola'] is None for r in rows)),indent=2),encoding='utf8')
print('advisory paths inspected: '+str(len(rows))+' requests; mealitem errors excluded from scoring')
