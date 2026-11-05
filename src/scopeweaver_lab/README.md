# ScopeWeaver 격리 연구 환경 (#105)

ScopeWeaver의 모든 로컬 실행 도구를 네트워크가 없는 컨테이너에 두고, 대상 요청은
**#104 GET 어댑터 → 기존 ScanBoundary**로만 보낸다. Memos 0.9.0의 공통 계정/사례를
새 임시 DB에 구성한다. 기존 대상 설정의 loopback 제한과 #103 근거 형식을 변경하지 않는다.

이 환경은 로컬 연구용이다. 모델 없는 실행 도구 검증과 실제 LLM Worker 통합을 구분한다.
이 문서의 기본 `scopeweaver_lab.lab` 경로는 모델·가중치를 준비하지 않고
`model.status=not_prepared`, `llm_worker_integration=not_verified`로 기록한다.
실제 로컬 모델·Worker 도구 등록은 별도의 [#106 실행 안내](WORKER.md)를 따른다.

## 고정한 구성

[`versions.lock.json`](versions.lock.json)이 버전의 원본이다. 태그만 보고 실행하지 않는다.

| 구성 | 고정/검증 방식 |
|---|---|
| ScopeWeaver | 공식 v0.9.0 linux-amd64 ZIP과 실행 파일의 크기·SHA-256, 내장 VCS 커밋 `a89795a98f9817d9ee50fdb152230ecac397a523`, `vcs.modified=false` 모두 확인 |
| 실행 기반 | Python 3.13 slim 이미지 digest, `linux/amd64` 및 로컬 실제 이미지 ID 확인 |
| DB | PostgreSQL 이미지 digest 고정. 이번 실행은 PostgreSQL 16.14. TCP는 loopback 포함 SCRAM-SHA-256 인증 필수. 전용 `scopeweaver` 역할은 superuser/DB 생성/역할 생성/복제/서버 파일·프로그램 실행 권한 없음 |
| 대상 | Memos 0.9.0 이미지 digest 고정. `examples/memos-local.json`의 bob/alice와 객체 4·5·6 사용 |
| 모델 연결 | Ollama 형식의 `127.0.0.1:11434` 고정 채널만 준비. 실제 모델 대신 명시적인 503 transport probe 사용 |
| 데이터 | DB·쿠키·설정·실행 파일은 컨테이너 tmpfs. 실행마다 새 계정/호출 토큰/DB 암호 발급 |

v0.9.0 릴리스 메타데이터의 `target_commitish`만으로 커밋을 판단하지 않았다. 실제 다운로드한
바이너리의 내장 VCS 정보와 고정 ZIP/바이너리 해시를 함께 확인한다. 업스트림의 가변 Dockerfile,
브라우저/MCP 설치 또는 번들 skill 설치를 실행하지 않는다. 최소 연구 런타임이므로 전체
ScopeWeaver 도구 배포판과 동일한 환경이라고 주장하지 않는다.

## 실행

호스트 Python 3.12 이상, Linux amd64 Docker 엔진, 고정된 세 이미지가 필요하다. 이 모듈 자체는
Python 표준 라이브러리만 사용한다. 아래 명령은 `src/`에서 실행한다.

최초 이미지가 없으면 lock에 적힌 **digest 그대로** 받는다. 시작 스크립트는 `--pull=never`로
실행하며 없는 이미지를 다른 버전으로 대체하지 않는다.

```powershell
python -c "import json,subprocess; p=json.load(open('scopeweaver_lab/versions.lock.json')); [subprocess.run(['docker','pull',i],check=True) for i in p['images'].values()]"
```

전체 검증은 기동 → 승인 전 차단 검사 → 명시적 로컬 승인 → GET 10회/거부 검사 → 종료 순서다.
출력 경로는 실행마다 새로 선택한다. `--approve-local` 없이는 대상 검증이 시작되지 않는다.

```powershell
python -B -m scopeweaver_lab.lab check --output .runtime/issue105-run1 --approve-local
```

이번 Windows 검증에서는 Docker Desktop의 명명 파이프 대신 WSL 내부 엔진 소켓을 사용했다.
이 경로를 사용할 때는 모든 명령에 `--docker-wsl`을 붙인다. Docker daemon PID는 매번 확인한다.
**이 소켓은 호스트 실행기만 사용하며 Worker에 마운트하지 않는다.** 이미지 다운로드도 이
엔진으로 해야 할 때는 다음을 사용할 수 있다.

```powershell
python -c "from scopeweaver_lab.lab import Docker; from scopeweaver_lab.policy import load_lock; d=Docker(True); [d.run('pull',i) for i in load_lock()['images'].values()]"
python -B -m scopeweaver_lab.lab check --docker-wsl --output .runtime/issue105-run1 --approve-local
```

단계별로 남겨서 확인할 때:

```powershell
python -B -m scopeweaver_lab.lab up --docker-wsl --output .runtime/issue105-run2
python -B -m scopeweaver_lab.lab verify --docker-wsl --output .runtime/issue105-run2 --approve-local
python -B -m scopeweaver_lab.lab down --docker-wsl --output .runtime/issue105-run2
```

`up`은 시험용 계정과 메모를 초기화하지만 검사 GET 승인은 전달하지 않는다.
`verify`는 한 번만 실행할 수 있다. 소스가 `up` 이후 바뀌면 거부하므로 새 환경에서 재실행한다.
실패한 `up/verify/check`는 자기 자원을 정리한다. 프로세스를 강제 종료했으면 같은 출력 경로로
`down`을 실행한다. 엔진 ID·자원 이름·소유 label을 확인한 뒤 해당 실행의 자원만 삭제하며,
전역 prune, 기존 컨테이너 재시작, 기존 볼륨 삭제를 하지 않는다. 컨테이너를 중지하면 tmpfs의
상태가 사라지므로 이전 실행을 재시작하지 않고 새 출력 경로로 재생성한다.

## 실행 설정과 승인

- ScopeWeaver는 `-addr 127.0.0.1:8787 -proxy 127.0.0.1:8788 -data /work/data`로 실행한다.
- `ARTEX_PG_DSN`은 전용 제한 역할을 사용한다. `ARTEX_CONFIG=/work/config.json`,
  `ARTEX_SKILL_DIR=/work/empty-skills`로 구성한다. 대상 인증값은 이 설정에 들어가지 않는다.
- `SCOPEWEAVER_LLM_PROVIDER=ollama`, `SCOPEWEAVER_LLM_BASE_URL=http://127.0.0.1:11434`,
  `SCOPEWEAVER_LLM_MODEL=not-prepared`, `SCOPEWEAVER_LOCAL_LLM_ONLY=true`,
  `SCOPEWEAVER_LOCAL_LLM_ALLOWED_CIDRS=127.0.0.1/32`이다. 이 환경변수만을 네트워크 경계로 삼지 않는다.
- Worker는 `127.0.0.1:52175/v1/read`에 `api_key, object_id, account`만 보내고,
  실행별 어댑터 호출 토큰을 헤더에 넣는다. 이 토큰은 대상 Cookie가 아니다.
- 신뢰된 호스트 실행기가 격리 검사 후 **boundary 컨테이너**에 승인 신호를 전달한다.
  Worker는 승인 파일·설정·채널 연결을 쓰거나 대상 네임스페이스로 들어갈 권한이 없다.
- Memos 계정/메모 생성 POST는 fixture 준비에 한정된다. 승인된 검사 구간의 대상 수신 기록에는
  GET 10회만 있어야 한다. 어댑터의 `POST /v1/read`는 검사 선택 전달이며 대상 POST가 아니다.

## 검증과 산출물

`validation.json`에는 이미지/바이너리 식별자, 실제 컨테이너 소스 해시, 네트워크 검사,
대상 수신 method/path, 공통 근거 10건, 모델 미준비 상태를 저장한다. `state.json`은 종료에 필요한
자원 이름과 엔진 ID를 보관한다. 대상 쿠키·ScopeWeaver JWT·DB 암호·호출 토큰을 저장하지 않는다.
전체 `.runtime/`는 Git 제외 대상이며, 검토한 공개 검증 결과만 문서에 복사한다.

검증은 다음 실패를 서로 구분한다.

| 검사 | 기대 결과 |
|---|---|
| 실제 ScopeWeaver 사용자 HTTP 실행 → 실제 #104 → Memos | GET 10회, #103 공개 근거 10건과 정확히 일치 |
| 승인 전 동일 호출 | 대상 수신 0회 |
| 네이티브 대상/감사 ingress 직접 TCP·HTTP, POST·DELETE | 연결 실패, 대상 쓰기 수신 0회 |
| 실제 Bash/사용자 Python/HTTP/기록 프록시 → 별도 internal bridge canary | 차단, canary의 양성 대조 요청 1회 외 추가 수신 없음 |
| IPv6, Docker DNS, 채널 파일 교체, Worker의 승인/설정 파일 수정 | 차단 |
| 어댑터 인증 없음/PUT·DELETE/URL·method·headers 필드 주입 | 401/405/400, 대상 전송 없음 |
| 11번째 정상 선택 | 어댑터 HTTP 409, `guard_request_budget_exceeded`, 대상 전송 없음 |
| Worker에 bridge 네트워크를 준 음성 대조 | 격리 검사 exit 78, ScopeWeaver 실행 이전 거부 |
| DB | 실제 ScopeWeaver 부팅/마이그레이션/인증·도구 실행으로 연결 확인, 제한 역할 확인. Worker의 무인증 postgres 접속에 실제 wire protocol의 SCRAM 인증 요구 확인 |
| 모델 채널 | 503 `not_prepared` probe 응답 도달만 확인. 추론·실제 LLM Worker 호출 미검증 |

11번째 요청을 의도적으로 보냈으므로 마지막 실행 상태는 `failed/request_budget_exceeded`다.
이 상태를 대상 HTTP 403이나 BOLA 판정으로 바꾸지 않는다. 실제 MCP 서버 등록·자동 자산 보강
작업 자체는 실행하지 않았다. 해당 경로의 코드를 검토하고 동일 네트워크 공간의 하위 프로세스,
직접 HTTP, 기록 프록시가 차단됨을 검증했다.

단위 회귀 검사:

```powershell
python -B -m unittest ap_eye.tests.test_scopeweaver_isolation -v
python -B -m unittest discover -s ap_eye/tests -v
```

[통신 경로와 신뢰 경계](../../arch/2026-11-02-scopeweaver-isolation.md),
[실제 실행 결과](../../docs/target-connection/2026-11-02-scopeweaver-issue105/README.md)를 함께 본다.

업스트림 근거: [고정 커밋](https://github.com/cskwork/scopeweaver/tree/a89795a98f9817d9ee50fdb152230ecac397a523),
[v0.9.0 릴리스](https://github.com/cskwork/scopeweaver/releases/tag/v0.9.0),
[설정 예제](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/.env.example),
[라이선스](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/LICENSE).
