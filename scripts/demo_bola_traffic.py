"""Send demo read-BOLA scenarios through the local service gateway (VulnShop test accounts only).

Run after `python scripts/service.py up` with AP_EYE_FIRST_STAGE=semif, so the response-owner rule (#233)
is active. Each scenario uses its own new account, so each lands in its own 15-second window.
Scenarios follow src/ap_eye/experiments/traffic_ml_eval.py.
"""
import json
import secrets
import time
from urllib.request import Request, urlopen

GATEWAY = 'http://127.0.0.1:58083'


def call(path, body=None, token=None):
    headers = {'Content-Type': 'application/json', 'User-Agent': 'AP-EYE-demo-scenario'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    data = json.dumps(body).encode() if body is not None else None
    with urlopen(Request(GATEWAY + path, data=data, headers=headers), timeout=30) as response:
        return json.load(response)


def main():
    tag = secrets.token_hex(3)
    accounts = {}
    for name in ('normal', 'single', 'burst', 'mixed', 'victim1', 'victim2'):
        username, password = f'demo_{tag}_{name}', secrets.token_urlsafe(18)
        user = call('/api/auth/register', {'username': username, 'email': username + '@example.invalid', 'password': password})
        accounts[name] = {'id': user['user']['id'], 'username': username, 'password': password}
    v1, v2 = accounts['victim1']['id'], accounts['victim2']['id']
    scenarios = {
        'normal': ('정상: 본인 프로필 3회 조회', [accounts['normal']['id']] * 3),
        'single': ('BOLA: 타인 프로필 1회 조회', [v1]),
        'burst': ('BOLA: 타인 프로필 2개 연속 조회', [v1, v2] * 4),
        'mixed': ('BOLA: 본인과 타인 조회 섞기', [accounts['mixed']['id'], v1, accounts['mixed']['id']]),
    }
    for name, (label, targets) in scenarios.items():
        own = accounts[name]
        call('/api/products')
        token = call('/api/auth/login', {'username': own['username'], 'password': own['password']})['token']
        for target in targets:
            assert call(f'/api/users/{target}', token=token)['user']['id'] == target
            time.sleep(.08 if name == 'burst' else .5)
        print(f'{label}: {own["username"]}, 조회 {len(targets)}회', flush=True)
    print('15초 구간이 끝나고 자동 수집이 돌면 /traffic 에 결과가 나타나요.')


if __name__ == '__main__':
    main()
