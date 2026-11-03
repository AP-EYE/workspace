# Memos 대시보드와 앱 실행 안내

Windows PowerShell에서 AP-EYE 대시보드와 Memos 앱을 켜고, 각 화면의 ID·비밀번호를 확인하는 방법이다.

| 화면 | 기본 주소 | 계정 |
|---|---|---|
| AP-EYE Memos 테스트 운영 화면 | http://127.0.0.1:52181 | `admin`, `analyst`, `viewer` |
| Memos 앱 | http://127.0.0.1:58091 | `alice`, `bobby` |

두 화면은 각각 로그인한다. ID·비밀번호는 같은 실행의 `login-accounts.txt`에서 확인한다. 실제 비밀번호는 문서에 적지 않는다.

기준: 2026-11-02 `develop`의 `02938b2`. Memos 환경은 [PR #102](https://github.com/AP-EYE/workspace/pull/102)에 포함돼 병합됐다. 기존 상세 문서의 “병합 전” 표기는 이 기준으로 읽는다.

## 1. 최초 준비

Python 3.10 이상과 Docker Desktop의 Linux 컨테이너 엔진을 준비한다. 이 두 화면에는 Node.js·npm이 필요하지 않다.

아래 `$repoRoot`를 최신 코드가 있는 실제 레포 경로로 바꾼다. 이후에도 같은 폴더에서 실행해야 기존 계정·설정을 찾을 수 있다.

```powershell
$repoRoot = 'D:\SJH_Data\Projects\workspace'
Set-Location $repoRoot
git status --short --branch
git log -1 --oneline
```

변경 없는 체크아웃은 `git switch develop`, `git pull --ff-only`로 최신화한다. 미커밋 작업이 있으면 그대로 보존하고 별도 체크아웃을 사용한다. 신규 PC는 `git clone --branch develop https://github.com/AP-EYE/workspace.git`으로 받을 수 있다.

레포 루트에서 가상환경을 한 번 준비한다.

```powershell
python -m venv .venv
& "$repoRoot\.venv\Scripts\python.exe" -m pip install -r "$repoRoot\src\platform_demo\requirements.txt"
```

이후 실행할 때마다 해당 터미널에서 다음을 설정한다. 가상환경 활성화 스크립트나 실행 정책 변경은 필요 없다.

```powershell
$env:PATH = "$repoRoot\.venv\Scripts;$env:PATH"
Set-Location "$repoRoot\src"
docker info --format '{{.ServerVersion}}'
docker compose -p src up -d --wait postgres
```

`-p src`는 기본 로컬 PostgreSQL의 compose 프로젝트 이름이다. 기존 DB가 다른 프로젝트 이름을 사용한다면 그 이름을 유지한다. 이름을 바꾸면 다른 볼륨이 선택될 수 있다. Memos는 PostgreSQL 안에 실행별 `ap_eye_memos_<실행ID>_test` DB를 따로 만들므로 DB 생성 권한이 필요하다. 접속은 `AP_EYE_DATABASE_URL`, 미설정 시 기본 로컬 개발 접속을 사용한다.

## 2. 처음 두 화면 켜기

준비를 마친 `src/` 터미널에서 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target start
python -m ap_eye.tests.run_memos_target ops
```

`start`가 Memos 앱·게이트웨이와 계정을 준비하고, `ops`가 AP-EYE 대시보드를 연다. `ops`를 실행한 터미널은 열어 둔다.

- AP-EYE 대시보드: http://127.0.0.1:52181
- Memos 앱: http://127.0.0.1:58091

Memos는 `58091`로 접속해야 요청이 게이트웨이 로그에 남는다. 포트 충돌 시 최초 `start`에 `--app-port 18092 --gateway-port 58093 --ops-port 52183`처럼 지정하고 출력된 실제 주소로 접속한다.

이미 만든 환경이 있으면 `start`를 반복하지 말고 4.의 재개 방법을 사용한다.

## 3. ID·비밀번호 확인하고 로그인하기

별도 PowerShell 창에서 **같은 레포 경로**를 지정한 뒤 실행한다.

```powershell
$repoRoot = 'D:\SJH_Data\Projects\workspace'
$env:PATH = "$repoRoot\.venv\Scripts;$env:PATH"
Set-Location "$repoRoot\src"
python -m ap_eye.tests.run_memos_target status
```

출력의 `login_guide`가 현재 실행의 계정 안내 파일이다. 다음 명령으로 바로 열 수 있다.

```powershell
$info = python -m ap_eye.tests.run_memos_target status | ConvertFrom-Json
notepad $info.login_guide
```

파일은 `src/.runtime/memos-target/<실행ID>/login-accounts.txt`에 있다. 서버 주소별로 ID·비밀번호가 적혀 있다.

1. **AP-EYE 테스트 운영 화면** 항목의 `admin`과 그 아래 비밀번호로 대시보드에 로그인한다. 조회·분석 역할 확인이 필요하면 같은 항목의 `analyst` 또는 `viewer`를 사용한다.
2. **Memos 앱** 항목의 `alice` 또는 `bobby`와 각 비밀번호로 Memos에 로그인한다. 설정에서 쓰는 `bob` 별칭의 실제 로그인 ID는 `bobby`다.
3. 비밀번호는 따옴표 없이 복사한다. DB 접속 비밀번호나 다른 실행·폴더의 계정 파일을 사용하지 않는다.

비밀번호는 실행마다 생성된다. 원본 `accounts.json`도 같은 폴더에 있지만 로그인할 때는 읽기 쉬운 `login-accounts.txt`를 사용한다. 계정 파일에는 실제 인증정보가 있으므로 Git·PR에 첨부하지 않는다.

## 4. 기존 환경 다시 켜기

대시보드만 종료했고 앱·게이트웨이가 실행 중이면, 준비된 `src/` 터미널에서 다음 명령만 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target ops
```

Docker Desktop 재시작 등으로 컨테이너도 꺼졌다면 먼저 같은 폴더에서 상태를 확인한다.

```powershell
$state = Get-Content .runtime/memos-target/current.json -Raw | ConvertFrom-Json
$state | Select-Object run_id, status, app_port, gateway_port, ops_port
docker ps -a --filter "name=apeye-memos99-$($state.run_id)" --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
```

`status`가 `ready`이고 해당 실행의 앱·게이트웨이 컨테이너가 남아 있을 때만 다음으로 재개한다. 기존 계정 파일을 계속 사용한다.

```powershell
docker compose -p src up -d --wait postgres
docker start "apeye-memos99-$($state.run_id)-app"
docker start "apeye-memos99-$($state.run_id)-gateway"
python -m ap_eye.tests.run_memos_target ops
```

정상적으로 `stop`한 환경은 `start`로 새로 만든다. 상태는 `ready`인데 자원이 사라졌다면 `stop`으로 해당 실행을 정리한 뒤 `start`한다. 새 실행은 계정·DB가 달라지므로 3.에서 계정 파일을 다시 확인한다. `current.json`을 직접 수정하지 않는다.

## 5. 종료와 오류 해결

대시보드만 끄려면 `ops` 터미널에서 `Ctrl+C`를 누른다. Memos 앱·게이트웨이까지 정리하려면 대시보드를 끈 뒤 같은 `src/`에서 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target stop
```

해당 실행의 컨테이너·네트워크를 정리하고 테스트 DB·로컬 증거는 남긴다. 다음 `start`는 새 환경을 만든다. PostgreSQL도 더 이상 쓰지 않을 때만 `docker compose -p src stop postgres`로 중지한다.

| 증상 | 확인·조치 |
|---|---|
| DB 연결 시간 초과 | Docker Desktop을 켜고 `docker compose -p src up -d --wait postgres` 실행. `docker compose -p src ps`에서 healthy와 `55432` 포트 확인 |
| `No module named ap_eye` 또는 실행기 없음 | 최신 코드가 있는 레포의 `src/`인지, 가상환경을 PATH에 넣었는지 확인 |
| 비밀번호가 맞지 않음 | 현재 실행의 `login_guide`에서 해당 서버 주소 아래 ID·비밀번호 확인. AP-EYE와 Memos 계정을 구분 |
| `A fixture already exists` | `start`를 반복하지 말고 4.의 기존 환경 재개 방법 사용 |
| `Fixture is stopped` | 현재 상태·컨테이너를 확인하고 4.에 따라 재개하거나 새 환경 생성 |
| 포트가 이미 사용 중 | 기존 서버 터미널에서 종료하거나 최초 시작 포트를 변경. 다른 프로세스를 임의로 종료하지 않음 |
| 차트에 요청이 안 보임 | Memos를 `58091` 게이트웨이 주소로 이용했는지 확인. 원래 앱 포트에 직접 보낸 요청은 기록되지 않음 |

이 환경의 요청은 테스트 계정·메모로 만든 시험 요청이다. 차트 갱신이 자동 분석·능동 검사 실행을 뜻하지 않는다.

근거: [Memos 실행기](../src/ap_eye/tests/run_memos_target.py), [상세 안내](../src/memos-test-target.md), [Python 의존성](../src/platform_demo/requirements.txt), [PostgreSQL 설정](../src/docker-compose.yml).
