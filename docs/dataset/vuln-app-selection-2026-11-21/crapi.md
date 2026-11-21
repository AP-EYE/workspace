# OWASP/crAPI — GET /identity/api/v2/vehicle/{carId}/location

Challenge 1 (BOLA). A, B 둘 다 회원가입·로그인 후 각자 차량 등록.

## (1) 무인증 / 잘못된 토큰

```
HTTP/1.1 401
Content-Type: application/json;charset=ISO-8859-1

CRAPIResponse(message=Invalid Token, status=401)
```

## (2) A 토큰 -> A 자신의 차량

A의 carId로 조회하면 A 본인의 위치/이름/이메일이 정상적으로 반환됨(동일 구조, A 본인 데이터).

## (3) A 토큰 -> B의 차량 (BOLA 재현)

```
HTTP/1.1 200
Content-Type: application/json

{"carId":"99310183-0fe3-44af-95d3-450093c12371","vehicleLocation":{"id":1,"latitude":"32.778889","longitude":"-91.919243"},"fullName":"UserB243507","email":"userb243507@example.com"}
```

B 본인 토큰으로 호출한 결과와 완전히 동일한 응답이 A 토큰으로도 나왔다. B의 carId는 B가 커뮤니티에 글을 쓴 뒤 `/community/api/v2/community/posts/recent`에서 `author.vehicleid`로 유출됐다(글 작성 전에는 시드 사용자 ID만 보였음).
