# 운영 화면 입력·분석·검사 연결 검증

상위 #80 중 현재 구현한 운영 화면 연결을 #101로 정리했다. 실제 수집·규칙·검사 모듈을 호출하는 화면이며 자동 분석과 조직 ML·Akto·ARTEX·LLM 연결은 포함하지 않는다.

## 자동 검증

`src/platform_demo/`에서 PostgreSQL과 기본 게이트웨이를 켠 뒤 실행했다.

```console
npm test
```

- 플랫폼 Python 테스트 181개 통과, 건너뜀 0개. 별도 PostgreSQL `ap_eye_test`를 사용했다.
- 데모·모의 분석기 테스트 10개 통과, 건너뜀 0개.
- 범위 밖 요청 차단, 보고서 인증값 제외, Node 대시보드·읽기 전용 화면 검사 통과.
- 운영 JS 세 파일의 `node --check`와 `git diff --check` 통과.

## 브라우저 검증

Playwright와 Chromium이 설치된 환경에서 `src/`에서 실행한다.

```console
python -m ap_eye.tests.run_ops_browser --output .runtime/ops-browser
```

이 스크립트는 별도 테스트 DB를 비우고 테스트 계정·입력을 준비한다. DB 이름이 `_test`로 끝나지 않으면 실행하지 않는다. **아래 화면의 요청·알림·BOLA 건수는 합성 입력과 임시 로컬 HTTP 서버를 사용한 연결 검증 결과다. 실제 앱의 실사용 트래픽이나 탐지 성능 수치가 아니다.** 제품에는 이 입력을 기본값으로 넣지 않는다.

확인한 동작:

- 관리자 규칙 재생·저장, 정상 기준 부족 시 평가 유보, 결과 필터·조치 상태 저장
- 인벤토리 출처 대조와 운영자 입력 저장
- 관리자만 검사 미리보기·승인 가능. 승인 전 대상 요청 0회, 승인 후 GET 2회, 새로고침·같은 승인 재사용 시 추가 요청 없음
- 조회자는 변경·검사 불가, 분석가는 규칙 저장·검사 불가. 감사 이력은 관리자만 조회
- 트래픽 화면에는 입력·규칙 편집 폼이 없고, 규칙 화면과 역할이 분리됨
- 1h·6h·24h·전체 범위 버튼, KST 시계 1초 갱신, 공통 페이지 제목 띠 제거
- 1920px와 390px 화면을 확인. 가로 넘침과 JavaScript 오류 없음

![대시보드: 테스트 DB의 합성 연결 검증](assets/2026-10-31-ops-dashboard.png)

![트래픽 분석: 수동 검증 결과와 조치 상태](assets/2026-10-31-ops-traffic.png)

![트래픽 규칙: 수동 검증과 저장](assets/2026-10-31-ops-rules.png)

![승인 후 읽기 검사 결과](assets/2026-10-31-ops-scan.png)

## 대상 앱 메타데이터 게이트웨이 템플릿

[연결 안내](../../src/target-gateway.md)에 따라 별도 로컬 키·로그 폴더와 대상 upstream·API 접두사를 준비한다. 설정 검사는 다음과 같이 실행한다.

```console
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml config --quiet
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml run --rm --no-deps gateway nginx -t
```

연결할 앱은 별도로 준비해야 한다. 브라우저 검증 스크립트는 특정 외부 앱을 실행하거나 해당 앱의 BOLA 성능을 측정하지 않는다. 게이트웨이 접근 로그는 메타데이터와 인증 지문만 남기며 본문·쿼리·인증값 원문은 남기지 않는다.

템플릿 변경 후 임시 Python HTTP 서버 컨테이너를 연결해 다음을 추가 확인했다. 별도 compose 프로젝트와 임시 컨테이너는 검사 종료 후 정리했다.

- `/api/`·upstream 8080과 `/v1/`·upstream 8090 두 설정에서 GET·POST 중계 성공
- API 접두사 밖 요청은 메타데이터 접근 로그에서 제외, 접두사 안 요청은 설정별 2건 기록
- 인증·쿠키는 HMAC 지문으로 남고, 원문 인증값·쿼리·요청/응답 본문은 접근 로그에 없음
- 템플릿 치환 후 nginx의 `$http_host`·`$ap_eye_log`는 유지
- 지문 키가 비어 있는 예제 환경 파일은 compose 실행 전에 거부

## 남은 범위

운영자가 실제 로그 출처를 확인했다는 입력을 신뢰한다. 원본 로그가 실제인지 자동 증명하지 않는다. 객체 ID·사용자 신원 자동 발견, 정상 기준 자동 선정, 자동 구간 평가, LLM 상세 분석, 조직 ML과 스캐너 연결, 외부 공개 배포와 실환경 탐지율·오경보율 평가는 후속 작업이다.
