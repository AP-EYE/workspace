# Memos 지속 테스트 환경 (#99)

팀원이 같은 대상·계정·사례를 실행하기 위한 로컬 환경이다. 변경하지 않은 Memos 0.9.0과 메타데이터 게이트웨이를 별도 컨테이너로 띄우고, AP-EYE는 실행별로 새 `*_test` DB를 사용한다. **실제 HTTP 요청을 발생시키는 시험 환경이며 운영 트래픽이나 탐지 성능 평가가 아니다.**

이 코드는 운영 화면과 함께 [PR #102](https://github.com/AP-EYE/workspace/pull/102)에 포함되어 있다. 아직 병합 전이므로 이 PR 브랜치에서 실행하며, `develop`에 모두 반영된 것으로 안내하지 않는다. 기존 일회용 `run_memos_integration.py`는 그대로이며, 이 환경은 `stop`할 때까지 유지된다.

## 시작

Docker Desktop과 Python 의존성을 준비한다. PowerShell에서 레포의 `src/`로 이동한 뒤 실행한다.

```powershell
python -m pip install -r platform_demo/requirements.txt
docker compose up -d --wait postgres
python -m ap_eye.tests.run_memos_target start
python -m ap_eye.tests.run_memos_target ops
```

`ops`를 실행한 터미널은 열어 둔다. PostgreSQL 접속은 `AP_EYE_DATABASE_URL`을 사용하며, 없으면 기본 로컬 개발 접속을 사용한다. 입력 DSN의 기존 DB 대신 `postgres`에 접속해 `ap_eye_memos_<실행ID>_test` DB 하나를 만들므로 DB 생성 권한이 필요하다. loopback 이외 PostgreSQL 서버는 거부하고, 기존 `ap_eye` DB의 표나 행은 변경하지 않는다.

| 주소·계정 | 사용 방법 |
|---|---|
| `http://127.0.0.1:58091` | **게이트웨이를 통한 Memos 앱**. 앱을 여기로 열고 사용해야 요청이 기록됨 |
| `http://127.0.0.1:52181` | AP-EYE 테스트 운영 화면. `ops` 명령을 실행한 뒤 접속 |
| Memos `alice`, `bobby` | 테스트 대상의 로그인 계정. 설정의 `bob` 별칭은 로그인 이름 `bobby`에 해당 |
| AP-EYE `admin`, `analyst`, `viewer` | 별도 테스트 DB의 운영 화면 계정. 각 이름과 역할이 같음 |

로그인 안내는 시작 명령의 `login_guide` 경로인 `login-accounts.txt`에 있다. 서버별 주소·아이디·비밀번호를 구분했으니 따옴표 없이 복사한다. 원본 `accounts_file`의 JSON에는 `memos`와 `ops`가 나뉘어 있고 비밀번호·쿠키는 모두 실행 시 생성된다. 출력 주소만으로 `ops` 서버까지 자동 시작된 것은 아니다. 원래 앱 포트 `18090`으로 바로 접속한 요청은 게이트웨이에 남지 않는다.

포트가 사용 중이면 기존 서버를 종료하지 않고 시작을 거부한다. 시작 전에 아래처럼 변경할 수 있다.

```powershell
python -m ap_eye.tests.run_memos_target start --app-port 18092 --gateway-port 58093 --ops-port 52183
```

## 화면에서 확인하는 순서

1. Memos에 로그인해 메모를 조회한다. 소유자 `bobby`의 공개·로그인 사용자 공유·비공개 객체는 새 환경에서 각각 4·5·6이다. 준비용 계정·메모 생성은 게이트웨이 시작 전 별도 준비 요청으로 수행한다.
2. AP-EYE에 로그인한다. 처음에는 상단에 **Memos 0.9.0 테스트 환경** 안내가 표시되고 × 버튼으로 닫을 수 있다. 닫으면 같은 탭의 페이지 이동·새로고침에도 다시 뜨지 않는다. 닫아도 차트의 시험 출처와 서버의 데이터 분리는 유지된다. 차트는 메타데이터 로그를 15초마다 다시 읽는다. 수집·분석을 자동 실행하지 않는다.
3. 인벤토리 아래 **명세·로그 반영 및 연결 상태**를 펼쳐 시작 출력의 `openapi` 파일을 반영하고, **현재 로컬 게이트웨이 로그 반영** 버튼을 누른다. 이 명세는 시험 경로 5개 작업만 적은 부분 명세이며 Memos의 공식 전체 명세가 아니다.
4. 능동 검사에서 출력의 `scan_config` 파일을 선택한다. 미리보기의 대상·객체·계정·정책·GET 10회 범위를 확인하고 승인한다. 서버가 준비한 인증 환경변수 참조만 사용하며 입력 JSON에 쿠키를 붙여 넣지 않는다.
5. 결과는 BOLA 1건·정상 3건·보류 1건이다. 같은 객체가 목록에서는 노출되고 단건에서는 차단되는 사례와 공개·공유 정상 사례, 정책 누락 대조군을 확인한다. 실행을 반복하면 화면의 누적 결과도 증가하며 고유 취약점 수로 해석하지 않는다.

시험 출처는 서버가 고정한다. 운영 화면에서 `confirmed_real=true`를 보내 운영 트래픽으로 바꾸려 하면 거부한다. 시험 입력·분석·검사에는 `environment=test`를 저장하며, 운영용 입력 조회는 이 트래픽을 제외한다. 데이터는 기존 DB와 분리하고 로그인 쿠키도 별도로 써 기존 운영 세션을 덮어쓰지 않는다. 빈 시험 출처 이름과 일반 DB를 거부하고, 지속 서버는 공유 단위 테스트 DB인 `ap_eye_test`도 거부한다.

## 명령으로 검사와 브라우저 확인

다른 터미널의 `src/`에서 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target status
python -m ap_eye.tests.run_memos_target scan --approve
```

`scan`은 게이트웨이를 통해 GET 10회만 보내며, 승인 플래그 없이는 실행하지 않는다. 보고서는 실행 폴더의 `scan/report.json`, `scan/report.md`에 저장하고 시험 출처를 표시한다. CLI 보고서는 운영 화면의 실행 이력으로 자동 반영하지 않는다.

선택적 브라우저 검증에는 Playwright와 Chromium이 추가로 필요하다.

```powershell
python -m pip install playwright
python -m playwright install chromium
python -m ap_eye.tests.run_memos_target_browser
```

이 검증은 해당 실행의 테스트 DB에 명세·로그·평가·검사 이력을 추가한다. 임의 DB를 초기화하거나 기존 계정을 지우지 않는다. 앱 계정 로그인·메모 GET, 인벤토리 반영, 승인 전 GET 0회·승인 후 10회·새로고침 추가 0회, 관리자 외 검사 거부, 자료 부족, 390px 화면과 JavaScript 오류를 확인한다. 실패 후 재실행해도 이전 시험 요청·실행 이력은 남는다.

## 종료와 보관

먼저 운영 화면을 켠 터미널에서 `Ctrl+C`를 누른 뒤 실행한다.

```powershell
python -m ap_eye.tests.run_memos_target stop
```

생성한 실행 ID와 Docker 라벨이 일치하는 Memos·게이트웨이·전용 네트워크만 정리한다. 다른 컨테이너나 볼륨은 건드리지 않는다. 테스트 DB와 로컬 증거는 보관하며 자동 삭제하지 않는다. 다음 시작은 새 계정·새 DB를 만든다. 종료된 실행의 쿠키·포트 설정은 재사용하지 않는다. Docker Desktop 자체를 끈 경우 먼저 다시 켠 뒤 정리한다.

`.runtime/memos-target/`의 계정·쿠키·지문 키·상태·로그는 Git 제외 대상이다. 게이트웨이 접근 로그에는 인증 원문·쿼리·요청 및 응답 본문을 남기지 않는다. 인증 지문은 사용자 신원을 보증하지 않으며 로그인·쿠키 교체로 달라질 수 있다.

최근 2분 동안 새 관측이 없으면 차트에 마지막 관측 자료임을 표시한다. 이 표시는 대상 서버 장애를 확정하는 상태 검사가 아니다. 정상 기준 8구간이 없는 상태의 수동 규칙 검증은 `insufficient_baseline, alert=null`이며, 시험 요청의 시간을 복제해 정상 기준을 만들지 않는다. **자동 구간 분석·LLM 설명·ARTEX 도구 연결은 이 작업에 포함하지 않는다.**
