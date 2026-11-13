# #117 동일 시험 경로 E2E 검증 (2026-11-06)

**격리된 로컬 Memos 0.9.0 fixture + `_test` DB 검증. 운영 출처/`ap_eye` DB 검증 아님. BOLA 취약점 확정 아님.**

`python -m ap_eye.tests.run_memos_target start --app-port 18092 --gateway-port 58093 --ops-port 52182`로 별도 fixture를 생성했다. 다른 기존 gateway·DB·개발 대시보드는 건드리지 않았다. `python -m ap_eye.tests.run_auto_ingest_e2e --run-id 9d793c53e248` 실행 결과:

1. 동일한 fixture 계정의 실제 HTTP `GET /api/memo/1` 21건을 로컬 nginx gateway로 보냈다. 이 요청들이 생성한 **동일한 gateway access.log**를 별도 worker가 자동 수집했다(`origin=auto_window`). 수동 업로드나 합성 로그를 평가 입력으로 바꿔치기하지 않았다.
2. 동일 출처·동일 API·동일 가명 actor의 과거 구간 8개를 fixture에서 확인하고 시험 환경에서 정상 기준으로 선택했다. 각 구간의 게이트웨이 로그가 완전하다는 확인은 **통제된 로컬 fixture에 한정**되며 운영 완전성의 증명이 아니다.
3. 다음 시험 구간에서 12건을 같은 gateway에 보내 fixture 규칙(`requests`의 정상 p95 초과)에 대해 `status=ok`, `alert=true`인 분석 1건을 확인했다. 이 규칙은 HTTP 요청 폭증을 표현할 뿐 객체 접근 권한이나 BOLA를 확증하지 않는다.
4. 시험 DB의 `analysis.batch_id`와 인증된 `/api/operations` 응답의 `input.traffic.id`가 일치했고, 해당 분석 ID가 인증된 응답에 존재했다. 인증된 `/traffic` HTML 요청은 200을 반환했다. **실제 브라우저 렌더링/운영 화면 검증은 하지 않았다.**
5. worker를 정지한 뒤 시험 DB가 사라졌음을 다시 조회했다. fixture 컨테이너·네트워크도 `stop`으로 정리했다. 별도 `_test` DB·합성 입력의 `run_ops_browser` 회귀 검사도 통과했지만, 그 브라우저 검사는 위 동일 요청 경로의 분석 레코드를 렌더링한 증거는 아니다.

샘플 출력: `environment=test`, `gateway_http_gets=21`, `baseline_windows=8`, `analysis_origin=auto_window`, `result_status=ok`, `alert=true`, `batch_matches_ui=true`, `authenticated_ui_http=200`, `isolated_database_removed=true`. ID·인증값·쿠키·접속 문자열은 보고서에 넣지 않았다.

남은 일: 운영/개발용 `ap_eye` DB를 연결한 지속 worker 설정·재시작·로그 회전의 실제 관측, 운영 출처와 사용자의 기존 `/traffic` 화면 확인, 타 계정/객체의 권한 기대와 차이를 검증한 실제 취약점 평가. 2026-11-06 14:12 KST에 **읽기 전용**으로 확인했을 때 기존 개발 서버 포트 52180은 열려 있지 않았고 `ap_eye`의 관측 cursor `checked_at`은 2026-11-05 05:29 UTC였다. 따라서 지속 worker 또는 운영 화면 연결 완료로 표시하지 않는다. 이 시험의 규칙 경보를 운영 탐지 실적과 합산하지 않는다.
