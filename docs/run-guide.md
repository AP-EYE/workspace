# AP-EYE 대시보드와 프로젝트 실행 안내

Memos를 보려면 **Memos 테스트 운영 화면(52181)**을 실행한다. 일반 운영 화면(52180)은 DB와 로그인 계정이 다르다. 이 문서는 Windows PowerShell 기준으로 AP-EYE 레포의 실행 경로를 모았다.

기준: 2026-11-02 `develop`의 `02938b2`. Memos 지속 환경은 [PR #102](https://github.com/AP-EYE/workspace/pull/102)에 포함돼 병합됐다. 기존 문서에 남은 “병합 전” 안내보다 이 기준을 우선한다. 다른 프로젝트 레포의 실행이나 미병합 PR의 기능은 아래 공통 실행에 포함하지 않는다.

## 1. 실행할 화면 선택

| 목적 | 실행 항목 | 기본 주소 | 로그인·데이터 |
|---|---|---|---|
| Memos 앱 요청과 검사 결과 확인 | Memos 테스트 운영 화면 | http://127.0.0.1:52181 | 실행별 테스트 DB와 생성 계정 |
| 메모를 작성·조회해 시험 요청 발생 | Memos 앱의 게이트웨이 | http://127.0.0.1:58091 | Memos용 생성 계정 |
| 실제로 준비한 명세·로그·대상 관리 | 일반 운영 화면 | http://127.0.0.1:52180 | 개발 DB, 직접 만든 계정 |
| 합성 데이터로 플랫폼 흐름 확인 | 합성 데모 대시보드 | http://127.0.0.1:52173 | 웹 로그인 없음, 합성 입력 |
| 별도 로컬 앱의 요청 관측 | 대상 앱 게이트웨이 | http://127.0.0.1:58090 | 예시 포트, 대상 앱 계정 |
| 완료한 CLI 검사 결과 열기 | 읽기 전용 결과 화면 | http://127.0.0.1:52174 | 별도 웹 로그인 없음 |
| 내장 테스트 API 호출 | 개발용 게이트웨이 | http://127.0.0.1:58080 | 합성 API, 운영 수집과 구분 |
| 이전 한국어 분류 실험 | 킥오프 실험실 | http://127.0.0.1:8810/privacy-lab | `notes/`의 별도 실행 환경 |

모든 서비스를 한꺼번에 켤 필요는 없다. Memos 시연에는 PostgreSQL, Memos 앱·게이트웨이, 테스트 운영 화면만 필요하다. 현재 `develop`의 자동 구간 분석·LLM·ARTEX 연결은 이 명령들로 활성화되지 않는다.

## 2. 공통 준비

Python 3.10 이상, Docker Desktop의 Linux 컨테이너 엔진을 준비한다. 합성 데모의 `npm` 명령과 전체 회귀 검사에는 Node.js와 npm도 필요하다. 브라우저 자동 검증에만 Playwright가 추가로 필요하다.

아래 경로는 자신의 **최신 코드가 있는 레포 루트**로 바꾼다. 폴더 이름이 같아도 다른 브랜치·worktree면 코드가 다를 수 있다.

```powershell
$repoRoot = 'D:\SJH_Data\Projects\workspace'
Set-Location $repoRoot
git status --short --branch
git log -1 --oneline
```

변경이 없는 체크아웃에서 `git switch develop`, `git pull --ff-only`로 최신화한다. 미커밋 작업이 있으면 해당 폴더를 그대로 두고 별도 체크아웃을 사용한다. 신규 PC는 다음처럼 받을 수 있다.

```powershell
git clone --branch develop https://github.com/AP-EYE/workspace.git workspace
Set-Location workspace
$repoRoot = (Get-Location).Path
```

레포 루트에서 가상환경을 한 번 준비한다. 활성화 스크립트를 쓰지 않아 PowerShell 실행 정책을 바꿀 필요가 없다.

```powershell
python -m venv .venv
& "$repoRoot\.venv\Scripts\python.exe" -m pip install -r "$repoRoot\src\platform_demo\requirements.txt"
# 현재 터미널의 python과 npm 하위 프로세스가 같은 가상환경을 쓰게 한다.
$env:PATH = "$repoRoot\.venv\Scripts;$env:PATH"
Set-Location "$repoRoot\src"
docker info --format '{{.ServerVersion}}'
docker compose -p src up -d --wait postgres
docker compose -p src ps
```

이하 Python 명령은 위 준비를 마친 `src/` 터미널 기준이다. 새 터미널에서도 `$repoRoot`, `PATH`, 작업 폴더를 다시 설정한다. compose 프로젝트 이름은 `src`로 통일해 같은 로컬 PostgreSQL 볼륨을 사용한다. 기존 DB를 다른 compose 프로젝트로 만들었다면 그 이름을 유지한다. 이름을 바꾸면 별도 볼륨이 선택돼 계정과 데이터가 사라진 것처럼 보일 수 있다.

## 3. Memos 테스트 운영 화면

### 처음 시작

```powershell
Set-Location "$repoRoot\src"
python -m ap_eye.tests.run_memos_target start
python -m ap_eye.tests.run_memos_target ops
```

`start`는 Memos·게이트웨이와 테스트 계정을 준비한다. `ops`는 전용 테스트 DB와 대시보드를 열며, 실행 터미널을 열어 둔다. DB 생성 권한이 필요하다. PostgreSQL 접속 설정은 `AP_EYE_DATABASE_URL`을 따르고, 미설정 시 로컬 개발 접속을 사용한다. 기존 일반 운영 DB 대신 `ap_eye_memos_<실행ID>_test`를 사용한다.

대시보드는 http://127.0.0.1:52181, Memos 앱은 http://127.0.0.1:58091 로 연다. `18090`은 앱 직접 포트이므로 이 주소로 보낸 요청은 게이트웨이 로그에 남지 않는다.

### 계정 확인

다른 준비된 터미널의 `src/`에서 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target status
```

출력의 `login_guide` 파일을 로컬 편집기로 연다. 위치는 `src/.runtime/memos-target/<실행ID>/login-accounts.txt`다.

- AP-EYE의 `admin`, `analyst`, `viewer`와 Memos의 `alice`, `bobby`는 서로 다른 계정이다.
- 비밀번호는 실행마다 생성된다. 파일에 적힌 해당 서버의 값을 사용한다.
- 일반 운영 화면(52180)의 비밀번호와 DB 접속용 `ap_eye_dev`를 이 화면에 입력하지 않는다.
- `.runtime`의 계정·쿠키 파일은 PR에 넣지 않는다. 다른 worktree의 계정 파일은 그 worktree의 실행에만 해당한다.

### 이전 환경 다시 켜기

대시보드만 종료했다면 같은 worktree의 `src/`에서 `ops`만 다시 실행한다. Docker Desktop 재시작으로 컨테이너도 꺼졌다면 먼저 아래처럼 확인한다.

```powershell
$state = Get-Content .runtime/memos-target/current.json -Raw | ConvertFrom-Json
$state | Select-Object run_id, status, app_port, gateway_port, ops_port
docker ps -a --filter "name=apeye-memos99-$($state.run_id)" --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
```

`status`가 `ready`이고 해당 실행의 앱·게이트웨이 컨테이너가 남아 있을 때만 재시작한다. 같은 worktree·실행 ID인지 확인한 다음 실행한다.

```powershell
docker compose -p src up -d --wait postgres
docker start "apeye-memos99-$($state.run_id)-app"
docker start "apeye-memos99-$($state.run_id)-gateway"
python -m ap_eye.tests.run_memos_target ops
```

`stop`으로 정리했거나 컨테이너가 없으면 위 재개 명령을 쓰지 않는다. 정상 정리된 환경은 `start`로 새로 만든다. 상태가 `ready`인데 자원이 없어 새 시작도 거부되면 `stop`으로 해당 실행을 정리한 뒤 `start`한다. 새 실행은 계정·DB가 달라지므로 새 `login_guide`를 확인한다. `current.json`을 직접 수정하지 않는다.

### 화면 사용과 검사

1. Memos 앱에 로그인해 메모를 조회한다.
2. AP-EYE 인벤토리에서 `status` 출력의 `openapi` 파일과 로컬 게이트웨이 로그를 반영한다.
3. 능동 검사에서 출력의 `scan_config` 파일을 선택한다. 대상·계정·객체·GET 10회 범위를 미리 본 뒤 승인한다.

CLI 검사는 별도 터미널에서 다음과 같이 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target scan --approve
```

보고서는 실행 폴더의 `scan/report.json`, `scan/report.md`에 저장된다. CLI 결과가 운영 화면 이력에 자동 반영되지는 않는다. 이 환경은 시험 요청이며 실제 운영 트래픽이나 탐지율 측정 결과가 아니다. 차트의 15초 갱신도 자동 분석·능동 검사 실행을 뜻하지 않는다.

### 종료

`ops` 터미널에서 `Ctrl+C`를 누른다. Memos 환경까지 정리하려면 다음 명령을 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target stop
```

자기 실행의 컨테이너·네트워크만 정리하고 테스트 DB와 로컬 증거는 보관한다. 단순히 대시보드만 끌 때는 `stop`할 필요가 없다.

## 4. 일반 운영 화면

```powershell
Set-Location "$repoRoot\src"
docker compose -p src up -d --wait postgres
$env:AP_EYE_DATABASE_URL = 'postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye'
# 최초 한 번만 실행한다. 이미 있는 계정에는 실행하지 않는다.
python -m ap_eye.ops create-user admin admin
```

프롬프트에 10자 이상의 새 비밀번호를 두 번 입력한다. 그다음 서버를 실행한다.

```powershell
python -m ap_eye.ops
```

http://127.0.0.1:52180 에서 생성한 `admin` 계정으로 로그인한다. 기본 웹 비밀번호는 없다. `ap_eye_dev`는 개발용 PostgreSQL 접속 비밀번호다. `create-user`는 비밀번호 재설정 명령이 아니며, 기존 이름으로 실행하면 중복 계정 오류가 난다.

다른 역할이 필요하면 `python -m ap_eye.ops create-user analyst analyst` 또는 `python -m ap_eye.ops create-user viewer viewer`를 실행한다. 비밀번호를 잊었다면 새 계정을 무작정 만들지 말고 해당 DB의 관리 절차로 재설정한다. 종료는 서버 터미널의 `Ctrl+C`다.

실제 명세·로그를 반영하기 전에는 미실행·미연결 표시가 정상이다. 일반 화면은 내장 데모의 `.runtime/gateway/access.log`를 운영 입력으로 받지 않는다. 아래 대상 앱 연결이나 Memos 전용 환경을 목적에 맞게 사용한다.

## 5. 별도 로컬 앱을 게이트웨이에 연결

대상 HTTP 앱은 먼저 따로 실행한다. 게이트웨이가 대상 앱을 설치하거나 계정을 생성하지는 않는다. `src/`에서 로컬 설정 파일을 만든다.

```powershell
New-Item -ItemType Directory -Force .runtime/target-gateway/logs | Out-Null
if (!(Test-Path .runtime/target-gateway/gateway.env)) {
    Copy-Item target-gateway.env.example .runtime/target-gateway/gateway.env
}
python -c "from pathlib import Path; import secrets; p=Path('.runtime/target-gateway/gateway.env'); s=p.read_text(encoding='utf-8'); p.write_text(s.replace('AP_EYE_LOG_KEY=\n', 'AP_EYE_LOG_KEY='+secrets.token_hex(32)+'\n'), encoding='utf-8')"
notepad .runtime/target-gateway/gateway.env
```

`AP_EYE_TARGET_UPSTREAM=host.docker.internal:9000`의 `9000`을 실제 앱 HTTP 포트로, `AP_EYE_API_PREFIX=/api/`를 실제 API 접두사로 바꾼다. 게이트웨이 예시 포트는 `58090`이다. 생성한 지문 키는 로컬에 보관한다.

```powershell
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml config --quiet
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml up -d
# 52180 서버가 이미 있으면 그 터미널에서 Ctrl+C로 끈 다음 실행한다.
.\run-ops-target.bat
```

앱은 http://127.0.0.1:58090 을 거쳐 사용하고, AP-EYE는 http://127.0.0.1:52180 으로 연다. 계정은 4.에서 만든 일반 운영 계정이다. 그래프는 `.runtime/target-gateway/logs/access.log`를 읽으며, 인벤토리 반영과 검사 승인은 별도로 수행한다. HTTPS·WebSocket·쿠키 도메인 제약은 대상 앱에 맞는 설정이 추가로 필요하다.

종료는 운영 화면의 `Ctrl+C` 후 다음과 같다. 대상 앱은 그 앱의 종료 방법을 따른다.

```powershell
docker compose --env-file .runtime/target-gateway/gateway.env -f docker-compose.target.yml stop
```

## 6. 합성 데모와 개발용 게이트웨이

```powershell
Set-Location "$repoRoot\src"
docker compose -p src up -d --wait
Set-Location platform_demo
npm run dev
```

http://127.0.0.1:52173 을 연다. `npm install`은 필요 없다. `npm run dev`는 모의 분석기 학습 후 데모 서버를 연다. 인벤토리 시작 시 합성 명세와 개발 로그를 DB에 반영하므로 운영 데이터가 있는 DB를 `AP_EYE_DATABASE_URL`로 지정하지 않는다. DB가 없으면 일부 화면이 대체 목록을 보여줄 수 있으므로 이를 전체 연결 성공으로 보지 않는다.

서버 없이 결과만 만들거나 행동 규칙을 재생하려면 다음을 사용한다.

```powershell
python run_demo.py
python run_behavior_rules.py
```

데모 결과는 `src/platform_demo/output/`에 저장된다. 행동 규칙의 기본 입력은 합성 재생 자료이며 BOLA 판정이나 실트래픽 정확도가 아니다. 기본 게이트웨이 `58080`은 내장 테스트 API로 연결된다. 데모 종료는 `Ctrl+C`, 개발 컨테이너 중지는 `src/`에서 `docker compose -p src stop gateway test-api`다.

## 7. 설정 기반 CLI 검사와 일회용 Memos 검증

`src/`에서 본인이 준비한 로컬 앱, 서로 다른 테스트 계정, 객체·정책에 맞게 `examples/memos-local.json`을 복사·수정한다. 예제의 URL·계정 ID·객체 ID를 다른 환경에 그대로 적용하지 않는다. 인증값은 설정 파일 대신 현재 터미널 환경변수로 전달한다.

```powershell
$env:AP_EYE_MEMOS_BOB_COOKIE = '<실제 bob 계정의 Cookie 헤더 값>'
$env:AP_EYE_MEMOS_ALICE_COOKIE = '<실제 alice 계정의 Cookie 헤더 값>'
python -m ap_eye.scan --config examples/memos-local.json --output .runtime/memos-scan --approve --serve --port 52174
```

위 자리표시는 실제 인증값으로 바꿔야 한다. 승인한 설정의 GET 범위만 검사하고 결과를 `.runtime/memos-scan/report.json`, `report.md`에 저장한다. 완료 후 `52174`의 읽기 전용 화면이 열린다. 화면을 새로고침해도 재검사하지 않으며 종료는 `Ctrl+C`다. 일반 운영 화면에서 검사할 때는 인증 환경변수 이름을 `AP_EYE_TARGET_` 접두사로 바꾸고 설정의 참조도 맞춰야 한다.

지속 서버 없이 일회용 Memos 연결 검증만 하려면 다음을 실행한다.

```powershell
python -m ap_eye.tests.run_memos_integration --output .runtime/memos54
```

이 명령은 임시 Memos 컨테이너·계정·메모를 만들고 GET 10회 검사 뒤 자신이 만든 컨테이너를 제거한다. 지속 Memos 환경의 시작 명령과 구분한다.

## 8. 테스트와 브라우저 검증

테스트는 별도 `*_test` DB를 사용한다. `AP_EYE_TEST_DATABASE_URL`에는 데이터가 있는 개발 DB나 지속 Memos DB를 지정하지 않는다. 아래 DB 이름은 테스트가 자동 준비하는 기본 `ap_eye_test`다. 테스트들은 표를 비우므로 테스트 DB를 공유하는 다른 실행과 동시에 돌리지 않는다.

```powershell
Set-Location "$repoRoot\src"
docker compose -p src up -d --wait
# 기본 테스트 DB를 자동 생성하도록 기존 사용자 지정 설정을 현재 터미널에서 해제한다.
Remove-Item Env:AP_EYE_TEST_DATABASE_URL -ErrorAction SilentlyContinue
python -m unittest discover -v -s ap_eye/tests -t .
# 또는 플랫폼·데모·Node 화면 검사를 한 번에 실행한다.
Set-Location platform_demo
npm test
```

다른 테스트 DB를 직접 준비했다면 그 접속 문자열을 `AP_EYE_TEST_DATABASE_URL`에 지정할 수 있다. 이 변수를 지정하면 기본 DB 자동 생성은 실행하지 않으므로 DB를 먼저 만들어야 한다. DB·게이트웨이가 없으면 일부 테스트가 건너뜀으로 표시된다. 종료 코드뿐 아니라 건너뛴 검사의 조건도 확인한다.

브라우저 검증은 추가 설치 후 `src/`에서 실행한다.

```powershell
python -m pip install playwright
python -m playwright install chromium
python -m ap_eye.tests.run_ops_browser
```

Memos의 `start`와 `ops`가 실행 중이면 아래 검증도 사용할 수 있다. 두 검증은 현재 실행의 테스트 DB·명세·로그·검사 이력을 변경한다.

```powershell
python -m ap_eye.tests.run_memos_target_browser
python -m ap_eye.tests.run_inventory_browser
```

## 9. 이전 실험과 별도 연구 실행

킥오프 실험실은 현재 플랫폼과 별도의 코드·의존성·모델을 사용한다. `uv`와 Python 3.12 환경이 필요하다. [설치 안내](../notes/양유상/데모코드/docs/korean-jev-demo.md)와 [기존 README](../notes/양유상/데모코드/README.md)에 따라 모델과 런타임을 준비한 뒤 실행한다.

```powershell
Set-Location "$repoRoot\notes\양유상\데모코드"
.\start-demo.ps1 -WithJev
```

접속 주소는 http://127.0.0.1:8810/privacy-lab 이다. 종료는 같은 폴더의 `.\stop-demo.ps1`를 사용한다. 이 실험의 모델·결과를 현재 플랫폼에 연결된 것으로 해석하지 않는다.

Akto·ARTEX·ScopeWeaver의 과거 비교 실험은 이미지 digest·별도 소스·계정·요청 예산을 고정한 연구 실행이다. 현재 플랫폼 기동 명령과 합쳐 실행하지 않는다. 각각 [Akto 재현 안내](akto/reproduction/README.md), [Akto 구성 A](akto/three-way-eval/2026-10-24-A-memos36/README.md), [ARTEX 구성 B](akto/three-way-eval/2026-10-24-B-memos36/README.md), [결합 구성 C](akto/three-way-eval/2026-10-26-C-memos36/README.md)의 준비·실행 조건을 따른다. 미병합 어댑터·모델 기능은 해당 PR 브랜치의 안내를 확인한다.

## 10. 자주 발생하는 오류

| 증상 | 확인과 조치 |
|---|---|
| `psycopg.errors.ConnectionTimeout` | Docker Desktop을 켜고 `src/`에서 `docker compose -p src up -d --wait postgres` 실행. `docker compose -p src ps`에서 healthy와 `55432` 바인딩 확인 |
| `No module named ap_eye` | `src/`에서 실행하는지, 올바른 체크아웃·가상환경인지 확인 |
| `run_memos_target` 모듈이 없음 | Memos 기능이 병합된 최신 코드인지 확인. 기존 worktree의 미커밋 파일을 지우거나 덮어쓰지 않음 |
| 로그인 비밀번호가 안 맞음 | `52180` 일반 계정, `52181`의 해당 실행 `login_guide`, `58091` Memos 계정을 구분. DB 비밀번호는 웹 로그인 값이 아님 |
| `A fixture already exists` | `start` 반복 대신 기존 실행을 재개. 새 환경이 필요하면 `ops` 종료 후 `stop`, `start` 순서로 수행 |
| `Fixture is stopped` | current 상태와 컨테이너 확인 후 3.의 재개 또는 새 실행 절차 사용 |
| 포트 사용 중 | `Get-NetTCPConnection -LocalPort 52180,52181,52173 -State Listen -ErrorAction SilentlyContinue`로 확인. 프로세스를 무작정 종료하지 말고 해당 서버 터미널에서 종료 |
| 차트에 새 요청이 없음 | Memos는 `58091`, 별도 앱은 설정한 게이트웨이 주소로 접속했는지 확인. 원래 앱 포트로 보낸 요청은 게이트웨이에 안 남음 |
| 전체 컨테이너를 끄고 싶음 | 사용 중인 Memos는 전용 `stop` 사용. 개발 DB도 필요 없을 때만 `docker compose -p src stop` 실행. DB 볼륨 삭제 명령은 사용하지 않음 |

포트를 바꿀 때는 일반 운영 화면의 `AP_EYE_OPS_PORT`, 합성 데모의 `AP_EYE_PORT`, Memos 최초 시작의 `--app-port`, `--gateway-port`, `--ops-port`를 사용한다. Memos 계정 파일에 적힌 실제 주소도 함께 확인한다.

## 근거 파일

- [플랫폼 구조·실행](../src/README.md), [의존성](../src/platform_demo/requirements.txt), [npm 명령](../src/platform_demo/package.json)
- [Memos 실행기](../src/ap_eye/tests/run_memos_target.py), [지속 환경 상세](../src/memos-test-target.md)
- [운영 화면 진입점](../src/ap_eye/ops/__main__.py), [계정 구현](../src/ap_eye/ops/auth.py)
- [개발 compose](../src/docker-compose.yml), [대상 앱 연결](../src/target-gateway.md), [대상 compose](../src/docker-compose.target.yml)
- [CLI 검사](../src/ap_eye/scan.py), [설정·판정 계약](../src/target-connection.md)
