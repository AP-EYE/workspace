"""게이트웨이 로그(#69): 게이트웨이를 거친 요청이 JSON 한 줄로 남고 토큰·비밀번호는 가려지는지."""

import json
import os
import time
import unittest
import urllib.error
import urllib.request
import uuid

GATEWAY = os.environ.get("AP_EYE_GATEWAY_URL", "http://127.0.0.1:58080")
LOG = os.environ.get(
    "AP_EYE_GATEWAY_LOG",
    os.path.join(os.path.dirname(__file__), "..", "..", ".runtime", "gateway", "access.log"),
)
# 로그 어디에도 원문이 남으면 안 되는 값
SECRETS = ("demo-alice", "demo-bob", "tok-q7v", "pw-9x2", "sess-4kd", "key-z81")


def send(path: str, run: str, *, headers: dict | None = None, data: bytes | None = None) -> None:
    request = urllib.request.Request(GATEWAY + path, data=data, headers={"X-Test-Run": run, **(headers or {})})
    try:
        urllib.request.urlopen(request, timeout=5).read()
    except urllib.error.HTTPError:
        pass  # 테스트 API의 401·404·501도 게이트웨이 로그에는 남아야 한다


def gateway_up() -> bool:
    try:
        send("/", "probe")
        return os.path.exists(LOG)
    except OSError:
        return False


@unittest.skipUnless(gateway_up(), f"gateway not reachable at {GATEWAY}; run docker compose up -d in src/")
class GatewayLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        run = uuid.uuid4().hex
        alice, bob = {"Authorization": "Bearer demo-alice"}, {"Authorization": "Bearer demo-bob"}
        send("/api/records/2", run, headers=alice)
        send("/api/records/2", run, headers=alice)
        send("/api/records/2", run, headers=bob)
        send("/api/records/2?page=1&access_token=tok-q7v", run)
        login = {"username": "alice", "password": "pw-9x2", "profile": {"apiKey": "key-z81", "authorId": 7}}
        send("/api/login", run, data=json.dumps(login).encode(),
             headers={"Content-Type": "application/json", "Cookie": "memos_session=sess-4kd"})
        send("/api/login", run, data=b"username=alice&password=pw-9x2",
             headers={"Content-Type": "application/x-www-form-urlencoded"})
        # nginx는 응답을 보낸 뒤 로그를 쓴다
        for _ in range(30):
            with open(LOG, encoding="utf-8") as handle:
                cls.raw = [line for line in handle if run in line]
            if len(cls.raw) == 6:
                break
            time.sleep(0.1)
        cls.lines = [json.loads(line) for line in cls.raw]

    def test_every_request_is_one_json_line(self) -> None:
        self.assertEqual(len(self.lines), 6)
        for line in self.lines:
            self.assertLessEqual({"time", "method", "path", "query", "status", "request", "response"}, set(line))

    def test_secrets_never_reach_the_log(self) -> None:
        for secret in SECRETS:
            self.assertFalse([raw for raw in self.raw if secret in raw], secret)

    def test_same_token_same_fingerprint(self) -> None:
        auth = [line["request"]["headers"].get("authorization") for line in self.lines[:3]]
        self.assertTrue(all(value.startswith("hmac:") for value in auth))
        self.assertEqual(auth[0], auth[1])
        self.assertNotEqual(auth[0], auth[2])

    def test_json_response_body_is_kept(self) -> None:
        response = self.lines[0]["response"]
        self.assertEqual(self.lines[0]["status"], 200)
        self.assertEqual(response["headers"]["content-type"], "application/json")
        self.assertEqual(response["body"]["logged"], "full")
        self.assertEqual(response["body"]["content"], {"id": 2, "owner": "bob", "value": "synthetic-only"})

    def test_query_secret_is_masked_and_rest_kept(self) -> None:
        query = self.lines[3]["query"]
        self.assertIn("page=1", query)
        self.assertIn("access_token=hmac:", query)

    def test_json_request_body_masks_secrets_only(self) -> None:
        line = self.lines[4]
        content = line["request"]["body"]["content"]
        self.assertEqual(content["username"], "alice")
        self.assertEqual(content["password"], "***")  # 비밀번호는 지문도 남기지 않는다
        self.assertTrue(content["profile"]["apiKey"].startswith("hmac:"))
        self.assertEqual(content["profile"]["authorId"], 7)  # 소유자 같은 일반 값은 그대로
        self.assertTrue(line["request"]["headers"]["cookie"].startswith("hmac:"))

    def test_form_request_body_is_masked(self) -> None:
        self.assertEqual(self.lines[5]["request"]["body"]["content"], "username=alice&password=***")


if __name__ == "__main__":
    unittest.main()
