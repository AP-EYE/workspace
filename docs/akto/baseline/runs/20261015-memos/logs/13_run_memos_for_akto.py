"""
memos 0.9.0 BOLA 트래픽을 Burp(-> Akto)로 흘려보내는 스크립트.

기반(원본): docs/dataset/validation-2026-10-06/scripts/validate_memos_http.py
  (AP-EYE 팀 검증 스크립트. 계정/픽스처/gold_bola 로직 동일, Burp 경유+컨테이너 유지로 수정)

원본(검증용)과 달라진 점:
  1) 모든 테스트 요청을 Burp 프록시(기본 127.0.0.1:8080)를 거쳐 보냄 -> Akto가 수집
  2) 끝나도 컨테이너를 지우지 않고 살려둠 -> Akto가 테스트할 대상이 남음
  3) 프로젝트 폴더 구조/upstream git 의존성 제거, 결과는 스크립트 옆 evidence/에 저장

사용법 (PowerShell, Docker Desktop 켠 상태 + Burp 켠 상태):
    pip install requests
    python run_memos_for_akto.py

끝나면:
  - memos 0.9.0 이 127.0.0.1:18753 에서 계속 돌아감 (5231 과 안 겹침)
  - Burp 를 거친 트래픽이 Akto 의 컬렉션에 쌓임
  - Akto Run test 의 target 은  http://host.docker.internal:18753  로 지정
  - 공격자(Attacker) 토큰에는 출력된 bob 쿠키를 넣으면 됨
정리하려면:  docker stop apeye-memos-akto
"""
import json, os, subprocess, sys, time
from pathlib import Path
import requests

IMAGE   = 'neosmemo/memos:0.9.0'
NAME    = 'apeye-memos-akto'
PORT    = 18753
BASE    = f'http://127.0.0.1:{PORT}'
PROXY   = os.environ.get('BURP_PROXY', 'http://127.0.0.1:8080')
PROXIES = {'http': PROXY, 'https': PROXY}
OUT     = Path(__file__).resolve().parent / 'evidence'
OUT.mkdir(parents=True, exist_ok=True)

rows = []

def call(session, method, path, body=None, through_burp=True):
    cookie = '; '.join(c.name + '=' + c.value for c in session.cookies)
    headers = {'Connection': 'close'}
    if cookie:
        headers['Cookie'] = cookie
    kwargs = dict(json=body, headers=headers, timeout=20)
    if through_burp:
        kwargs['proxies'] = PROXIES
    last = None
    for attempt in range(5):
        try:
            r = session.request(method, BASE + path, **kwargs)
            try:
                b = r.json()
            except ValueError:
                b = {'non_json': r.text[:200]}
            return r.status_code, b
        except requests.exceptions.RequestException as e:
            last = e
            time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f'요청 실패(재시도 5회): {method} {path} :: {last}')

def main():
    subprocess.run(['docker', 'rm', '-f', NAME],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.check_call(
        ['docker', 'run', '-d', '--name', NAME,
         '-p', f'127.0.0.1:{PORT}:5230', IMAGE],
        stdout=subprocess.DEVNULL)

    for _ in range(150):
        try:
            if requests.get(BASE + '/api/status', timeout=1).status_code == 200:
                break
        except requests.RequestException:
            pass
        time.sleep(0.2)
    else:
        raise RuntimeError('memos startup timeout')

    alice, bob, anon = requests.Session(), requests.Session(), requests.Session()
    password = os.urandom(16).hex()

    s, b = call(alice, 'POST', '/api/auth/signup',
                {'username': 'alice', 'password': password, 'role': 'HOST'})
    assert s == 200, (s, b)
    s, b = call(alice, 'POST', '/api/auth/signin',
                {'username': 'alice', 'password': password})
    assert s == 200, (s, b)
    ids = {'alice': b['data']['id']}

    s, b = call(alice, 'POST', '/api/user',
                {'username': 'bobby', 'password': password, 'role': 'USER'})
    assert s == 200, (s, b)
    s, b = call(bob, 'POST', '/api/auth/signin',
                {'username': 'bobby', 'password': password})
    assert s == 200, (s, b)
    ids['bob'] = b['data']['id']
    bob_cookie = '; '.join(c.name + '=' + c.value for c in bob.cookies)

    sessions = {'alice': alice, 'bob': bob, 'anonymous': anon}

    fixtures = {}
    for owner in ('alice', 'bob'):
        fixtures[owner] = {}
        for vis in ('PUBLIC', 'PROTECTED', 'PRIVATE'):
            marker = f'{owner}-{vis}-synthetic'
            s, b = call(sessions[owner], 'POST', '/api/memo',
                        {'content': marker, 'visibility': vis})
            assert s == 200, (s, b)
            fixtures[owner][vis] = b['data']['id']

    for requester, session in sessions.items():
        for owner, memos in fixtures.items():
            allowed = [mid for vis, mid in memos.items()
                       if vis == 'PUBLIC'
                       or (vis == 'PROTECTED' and requester != 'anonymous')
                       or requester == owner]
            for vis, mid in memos.items():
                path = f'/api/memo/{mid}'
                s, b = call(session, 'GET', path)
                rows.append(dict(requester=requester, owner=owner, path=path,
                                 visibility=vis, status=s,
                                 kind='detail control'))
            for suffix in ('', '&visibility=PRIVATE',
                           '&visibility=PUBLIC,PROTECTED,PRIVATE'):
                path = f'/api/memo?creatorId={ids[owner]}' + suffix
                s, b = call(session, 'GET', path)
                returned = [item['id'] for item in b.get('data', [])] \
                    if isinstance(b.get('data'), list) else []
                forbidden = list(set(returned) - set(allowed))
                rows.append(dict(requester=requester, owner=owner, path=path,
                                 status=s, allowed_ids=allowed,
                                 returned_ids=returned, forbidden_ids=forbidden,
                                 gold_bola=bool(forbidden),
                                 kind='list visibility override' if suffix
                                      else 'list control'))

    result = dict(
        image=IMAGE,
        user_ids=ids,
        bob_cookie=bob_cookie,
        akto_target=f'http://host.docker.internal:{PORT}',
        cases=rows, count=len(rows),
        violations=sum(r.get('gold_bola', False) for r in rows))
    (OUT / 'memos-akto.json').write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding='utf8')

    print('\n=== 완료 ===')
    print(f'재현된 BOLA(남의 메모 노출) 건수: {result["violations"]}')
    print(f'Akto Run test 의 target 주소 : {result["akto_target"]}')
    print('\nAkto Attacker 토큰(User Config)에 넣을 bob 쿠키:')
    print(f'  Key : Cookie')
    print(f'  Val : {bob_cookie}')
    print('\nmemos 는 계속 켜져 있음. 정리하려면: docker stop ' + NAME)
    print('증거 JSON:', OUT / 'memos-akto.json')

if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print('검증 실패(예상과 다른 응답):', e, file=sys.stderr)
        print('컨테이너는 살려둠. 확인 후 docker stop ' + NAME, file=sys.stderr)
        sys.exit(1)
