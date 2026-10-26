# 실험 결과 보존 (근거자료 — 재실행해도 안 사라지게)

run.py는 `private/<case>/completed.json`을 덮어쓰므로, 각 실험 결과를 여기 스냅샷해 둔다. (completed.json = 판정만, 비밀값 없음)

| 폴더 | 실험 | 요약 |
|---|---|---|
| `exp1-wger-list-bola-detected/` | 실험 1 — wger 목록, 선정게이트 제거 프로브 | 유출 6 **TP** / 정상 4 **TN** (게이트 제거로 탐지 성공) |
| `exp2-3-memos-all-skipped/` | 실험 2·2b·3 — memos 목록, 프로브 3종 | **전부 SKIPPED** (REPLACE 계열·하드코딩 FUZZ 모두 memos 못 뚫음) |

각 `<case>.json`의 `stages.by_test`에 템플릿별 VULNERABLE/SECURED/SKIPPED_EXEC 기록.
