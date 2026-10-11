"""Repeat maintainer-owned public/nonowner tests on the pinned official image."""
import subprocess
from pathlib import Path
out=Path(__file__).resolve().parents[1]/'evidence/wger-public-tests.log'
image='wger/server@sha256:1c5789b93bfe5eed0b7287255782d9177027b255de2b22b59f511a693a48db04'
command=['docker','run','--rm','--network','none','--name','apeye-validation-public','--entrypoint','sh']
for value in ('DJANGO_DB_ENGINE=django.db.backends.sqlite3','DJANGO_DB_DATABASE=/tmp/public.sqlite3','DJANGO_DB_USER=unused','DJANGO_DB_PASSWORD=unused','DJANGO_DB_HOST=localhost','DJANGO_DB_PORT=5432','DJANGO_DEBUG=True'):
    command+=['-e',value]
command+=[image,'-c','python3 manage.py test wger.manager.tests.test_templates --verbosity 2']
result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8')
out.write_text(result.stdout,encoding='utf8')
assert result.returncode==0,'upstream public tests failed; see log'
print('original maintainer public-template tests passed; see '+str(out))
