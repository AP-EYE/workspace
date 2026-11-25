# sr33jih/vulnshop — GET /api/users/:id

> Slack에서 PM이 말한 "VulnShop"과 동일 저장소인지는 확인되지 않았다(동명 저장소 8~10개 존재). PM 확인 필요.

alice(id 5), bob(id 6) 가입·로그인.

## (1) 무인증

```
HTTP/1.1 401 Unauthorized
Content-Type: application/json; charset=utf-8

{"error":"Access token required"}
```

## (1-b) 잘못된 토큰 (J4EH00N 리뷰, G3 재확인)

```
curl -i "http://127.0.0.1:3001/api/users/6" \
  -H "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.wrong_payload...deadbeef..."

HTTP/1.1 403 Forbidden
Content-Type: application/json; charset=utf-8

{"error":"Invalid token"}
```
무인증(401)과는 상태코드가 다르지만, 틀린 토큰도 거부된다(G3 PASS 유지).

## (2) alice 토큰 -> /api/users/5 (본인)

alice 본인의 레코드가 정상적으로 반환됨.

## (3) alice 토큰 -> /api/users/6 (bob, BOLA 재현)

```
HTTP/1.1 200 OK
Content-Type: application/json; charset=utf-8

{"user":{"id":6,"username":"bob","email":"bob@x.test","password":"$2b$10$fqFlVzgrB3ncMgCuiwAub.9cI1tTrnTVPuvXrZ/NxeDhWibGWhQrO","first_name":null,"last_name":null,"phone":null,"address":null,"role":"user","credit_card":"4111-0000-bob","created_at":"2026-11-21T07:08:08.352Z"}}
```

bob의 bcrypt 비밀번호 해시, 신용카드, 이메일, 역할까지 전부 노출됐다. `VULNERABILITIES.md` §1(BOLA/IDOR)에 이 경로와 예시 요청(`GET /api/users/2`)이 문서화돼 있다.
