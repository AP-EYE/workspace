"""Run unchanged VAmPI handlers on loopback with disposable databases and real JWTs."""
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'validation/evidence'
SOURCE = ROOT / 'upstream/VAmPI'
rows = []
for mode in (1, 0):
    with tempfile.TemporaryDirectory(prefix='apeye-vampi-http-') as tmp:
        target = Path(tmp) / 'app'
        shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        # Repository database contains training data. Replace only that database
        # in our disposable copy; handler/authentication/policy source is unchanged.
        dbfile = target / 'database/database.db'
        if dbfile.exists(): dbfile.unlink()
        env = dict(os.environ, vulnerable=str(mode), tokentimetolive='600')
        launcher = "from config import vuln_app, db\nwith vuln_app.app.app_context(): db.create_all()\nvuln_app.run(host='127.0.0.1', port=18751, debug=False)"
        with (OUT / f'vampi-{mode}-server.log').open('w', encoding='utf8') as log:
            proc = subprocess.Popen([sys.executable, '-c', launcher], cwd=target, env=env, stdout=log, stderr=log)
            try:
                base = 'http://127.0.0.1:18751'
                for _ in range(100):
                    if proc.poll() is not None: raise RuntimeError('server exited; see log')
                    try:
                        if requests.get(base+'/books/v1', timeout=1).status_code == 200: break
                    except requests.RequestException: pass
                    time.sleep(.1)
                else: raise RuntimeError('server startup timeout')
                tokens = {}
                for name in ('alice', 'bob', 'charlie'):
                    password = os.urandom(16).hex()
                    r = requests.post(base+'/users/v1/register',json=dict(username=name,password=password,email=name+'@example.invalid'))
                    assert r.status_code == 200, r.text
                    r = requests.post(base+'/users/v1/login',json=dict(username=name,password=password))
                    assert r.status_code == 200 and 'auth_token' in r.json(), r.text
                    tokens[name] = {'Authorization':'Bearer '+r.json()['auth_token']}
                for owner in ('alice','bob'):
                    r=requests.post(base+'/books/v1',headers=tokens[owner],json={'book_title':owner+'-book','secret':'private-'+owner})
                    assert r.status_code==200, r.text
                subjects = dict(tokens, anonymous={}, invalid={'Authorization':'Bearer invalid'})
                for requester,headers in subjects.items():
                    for owner in ('alice','bob','missing'):
                        r=requests.get(base+'/books/v1/'+owner+'-book',headers=headers)
                        body=r.json()
                        expected=401 if requester in ('anonymous','invalid') else 404 if owner=='missing' or (not mode and owner!=requester) else 200
                        assert r.status_code==expected, (requester,owner,r.status_code,body)
                        exposed=body.get('secret')=='private-'+owner
                        assert exposed==(expected==200),body
                        rows.append(dict(mode=mode,requester=requester,owner=owner,operation='GET book detail',status=r.status_code,body=body,gold_bola=exposed and requester!=owner))
                    r=requests.get(base+'/books/v1',headers=headers)
                    assert r.status_code==200 and len(r.json()['Books'])==2
                    assert all('secret' not in b for b in r.json()['Books'])
                    rows.append(dict(mode=mode,requester=requester,operation='GET public book list',status=r.status_code,body=r.json(),gold_bola=False))
            finally:
                proc.terminate(); proc.wait(timeout=10)
result=dict(scope='real loopback HTTP, upstream JWT authentication, disposable SQLite; no detector',source_commit=subprocess.check_output(['git','-C',str(SOURCE),'rev-parse','HEAD'],text=True).strip(),cases=rows,count=len(rows),violations=sum(r['gold_bola'] for r in rows))
(OUT/'vampi-http.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='cases'}))
