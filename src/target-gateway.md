# 로컬 대상 앱 연결 템플릿

실행 중인 HTTP 앱 앞에 메타데이터 게이트웨이를 두고, AP-EYE에서 요청 추이를 확인하는 설정이다. 특정 앱의 소스·DB·계정은 포함하지 않는다. 대상 앱과 AP-EYE PostgreSQL을 별도로 준비한다.

## 1. 로컬 설정 준비

Docker Desktop을 켜고 `src/`에서 실행한다. 아래는 PowerShell 기준이며 기존 로컬 설정을 덮어쓰지 않는다.

```powershell
New-Item -ItemType Directory -Force .runtime/target-gateway/logs | Out-Null
if (!(Test-Path .runtime/target-gateway/gateway.env)) { Copy-Item target-gateway.env.example .runtime/target-gateway/gateway.env }
python -c "from pathlib import Path; import secrets; p=Path('.runtime/target-gateway/gateway.env'); s=p.read_text(encoding='utf-8'); p.write_text(s.replace('AP_EYE_LOG_KEY=\n', 'AP_EYE_LOG_KEY='+secrets.token_hex(32)+'\n'), encoding='utf-8')"
```

`.runtime/target-gateway/gateway.env`에서 아래 값을 대상 앱에 맞게 수정한다. 이 파일과 로그는 Git에서 제외된다.

| 변수 | 설정할 내용 |
|---|---|
| `AP_EYE_TARGET_UPSTREAM` | 대상 앱의 호스트:HTTP포트. 호스트 PC에서 실행한 앱은 `host.docker.internal:앱포트`. 예제의 `9000`은 교체할 값이다 |
| `AP_EYE_API_PREFIX` | 로그를 남길 API 경로 접두사. 예제 `/api/`를 실제 앱에 맞게 변경한다 |
| `AP_EYE_GATEWAY_PORT` | 게이트웨이에 사용할 빈 로컬 포트. 예제는 `58090`이다 |
| `AP_EYE_LOG_KEY` | 위 명령으로 만든 비공개 지문 키. 기존 값이 있으면 유지한다 |

기본 템플릿은 인증서·로그인 기능을 자동 구성하지 않는다. 앱이 HTTPS나 WebSocket, 특정 Host·Origin·쿠키 도메인에 의존하면 해당 프록시 설정을 별도로 확인해야 한다.

## 2. 게이트웨이 시작

```powershell
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml config --quiet
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml up -d
```

대상 앱의 원래 포트 대신 **게이트웨이에 설정한 주소**로 접속해 앱을 사용한다. 예제 포트를 유지했다면 `http://127.0.0.1:58090`이다. 원래 앱 주소로 직접 접속한 요청은 이 게이트웨이에 기록되지 않는다.

컨테이너 시작 시 지정한 upstream·API 접두사만 nginx 템플릿에 치환한다. nginx의 `$http_host`, `$ap_eye_log` 등은 그대로 유지한다. 키가 비어 있으면 compose 실행을 거부한다.

## 3. AP-EYE 운영 화면 실행

AP-EYE 계정은 [운영 화면 안내](README.md#운영-화면-80-1단계-틀과-로그인)에 따라 각자 만든다. 대상 앱 로그인과 별개다.

```powershell
# 이미 켠 운영 서버가 있으면 해당 터미널에서 Ctrl+C로 종료한 뒤 실행한다.
./run-ops-target.bat
```

`AP_EYE_DATABASE_URL`이 설정돼 있으면 그 값을 쓰고, 없으면 compose의 로컬 개발 DB를 사용한다. `AP_EYE_TRAFFIC_SOURCE`를 미리 설정하면 해당 출처 이름을 쓰고, 없으면 `Local target app`으로 표시한다.

운영 화면은 `http://127.0.0.1:52180`이다. 그래프는 `.runtime/target-gateway/logs/access.log`를 15초마다 읽는다. 인벤토리·규칙 입력으로 반영하려면 인벤토리 화면에서 로컬 로그 반영 버튼을 누른다. 정상 구간 지정과 능동 검사 승인은 별도다.

## 수집 범위

접근 로그에는 시각·메서드·쿼리를 제외한 경로·호스트·상태·처리 시간·인증 지문만 남긴다. 요청·응답 본문과 인증값 원문은 접근 로그에 저장하지 않는다. API 접두사 밖 요청도 중계하지만 메타데이터 접근 로그에는 기록하지 않는다.

인증 지문은 요청을 묶기 위한 값이다. 세션·토큰이 바뀌면 다른 요청자로 보일 수 있으며, 실제 사용자 신원을 자동으로 확정하지 않는다. 쿼리·본문의 객체 ID와 소유·공유 정책은 메타데이터 로그에서 얻을 수 없으므로 별도 설정이나 안전한 어댑터가 필요하다. 연결 확인용 요청을 실제 탐지 성능으로 해석하지 않는다.
