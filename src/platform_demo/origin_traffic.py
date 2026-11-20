"""#188 시험 트래픽: 컨테이너 여러 개에서 게이트웨이로 요청을 보내 IP를 구분할 수 있게 한다.

호스트에서 보내면 Docker NAT 때문에 게이트웨이에는 모두 같은 주소(예: 172.29.0.1)로 보인다.
같은 compose 네트워크의 컨테이너에서 보내면 컨테이너마다 주소가 다르다.

사용자와 IP, UA와 행동을 1:1로 묶지 않는다. 묶으면 "이 IP = 공격", "이 UA = 공격"이 정답으로 샌다.
- 한 사용자가 여러 컨테이너(IP)에서 보낸다.
- 한 컨테이너에서 여러 사용자가 보낸다.
- 번호를 차례로 훑는 요청(SCAN)도 브라우저 UA와 도구 UA 양쪽에서 보내고, 도구 UA로 정상 조회도 한다.

실행: src/에서 AP_EYE_TRAFFIC_RUN=<구분값> docker compose --profile traffic up client-a client-b client-c
"""

from __future__ import annotations

import os
import time
import urllib.error
import urllib.request

GATEWAY = os.environ.get("AP_EYE_GATEWAY_URL", "http://gateway:8080")
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SCRIPT = "python-requests/2.32.3"
CURL = "curl/8.12.1"
NORMAL, SCAN = [2], [2, 3, 4, 5, 6]  # 테스트 API: 2·4 조회 가능, 3은 bob만, 5·6은 없음

# 컨테이너별 계획: (사용자, UA, 조회할 객체 번호). 사용자 None은 비로그인
PLANS = {
    "a": [("alice", BROWSER, NORMAL), ("bob", BROWSER, SCAN), ("alice", SCRIPT, NORMAL)],
    "b": [("alice", BROWSER, [4]), ("bob", SCRIPT, SCAN), ("bob", BROWSER, [3])],
    "c": [("alice", CURL, SCAN), ("bob", BROWSER, [3, 4]), (None, BROWSER, NORMAL)],
}
START_DELAY = OVERLAP = 2  # 초. 컨테이너가 동시에 떠 있어야 주소가 겹치지 않는다


def send(user: str | None, agent: str, record: int, run: str) -> int:
    headers = {"User-Agent": agent, "X-Test-Run": run}
    if user:
        headers["Authorization"] = f"Bearer demo-{user}"
    request = urllib.request.Request(f"{GATEWAY}/api/records/{record}", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def main() -> None:
    client, run = os.environ["AP_EYE_TRAFFIC_CLIENT"], os.environ.get("AP_EYE_TRAFFIC_RUN", "manual")
    time.sleep(START_DELAY)
    for user, agent, records in PLANS[client]:
        for record in records:
            print(client, user or "-", agent.split("/")[0], record, send(user, agent, record, run), flush=True)
    time.sleep(OVERLAP)


if __name__ == "__main__":
    main()
