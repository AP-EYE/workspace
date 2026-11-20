"""#188: 여러 컨테이너에서 보낸 시험 트래픽으로 IP가 구분되고 IP·UA 피처가 맞게 나오는지.

게이트웨이가 떠 있을 때만 돈다(src/에서 docker compose up -d). 트래픽 컨테이너는 테스트가 띄우고 지운다.
"""

import json
import os
import subprocess
import time
import unittest
import uuid
from collections import defaultdict
from datetime import timedelta

from ap_eye.collector.gateway import to_event
from ap_eye.screening.features import collector_events, stamp, window
from ap_eye.tests.test_gateway_log import LOG, gateway_up

SRC = os.path.join(os.path.dirname(__file__), "..", "..")
CLIENTS = ("client-a", "client-b", "client-c")
EXPECTED = 22  # platform_demo/origin_traffic.py PLANS의 요청 수


def compose(*args: str, env: dict | None = None) -> None:
    subprocess.run(["docker", "compose", "--profile", "traffic", *args], cwd=SRC, check=True,
                   capture_output=True, timeout=180, env={**os.environ, **(env or {})})


@unittest.skipUnless(gateway_up(), "gateway not reachable; run docker compose up -d in src/")
class OriginTrafficTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        run = uuid.uuid4().hex
        try:
            compose("up", "-d", "--force-recreate", "--no-deps", *CLIENTS, env={"AP_EYE_TRAFFIC_RUN": run})
            compose("wait", *CLIENTS)
        finally:
            compose("rm", "-f", "-s", *CLIENTS)
        for _ in range(30):  # nginx는 응답을 보낸 뒤 로그를 쓴다
            with open(LOG, encoding="utf-8") as handle:
                cls.raw = [line for line in handle if run in line]
            if len(cls.raw) >= EXPECTED:
                break
            time.sleep(0.1)
        cls.events = collector_events([to_event(json.loads(line)) for line in cls.raw],
                                      pseudonym_key=b"test-key-1234567890")

    def windows(self) -> dict:
        begin = min(stamp(event["timestamp"]) for event in self.events).replace(second=0)
        start, end = begin.isoformat(), (begin + timedelta(seconds=600)).isoformat()
        return {actor: window(self.events, api_id="GET /api/records/{id}", actor=actor, start=start, seconds=600,
                              coverage_start=start, coverage_end=end)
                for actor in {event["actor"] for event in self.events if event["actor"]}}

    def test_every_request_is_logged_without_raw_origin(self) -> None:
        self.assertEqual(len(self.raw), EXPECTED)
        for raw in ("Mozilla/5.0", "python-requests", "curl/8"):
            self.assertFalse([line for line in self.raw if raw in line], raw)

    def test_each_container_has_its_own_private_ip(self) -> None:
        self.assertEqual(len({event["ip"] for event in self.events}), len(CLIENTS))
        self.assertEqual({event["ip_kind"] for event in self.events}, {"private"})

    def test_users_and_ips_are_not_one_to_one(self) -> None:
        """사용자마다 IP 3개, IP마다 사용자 2명 이상. IP만 보고 사용자나 공격을 맞힐 수 없다."""
        actors_by_ip = defaultdict(set)
        for event in self.events:
            if event["actor"]:
                actors_by_ip[event["ip"]].add(event["actor"])
        self.assertTrue(all(len(actors) >= 2 for actors in actors_by_ip.values()))
        windows = self.windows()
        self.assertEqual(len(windows), 2)  # alice, bob
        for result in windows.values():
            values = result["values"]
            self.assertEqual(values["ip_distinct_count"], len(CLIENTS))
            self.assertGreaterEqual(values["ua_distinct_count"], 2)
            self.assertTrue(0 < values["ua_automation_ratio"] < 1)  # 사용자마다 브라우저와 도구 UA가 섞인다


if __name__ == "__main__":
    unittest.main()
