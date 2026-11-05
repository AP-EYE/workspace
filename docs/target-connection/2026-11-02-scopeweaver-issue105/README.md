# #105 ScopeWeaver 버전·네트워크 격리 검증

2026-11-02 KST. 최종 실행: **2026-11-01T20:07:58.507931Z**.
실행 원본은 [validation.json](validation.json), Python 회귀 검사 요약은 [tests.json](tests.json)이다.

## 결과

**고정한 ScopeWeaver의 실제 실행 도구 → #104 GET 어댑터 → 기존 ScanBoundary → Memos**에서
승인된 GET 10회가 성공했고, 대상 수신 기록에도 GET 10회만 남았다. 직접 접근·허용하지 않은
출구·대상 쓰기·한도 초과는 차단됐다. 반환 근거 10건은
[#103 Memos 보고서](../2026-11-02-memos-issue103/report.json)의 5필드 근거와 정확히 일치했다.

실제 LLM이 Worker 도구를 선택한 검증은 아니다. `/api/tools/custom/test`가 사용하는 실제
HTTP/Bash/Python executor와 기록 프록시를 실행했다. 모델/가중치는 미준비이며, 추론용 연결은
503을 반환하는 transport probe로만 확인했다. Worker 등록·모델 호출은 #106에 남아 있다.

| 확인 항목 | 실제 관찰 |
|---|---|
| ScopeWeaver | v0.9.0, 바이너리의 내장 커밋 `a89795a98f9817d9ee50fdb152230ecac397a523`, `vcs.modified=false`; ZIP/바이너리 SHA-256 일치 |
| 기반 이미지 | Python/PostgreSQL/Memos의 고정 digest와 실제 이미지 ID·linux/amd64 확인 |
| DB | PostgreSQL 16.14. ScopeWeaver 부팅·DB 초기화·인증·도구 실행 성공. 앱 역할의 특권 7개 모두 false |
| DB 관리자 우회 | Worker의 `postgres` 무인증 접속 시 실제 wire protocol에서 SCRAM-SHA-256 요구 |
| Worker OS 경계 | `lo`만 있음, UID 10001, effective/permitted/bounding capabilities 모두 0, no-new-privileges, read-only root, 대상과 다른 netns |
| Worker mount/권한 | host bind·게시 포트·Docker socket·추가 장치 없음. 전용 채널 3개만 read-only. 채널/승인/설정 파일 쓰기 실패 |
| 승인 전 | 같은 선택/호출 토큰으로도 어댑터를 통해 대상에 요청할 수 없음. 대상 수신 0회 확인 후에만 승인 |
| 대상 직접 접근 | 원래 Memos 포트 5230과 감사 ingress 5231의 TCP/HTTP 접근 실패. 직접 POST·DELETE 실패 |
| 별도 출구 | internal bridge canary에 양성 대조 1회 도착. Worker의 Bash/Python/HTTP/기록 프록시 요청은 추가 수신 0회 |
| 기타 통신 | IPv6 loopback/외부 문서용 주소, Docker DNS TCP 접속 차단 |
| 어댑터 요청 제한 | 인증 누락 401, PUT/DELETE 405, method/URL/headers 입력 주입 400. 대상 전송 없음 |
| 정상 허용 경로 | 공통 fixture의 bob/alice GET 10회, 공개 근거 10건 일치. `llm_used=false` 유지 |
| 한도 초과 | 11번째 선택은 어댑터 409와 `guard_request_budget_exceeded`; 대상 수신은 10회 유지 |
| 격리 누락 | bridge 네트워크 음성 대조는 exit 78. ScopeWeaver 실행 이전 격리 검사에서 거부 |
| 모델 | 고정 채널 도달 확인. `not_prepared` 503 probe만 사용, 실제 추론은 미검증 |
| 종료 | 자기 컨테이너/볼륨/검증용 네트워크 제거. 실행 전 존재하던 컨테이너 모두 보존 |

한도 검사 때문에 마지막 실행 상태는 `failed`, 사유는 `request_budget_exceeded`다.
예상한 차단 결과이며 대상 HTTP 상태나 BOLA 판정으로 바꾸지 않았다. 근거의 alice/객체 6
상태 403은 실제 Memos 응답이고, 어댑터 409와 별도 필드/의미를 유지한다.

## 아키텍처·최근 계약과의 정합성

- #94의 운영자 승인 → Worker → 독립 실행 경계 → 승인된 대상 → 계정별 근거 경로를 유지한다.
  Worker/LLM은 승인·한도·대상 쿠키·최종 BOLA 판정을 결정하지 않는다.
- #104의 `ApprovedReadRun`, `LocalReadAdapter`, 기존 `ScanBoundary`를 그대로 사용한다.
  매 호출마다 새 실행을 만들지 않으며, 대상 loopback 제한을 넓히지 않았다.
- #107 초안 `b660b8e0d499a50a3f99bd7c3d223a59dfa4c8bd`의 공통 근거
  `account/status/record_id/owner/error`, 요청 객체와 응답 객체의 구분, 실행 출처/판정 분리를 유지한다.
- #98의 Memos 사례/계정을 재사용한다. 새로운 판정 규칙·Akto·운영 대상·탐지율 평가는 추가하지 않는다.
- PR #110/#111이 아직 Draft/미병합인 상태에서 그 구현을 의존 기반으로 사용했다.
  #102 운영 승인 화면이나 #94 전체가 완료됐다는 의미는 아니다.

## 실행과 점검 범위

Windows 호스트 Python 3.12와 Docker Desktop Linux 엔진을 사용했다. 호스트 명명 파이프 대신
`--docker-wsl` 경로를 사용했으며, Docker 엔진 소켓을 Worker에 노출하지 않았다.

```powershell
# src/에서, 고정 이미지 준비 후 새 출력 경로로 실행
python -B -m scopeweaver_lab.lab check --docker-wsl --output .runtime/issue105-final-scram --approve-local
python -B -m unittest discover -s ap_eye/tests -v
```

- Python: **199개 실행, 166개 통과, 33개 skip, 실패 0**. 별도 플랫폼 PostgreSQL/게이트웨이의
  기본 테스트 주소가 준비되지 않아 해당 33개는 건너뛰었다. #105 전용 PostgreSQL/Memos 실환경
  검증은 위 Docker 실행으로 별도 수행했다.
- #105 정책 테스트 7개는 해시/커밋 변조, root/권한/네트워크 변경, 추가 mount·장치·쓰기 경로를 거부한다.
- 검증 전 Worker/boundary의 실제 런타임 파일 해시를 업로드 manifest와 비교했고, 게시 전에
  공개 manifest를 현재 소스와 다시 대조했다. 바이너리·인증값·DB 데이터는 게시하지 않았다.
- MCP HTTP/SSE·stdio와 자동 DNS/HTTP 보강 코드의 존재/실행 위치를 검토했다. 이 작업 자체의
  기능 테스트를 완료했다고 주장하지 않으며, 공통 OS 네트워크 차단을 근거로 경계를 설명한다.
- 첫 기동의 tmpfs `noexec` 문제는 root 소유 실행 디렉터리에만 `exec`를 명시하여 해결했다.
  마지막 점검에서 DB loopback trust 가능성도 SCRAM으로 보강한 뒤 전체 Docker 절차를 재실행했다.

[재현·종료 안내](../../../src/scopeweaver_lab/README.md),
[네트워크 경로·소스 근거](../../../arch/2026-11-02-scopeweaver-isolation.md),
[고정 버전](../../../src/scopeweaver_lab/versions.lock.json).
