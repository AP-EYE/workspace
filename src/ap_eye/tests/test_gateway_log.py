"""게이트웨이 로그(#69): 게이트웨이를 거친 요청이 JSON 한 줄로 남고 토큰·비밀번호는 가려지는지."""

import json
import os
import subprocess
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
# #188: IP·User-Agent 원문도 남으면 안 된다
ORIGIN_UA, FORWARDED_IP = "ap-eye-test-ua-m4r", "198.51.100.77"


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
        # #81 리뷰: 가릴 수 없는 형식, 읽지 못한 JSON, 인코딩된 키
        send("/api/login", run, data=b"<login><password>pw-9x2</password></login>", headers={"Content-Type": "application/xml"})
        send("/api/login", run, data=b'{"password":"pw-9x2', headers={"Content-Type": "application/json"})
        send("/api/login", run, data=b"user=alice&pass%77ord=pw-9x2&bad%=pw-9x2",
             headers={"Content-Type": "application/x-www-form-urlencoded"})
        send("/api/records/2?to%6Ben=tok-q7v", run)
        # #188: User-Agent·X-Forwarded-For 원문은 남기지 않는다. XFF는 위조할 수 있어 클라이언트 IP로 쓰지 않는다
        send("/api/records/2", run, headers={**alice, "User-Agent": ORIGIN_UA, "X-Forwarded-For": FORWARDED_IP})
        # nginx는 응답을 보낸 뒤 로그를 쓴다
        for _ in range(30):
            with open(LOG, encoding="utf-8") as handle:
                cls.raw = [line for line in handle if run in line]
            if len(cls.raw) == 11:
                break
            time.sleep(0.1)
        cls.lines = [json.loads(line) for line in cls.raw]

    def test_every_request_is_one_json_line(self) -> None:
        self.assertEqual(len(self.lines), 11)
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

    def test_origin_is_fingerprinted_not_raw(self) -> None:
        """#188: IP·UA는 지문과 종류만. 같은 UA는 같은 지문, 컨테이너 밖에서 보낸 요청은 사설 IP(Docker NAT)."""
        self.assertFalse([raw for raw in self.raw if ORIGIN_UA in raw or FORWARDED_IP in raw])
        self.assertFalse([raw for raw in self.raw if "Python-urllib" in raw])
        clients = [line["client"] for line in self.lines]
        self.assertTrue(all(c["ip"].startswith("hmac:") and c["ua"].startswith("hmac:") for c in clients))
        self.assertEqual({c["ip_kind"] for c in clients}, {"private"})
        self.assertEqual(clients[0]["ua_kind"], "tool")  # urllib 기본 UA
        self.assertEqual(clients[0]["ua"], clients[1]["ua"])
        self.assertEqual((clients[10]["ua_kind"], clients[10]["ip"]), ("other", clients[0]["ip"]))
        self.assertNotEqual(clients[10]["ua"], clients[0]["ua"])
        headers = self.lines[10]["request"]["headers"]
        self.assertEqual(headers["user-agent"], clients[10]["ua"])
        self.assertTrue(headers["x-forwarded-for"].startswith("hmac:"))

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
        self.assertTrue(line["request"]["headers"]["cookie"]["memos_session"].startswith("hmac:"))  # #213 이름별 지문

    def test_form_request_body_is_masked(self) -> None:
        self.assertEqual(self.lines[5]["request"]["body"]["content"], "username=alice&password=***")

    def test_unmaskable_bodies_keep_no_content(self) -> None:
        xml, broken = self.lines[6]["request"]["body"], self.lines[7]["request"]["body"]
        self.assertEqual((xml["logged"], "content" in xml), ("skipped", False))  # XML은 가릴 수 없어 남기지 않는다
        self.assertEqual((broken["logged"], "content" in broken), ("withheld", False))  # 읽지 못한 JSON

    def test_encoded_keys_are_decoded_before_masking(self) -> None:
        self.assertEqual(self.lines[8]["request"]["body"]["content"], "user=alice&pass%77ord=***&bad%=***")
        self.assertTrue(self.lines[9]["query"].startswith("to%6Ben=hmac:"))


# 게이트웨이 컨테이너 안의 njs로 log.js 함수를 바로 부른다(nginx 요청 없이)
NJS_CASES = """
import log from "log.js";
import origin from "origin.js";
console.log(JSON.stringify([
  log.body('{"password":"pw-9x2', 'application/json', 200),
  log.body('<password>pw-9x2</password>', 'application/xml', 27),
  log.body('{"password":"pw-9x2"', 'application/json', 20),
  log.body('{"password":"pw-9x2","id":1}', 'application/json', 28),
  log.body('pass%77ord=pw-9x2', 'application/x-www-form-urlencoded', 17),
  log.maskPairs('a=1&%E0%A4%A=pw-9x2'),
  ['curl/8.12.1', 'sqlmap/1.8', 'okhttp/4.12.0', 'Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0 Safari/537.36', '', 'x']
    .map(origin.uaKind),
  ['172.29.0.1', '10.1.2.3', '127.0.0.1', '8.8.8.8', '::1', 'fd00::1', '2001:db8::1', '::ffff:10.0.0.1', 'unix:']
    .map(origin.ipKind),
  origin.client({variables: {remote_addr: '10.0.0.1'}, headersIn: {}}, function () { return null; }),
  JSON.parse(log.line({method: 'GET', headersIn: {},
    rawHeadersIn: [['X-Merchant-Api-Key', 'synthetic-merchant-key']],
    headersOut: {}, rawHeadersOut: [], variables: {}}))
    .request.headers['x-merchant-api-key'],
  (function () {
    const payload = Buffer.from('{"ok":true,"vin":"SYNTHETIC-VIN","pincode":"1234"}');
    const r = {method: 'GET', headersIn: {}, rawHeadersIn: [],
      headersOut: {'Content-Type': 'application/json'}, rawHeadersOut: [],
      variables: {time_iso8601: '2026-11-22T00:00:00+00:00', request_id: 'synthetic',
        remote_addr: '127.0.0.1', request_uri: '/synthetic', host: '127.0.0.1',
        status: '200', upstream_status: '200', request_time: '0.001',
        body_bytes_sent: String(payload.length + 12)}, sendBuffer: function () {}};
    log.capture(r, payload.subarray(0, 17), {});
    log.capture(r, payload.subarray(17), {});
    return JSON.parse(log.line(r)).response.body;
  })(),
  (function () {
    const payload = '{"credit_card":"4111111111111111","flag":"SYNTHETIC_FLAG","stack":"SYNTHETIC_TRACE"}';
    return log.body(payload, 'application/json', Buffer.from(payload).length);
  })(),
  [log.headers([['Cookie', 'sid=sess-4kd; _ga=1']], []), log.headers([['Cookie', '_ga=2;theme=dark; sid=sess-4kd']], []),
   log.headers([['Set-Cookie', 'sid=sess-4kd; Path=/; HttpOnly'], ['Set-Cookie', 'theme=dark']], []),
   log.headers([['Cookie', 'sid=; _ga=3']], []), log.headers([['Set-Cookie', 'sid=; Max-Age=0']], [])],
  [log.body('{"token":"tok-q7v"}', 'application/json', 19).content.token,
   log.headers([['Authorization', 'Bearer tok-q7v']], []).authorization,
   log.headers([['Authorization', 'bearer  tok-q7v']], []).authorization,
   log.headers([['Authorization', 'Token tok-q7v']], []).authorization,
   log.headers([['Authorization', 'JWT tok-q7v']], []).authorization,
   log.headers([['Authorization', 'tok-q7v']], []).authorization,
   log.headers([['Authorization', 'Bearer tok-other']], []).authorization],
]));
"""


@unittest.skipUnless(gateway_up(), f"gateway not reachable at {GATEWAY}; run docker compose up -d in src/")
class LogFunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        output = subprocess.run(
            ["docker", "compose", "exec", "-T", "gateway", "sh", "-c", "cat > /tmp/t.mjs && njs -p /etc/nginx/njs /tmp/t.mjs"],
            input=NJS_CASES, capture_output=True, text=True, timeout=30, cwd=os.path.join(os.path.dirname(__file__), "..", ".."),
        ).stdout
        (cls.truncated, cls.xml, cls.broken, cls.full, cls.form, cls.bad_key,
         cls.ua_kinds, cls.ip_kinds, cls.no_key, cls.merchant_key,
         cls.chunked, cls.app_secrets, cls.cookies, cls.bearer) = json.loads(output.strip().splitlines()[-1])

    def test_truncated_and_unreadable_bodies_keep_no_content(self) -> None:
        self.assertEqual(self.truncated, {"bytes": 200, "logged": "withheld"})  # 잘린 응답
        self.assertEqual(self.xml, {"bytes": 27, "logged": "skipped"})
        self.assertEqual(self.broken, {"bytes": 20, "logged": "withheld"})

    def test_readable_bodies_are_masked(self) -> None:
        self.assertEqual(self.full["content"], {"password": "***", "id": 1})
        self.assertEqual(self.form["content"], "pass%77ord=***")
        self.assertEqual(self.bad_key, "a=1&%E0%A4%A=***")

    def test_chunked_json_uses_payload_bytes_and_masks_vehicle_secrets(self) -> None:
        self.assertEqual(self.chunked["logged"], "full")
        self.assertEqual(self.chunked["bytes"], len(b'{"ok":true,"vin":"SYNTHETIC-VIN","pincode":"1234"}'))
        self.assertEqual(self.chunked["content"]["pincode"], "***")
        self.assertTrue(self.chunked["content"]["vin"].startswith("hmac:"))
        self.assertNotIn("SYNTHETIC-VIN", json.dumps(self.chunked))
        self.assertNotIn('"1234"', json.dumps(self.chunked))

    def test_app_specific_card_and_error_secrets_are_not_logged(self) -> None:
        self.assertEqual(self.app_secrets["logged"], "full")
        self.assertEqual(self.app_secrets["content"],
                         {"credit_card": "***", "flag": "***", "stack": "***"})
        for secret in ("4111111111111111", "SYNTHETIC_FLAG", "SYNTHETIC_TRACE"):
            self.assertNotIn(secret, json.dumps(self.app_secrets))

    def test_merchant_api_key_header_is_hmac_not_plaintext(self) -> None:
        self.assertTrue(self.merchant_key.startswith("hmac:"))
        self.assertNotIn("synthetic-merchant-key", self.merchant_key)

    def test_origin_kinds(self) -> None:
        self.assertEqual(self.ua_kinds, ["tool", "scanner", "app", "browser", "none", "other"])
        self.assertEqual(self.ip_kinds, ["private", "private", "private", "public", "private", "private",
                                         "public", "private", "unknown"])

    def test_origin_has_no_null(self) -> None:
        """교수님 11/16: 키는 항상 넣고 null 대신 정한 값. 키가 없거나 UA 헤더가 없으면 빈 문자열."""
        self.assertEqual(self.no_key, {"ip": "", "ip_kind": "private", "ua": "", "ua_kind": "none"})

    def test_cookies_are_fingerprinted_by_name(self) -> None:
        """#213: 다른 쿠키·순서·공백이 바뀌어도 세션 쿠키 지문은 같고, 로그인 때 받은 Set-Cookie와도 같다."""
        first, second, issued = self.cookies[:3]
        self.assertEqual(sorted(first["cookie"]), ["_ga", "sid"])
        self.assertEqual(first["cookie"]["sid"], second["cookie"]["sid"])
        self.assertNotEqual(first["cookie"]["_ga"], second["cookie"]["_ga"])
        self.assertEqual(issued["set-cookie"]["sid"], first["cookie"]["sid"])
        self.assertEqual(sorted(issued["set-cookie"]), ["sid", "theme"])
        self.assertNotIn("sess-4kd", json.dumps(self.cookies))

    def test_bearer_token_matches_login_response(self) -> None:
        """#222: 로그인 응답 본문의 토큰과 이후 Authorization 지문이 같다. 방식 이름(Bearer, DRF의 Token, JWT)은 뗀다."""
        issued, *same, other = self.bearer
        self.assertTrue(issued.startswith("hmac:"))
        self.assertEqual(same, [issued] * 5)  # Bearer, bearer(공백 2개), Token, JWT, 방식 이름 없음
        self.assertNotEqual(other, issued)  # 다른 토큰은 다른 지문

    def test_empty_cookie_has_no_fingerprint(self) -> None:
        # 빈 값의 지문은 누구나 같다. 남기면 로그아웃한 사람들이 한 세션으로 묶인다 (#219 리뷰)
        sent, cleared = self.cookies[3:]
        self.assertEqual(sent["cookie"]["sid"], "")
        self.assertEqual(cleared["set-cookie"]["sid"], "")
        self.assertTrue(sent["cookie"]["_ga"].startswith("hmac:"))


if __name__ == "__main__":
    unittest.main()
