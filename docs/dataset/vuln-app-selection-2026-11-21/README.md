# 근거 자료: 취약 API 앱 선정 curl 증거

각 앱마다 (1) 무인증/오인증 거부, (2) A→A(정상), (3) A→B(BOLA 재현) 요청의 헤더+본문 원문을 담았다. 토큰·비밀번호 평문은 재현에 필요한 수준으로만 남겼다.

- `crapi/` — OWASP/crAPI, `GET /identity/api/v2/vehicle/{carId}/location`
- `vuln-bank/` — Commando-X/vuln-bank, `GET /api/v1/payments/merchant_id/{id}`
- `dvapi/` — payatu/DVAPI, `GET /api/getNote?username=`
- `vulnshop/` — sr33jih/vulnshop, `GET /api/users/:id`

원본 clone, 전체 재현 스크립트, 더 많은 curl 로그는 작업 당시 로컬 scratch 디렉터리(`vuln-app-research/`)에 있었고 반복 재현 가능한 공식 저장소 기반이라 저장소에는 올리지 않았다. 아래 요약과 선정 결과 문서([`../ML 트래픽 생성용 취약 API 앱 선정 결과.md`](../ML%20트래픽%20생성용%20취약%20API%20앱%20선정%20결과.md))로 충분히 재현 가능하다.
