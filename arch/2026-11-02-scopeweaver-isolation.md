# ScopeWeaver의 대상 접근을 GET 어댑터로 제한하기

관련: #94 → #103 → #104 → **#105** → #106. #107 연결 계약 초안의 계정별 근거와
승인·실행·판정 분리를 유지한다. #104 코드가 있는 PR #111을 선행 기반으로 사용하며,
PR #102의 운영 승인 화면이 병합됐다고 가정하지 않는다.

## 통신 경로

```mermaid
flowchart LR
  O[운영자: 로컬 검사 명시 승인] --> H[호스트 실행기: 격리 검사]
  subgraph W[Worker 네트워크: none]
    S[고정 ScopeWeaver: Planner·Worker·실행 도구]
    F[127.0.0.1 고정 연결 3개]
    S --> F
  end
  subgraph T[대상 네트워크: none]
    A[52175: 실제 GET 어댑터]
    G[기존 ScanBoundary]
    R[5231: 수신 기록]
    M[5230: Memos]
    A --> G --> R --> M
  end
  subgraph D[DB 네트워크: none]
    P[5432: PostgreSQL 전용 제한 역할]
  end
  subgraph L[모델 네트워크: none]
    Q[11434: 모델 미준비 transport probe]
  end
  H -->|검사 통과 후 승인 신호| A
  F -->|전용 Unix 채널: adapter| A
  F -->|전용 Unix 채널: database| P
  F -->|전용 Unix 채널: model| Q
  A --> E[공통 근거 5필드]
  E --> V[별도 AP-EYE 판정·운영 화면]
```

각 TCP 연결은 **고정된 로컬 포트 ↔ 전용 Unix 소켓 ↔ 고정된 로컬 포트**만 잇는다.
요청 URL이나 헤더가 연결 목적지를 정하지 않는다. 채널마다 별도 Docker named volume을 쓰며,
Worker는 소켓에 연결할 수만 있고 read-only mount 때문에 새 파일 작성·소켓 교체를 할 수 없다.
호스트 경로·Docker socket·대상 데이터 볼륨은 Worker에 들어가지 않는다.

Worker 네트워크에는 `lo`만 있고 외부 라우트가 없다. 대상/DB/모델은 각각 별도 네트워크 공간이다.
따라서 Worker의 `127.0.0.1:5230`은 Memos가 아니며, Memos를 위한 연결도 제공하지 않는다.
실제 어댑터와 대상은 같은 네트워크 공간이므로 기존 `TargetConfig`의 loopback 제한을 그대로
지킨다. 컨테이너 IP 대역을 허용 대상에 추가하지 않는다. 호스트에 게시하는 포트도 없다.

## 권한과 신뢰 경계

신뢰하는 것은 로컬 운영자/Docker 엔진, 고정된 실행기·채널 코드, AP-EYE 실행 경계다.
Worker/도구가 임의 명령·HTTP를 실행할 수 있다는 전제로 격리한다. 호스트 관리자나 Docker
엔진 자체의 침해를 막는 구성이 아니다.

Worker는 UID 10001, capabilities 전체 제거, no-new-privileges, 기본 seccomp, read-only rootfs,
private PID/IPC를 사용한다. 바이너리·실행기·시작 설정은 root 소유 tmpfs에 읽기/실행 권한만
준다. Worker의 `/work`와 `/tmp`는 임시 작업 공간이다. Docker 권한·장치·host bind·추가 채널은
허용하지 않는다. 호스트 inspect와 컨테이너 내부 UID/capabilities/인터페이스/라우트/파일시스템
검사를 모두 통과해야 ScopeWeaver가 시작되고, 승인도 별도로 전달된다.

대상 쿠키는 fixture를 만든 **boundary 프로세스의 메모리**에만 남는다. DB 역할/모델 서비스가
대상으로 대신 연결할 수도 없도록 해당 서비스에도 외부 네트워크를 주지 않는다.
ScopeWeaver가 사용하는 DB 역할에는 superuser, 서버 파일, 서버 프로그램 실행 권한이 없다.
DB의 loopback TCP도 `--auth-host=scram-sha-256`로 초기화한다. 고정 채널을 통해 무인증
`postgres` 접속을 시도하여 실제 SCRAM 요구를 확인한다. 관리자용 Unix socket은 DB 컨테이너
내부에서만 사용하며 Worker에 공유하지 않는다.
실제 모델 도입 시에도 모델/가중치 digest와 이 네트워크 구성을 유지한 별도 검증이 필요하다.

## 기본 도구를 숨기는 것만으로 해결하지 않는 이유

고정 커밋 `a89795a`의 요청 경로를 확인했다.

| 경로 | 확인한 소스 | 이번 검증 |
|---|---|---|
| SDK 기본 도구·Bash | [worker.go](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/agent/worker.go#L368), [toolcatalog.go](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/agent/toolcatalog.go#L30) | 실제 command test가 공유 Bash executor를 실행하여 직접 연결 실패 확인 |
| 사용자 command/Python/HTTP | [customtool.go](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/customtool.go#L352) | 실제 `/api/tools/custom/test` 호출. 직접 대상/외부 canary 차단 및 어댑터 경유 GET 성공 |
| 기록 프록시 | [HTTP proxy transport](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/customtool.go#L482) | 실제 프록시 경유 요청의 대상/외부 연결 차단 |
| MCP stdio/HTTP/SSE | [mcpdiscover.go](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/mcpdiscover.go#L24), [client.go](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/mcphttp/client.go#L96) | 소스 확인. stdio 자식/HTTP 클라이언트도 같은 네트워크 경계 적용. 실제 MCP 세션은 미검증 |
| 자동 DNS/HTTP 자산 보강 | [enrich.go](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/enrich/enrich.go#L92), [Worker 연결](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/agent/worker.go#L366) | 소스 확인. DNS/직접 HTTP/프록시의 공통 네트워크 경계 차단 확인. 보강 작업 자체 미실행 |

이 경로를 프롬프트나 DB 도구 목록만으로 제한하지 않는다. 실행기/자식 프로세스에 동일한 OS
격리를 적용한다. 검증용 canary만 별도 internal bridge에 두고, 양성 대조에서 실제 수신한 뒤
Worker·프록시에서 추가 수신이 없음을 비교한다. bridge로 잘못 기동한 음성 대조 컨테이너는
격리 검사에서 exit 78로 중단된다.

## 이번 완료 범위와 다음 작업

버전 고정, 격리된 실행 환경, 실제 #104 어댑터와 Memos를 통한 통신/수신 기록 검증까지 #105다.
근거는 기존 5필드를 그대로 반환하며, 어댑터 HTTP 409·경계 거부와 대상 HTTP 403을 구분한다.
새 BOLA 판정 규칙이나 탐지 성능 평가는 추가하지 않는다.

모델 채널의 503 probe는 추론 서비스 설치나 모델 호출 성공을 뜻하지 않는다. #106에서 실제
모델 버전·가중치를 고정하고 GET 도구를 Worker에 등록하여 모델이 선택한 실제 호출 기록을
검증한다. #95의 의심 구간 설명용 모델 연결 완료를 선행 조건으로 삼지 않는다. 그 전에도
기존 설정 기반 읽기 검사는 같은 공통 근거를 제공한다.

재현 명령과 결과는 [실행 안내](../src/scopeweaver_lab/README.md),
[검증 기록](../docs/target-connection/2026-11-02-scopeweaver-issue105/README.md)을 참조한다.
