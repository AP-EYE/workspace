# 증거 파일 색인 (Akto BOLA 리포트) — 수집 완료

리포트(`akto-bola-memos-0.9.0-report.md`)의 각 주장을 실물 파일에 1:1 매핑.
위치: 캡처 → `screenshots\`, 텍스트/로그 → `logs\`, 리포트 → 루트.
쿠키/세션 값은 전부 마스킹(`memos_session=<REDACTED>`) 완료 — logs 폴더 토큰 0건.

---

## A. Akto 실행/결과

| 파일 | 담은 내용 | 뒷받침 주장 | 상태 |
|---|---|---|---|
| `screenshots\01_config_5templates.png` | Configure test (BOLA 5/5 + target) | 5종 돌림 | ✅ |
| `screenshots\02_summary.png` | 집계 (Vuln 1 / Skip 23 / NoVuln 6) | 전체 결과 | ✅ |
| `screenshots\03_vuln_overview.png` | 오탐 Overview (POST /api/memo, No access type) | 오탐 메타 | ✅ |
| `logs\04_vuln_evidence_ATTACK.txt` | 공격 요청+응답 (`POST /api/memo?visibility=PUBLIC` → 200) | 오탐 변조 내용 | ✅ 마스킹 |
| `logs\05_vuln_evidence_ORIGINAL.txt` | 원본 요청+응답 (`POST /api/memo` → 200) | 오탐: 생성·자기소유 | ✅ 마스킹 |
| `screenshots\06_skipped_23-1.png` / `-2.png` | Skipped 23 전체 — `GET /api/memo` 전 템플릿 Skip | 미탐 증거(핵심) | ✅ |
| `screenshots\06b_skipped_reason-1~5.png` | Skip 사유 원문 (api_selection_filters / auth check) | 미탐 사유 확정 | ✅ |
| `screenshots\07_novuln_6.png` | No vuln found 6 (GET /api/memo 없음) | 미탐 보강 | ✅ |
| `logs\08_export.csv` | Export CSV (오탐 1건, CVE-2019-13143 태그) | 오탐 요약 | ✅ |

## B. memos 취약점 재현 (파이썬/소스)

| 파일 | 담은 내용 | 뒷받침 주장 | 상태 |
|---|---|---|---|
| `logs\10_run_output.txt` | 스크립트 콘솔 출력 (BOLA 8건) | gold label 재현 | ✅ 마스킹 |
| `logs\11_memos-akto.json` | 36 케이스 / 8 위반 gold label | gold label 원천 | ✅ 마스킹 |
| `logs\12_memo_handler.go` | v0.9.0 `server/memo.go` GET·POST 핸들러 발췌 | 취약 원리 + POST=생성 근거 | ✅ |
| `logs\13_run_memos_for_akto.py` | 트래픽 생성 스크립트 (팀 `validate_memos_http.py` 기반) | gold label 생성 도구 출처 | ✅ |

## C. 리포트

| 파일 | 내용 | 상태 |
|---|---|---|
| `akto-bola-memos-0.9.0-report.md` | 최종 리포트 (문장별 각주, 오탐·미탐·소스·결론) | ✅ |
| `evidence-checklist.md` | 이 색인 | ✅ |

---

## 참고 (미처리)
- 원본 `evidence\memos-akto.json` (logs 복사본 아닌 원본)에는 아직 bob 쿠키가 남아있음 — 발표 산출물 아님, 로컬 일회용 세션. 필요 시 마스킹.
- 남은 과제: master·pro_bola 외 다른 bola 브랜치가 이 취약점을 탐지할 수 있는지 조사 (미착수).
