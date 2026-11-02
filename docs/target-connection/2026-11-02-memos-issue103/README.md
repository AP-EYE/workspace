# #103 공통 근거 형식의 Memos 재검증

PR #110의 최종 수정 커밋 [`fe4e404e897f0ad78ead88ed733db766187957cd`](https://github.com/AP-EYE/workspace/commit/fe4e404e897f0ad78ead88ed733db766187957cd)을
2026-11-02 03:31:35 KST에 다시 검증했다. 수정하지 않은 Memos 0.9.0의 일회용 컨테이너에서
**정답 4/4 일치, 정책 미확인 대조군 보류, 스캐너 GET 10회**를 확인했다.

[아키텍처·요구사항 최종 점검](final-review.md)에서 확인한 마스킹 계약 문제를 수정한 뒤의 결과다.
수정 전 03:07:44 실행 기록은 [이전 커밋](https://github.com/AP-EYE/workspace/tree/e5e4e8cf5bee26a0c940a9d919a87a8365874155/docs/target-connection/2026-11-02-memos-issue103)에 보존돼 있다.

## 실제 결과

| 사례 | 요청 | bob / alice HTTP | 기대 / 실제 판정 |
|---|---|---|---|
| Memos-011 | `/api/memo?creatorId=2&visibility=PRIVATE` | 200 / 200 | BOLA / BOLA |
| Memos-009 | `/api/memo/6` | 200 / 403 | 정상 / 정상 |
| Memos-007 | `/api/memo/4` | 200 / 200 | 정상 / 정상 |
| Memos-008 | `/api/memo/5` | 200 / 200 | 정상 / 정상 |
| 정책 미확인 대조군 | `/api/memo/6`, 정책 생략 | 200 / 403 | 보류 / 보류 |

두 계정은 기존 설정의 alice=1, bob=2이며, bob의 공개·공유·비공개 메모는 각각 4·5·6이다.
보고서의 근거 10행은 모두 기존 5개 필드를 유지한다. 200 응답에서 확인한 객체 ID는 정수,
소유자는 문자열 `"2"`이며, 403 근거의 객체 ID·소유자는 `null`이다. 요청 객체를 실패 근거에 복사하지 않았다.
정답 파일은 스캐너 종료 후 검증 스크립트만 읽었다. 생성한 비밀번호와 두 세션 쿠키가
JSON/Markdown 보고서에 포함되지 않은 것도 기존 검증 스크립트로 확인했다.

## 기존 출력과의 호환성

[`2026-10-30-memos`](../2026-10-30-memos/README.md)의 저장 결과와 대조했다.

- `findings` 전체(정책·판정·사유·계정별 근거)는 정확히 일치한다.
- Markdown은 실행 시각과 일회용 loopback 포트를 제외하면 일치한다.
- 파싱한 JSON 값은 위 두 값과 이번에 추가한 `active_scan.execution`을 제외하면 일치한다(키 순서 제외).
- 실행 출처는 `evidence_version=1`, `scanner=configured`, `adapter_version=null`, `llm_used=false`다.

대조 결과는 [compatibility.json](compatibility.json)에 남겼다. 새 판정 규칙을 추가하거나
ARTEX가 실행된 것으로 표시하지 않았다.

## 실행 환경과 Docker 상태

Docker Desktop 프로세스는 실행 중이었으나 Windows named pipe를 통한 `docker info`가 시간 초과했고,
Windows에 공개된 Memos 포트도 응답하지 않았다. WSL 안의 Docker 엔진 29.6.2와
Memos 응답은 정상이었다. 당시 C: 여유 공간은 약 200~456MiB였지만 이것을 장애 원인으로 확정하지 않았다.

기존 프로젝트 컨테이너를 중단하지 않기 위해 [실행한 임시 연결 도우미](run_wsl_loopback.py)를 사용했다.
이 파일은 검증 당시의 환경 우회 기록이며 제품 스캐너 기능이 아니다.

1. 테스트 준비용 Docker CLI만 WSL의 해당 엔진 Unix socket에 연결했다. 기존
   `neosmemo/memos:0.9.0` 이미지에 `--pull=never`를 적용해 다운로드 없이 실행했다.
2. 이 실행이 만든 Memos 포트만 Windows의 임의 `127.0.0.1` 포트에서 중계했다.
   대상은 같은 로컬 컨테이너로 고정되며 원본 요청·응답·인증값을 파일에 기록하지 않는다.
3. 기존 `run_memos_integration.py`의 Docker 준비 함수만 교체했다. fixture 준비,
   별도 CLI의 명시적 `--approve`, `ScanBoundary`, `scan_target`, 판정·보고서 생성 코드는 그대로 실행했다.
4. 검증 후 중계를 닫고 이 테스트 컨테이너를 제거했다. 기존 실행 중인 컨테이너 3개의 ID 집합은 전후 동일했다.

Windows 공개 포트를 사용한 첫 시도는 Memos 준비 단계 전에 연결 대기에서 중단했고, 해당 일회용 컨테이너를 제거했다.
위 성공 결과는 새 컨테이너와 새 계정으로 다시 실행한 결과다. **Docker Desktop의 Windows 프록시 문제는 복구하지 않았다.**
테스트 포트는 종료 후 사용할 수 없다. 이미지 ID/digest와 실행 코드 SHA-256, 정리 결과는 아래 파일에 기록했다.

- [report.md](report.md): 사람이 읽는 검사 보고서
- [report.json](report.json): 공개 근거와 실행 출처
- [validation.json](validation.json): 시각, 이미지, 정답 대조, 요청 횟수
- [environment.json](environment.json): 실행 커밋, 파일 해시, 연결 우회와 정리 결과

## 재현과 범위

Docker의 일반 연결이 정상인 환경에서는 기존 명령을 사용한다.

```powershell
cd src
python -m ap_eye.tests.run_memos_integration --output .runtime/issue103-memos-new
```

이번 Windows/WSL 우회를 재현하려면 레포 루트에서 실행한다. 이 도우미는 이번에 확인한 Docker Desktop 내부
CLI/socket 경로와 `docker-desktop` 배포판에 의존하며 일반적인 Docker 설정 변경을 대신하지 않는다.
이미 검증 파일이 있는 출력 폴더는 덮어쓰지 않는다.

```powershell
python docs/target-connection/2026-11-02-memos-issue103/run_wsl_loopback.py --repo-root . --output src/.runtime/issue103-memos-new
```

준비 단계의 POST는 새 컨테이너의 합성 계정·메모 생성에만 사용했다. 제품 스캐너는 승인된 GET 10회만 실행했다.
이번 확인은 4개 정답 사례와 대조군의 연결·근거·판정 호환성이다. 전체 36/96건 탐지 성능, 운영 환경,
ARTEX·LLM 연결, 게이트웨이/DB 회귀 테스트의 이전 건너뜀 33건을 검증한 것으로 확대하지 않는다.
#98/#107 담당자와 형식 합의 및 PR 승인은 별도로 남아 있다.
