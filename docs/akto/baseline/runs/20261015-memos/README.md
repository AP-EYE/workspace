# Memos 0.9.0 Akto BOLA 실행 결과 (2026-10-15)

**요약: 팀이 정한 Memos 트래픽을 로컬 Akto에 넣고 BOLA 템플릿 5종을 돌렸다. Akto는 아무것도 노출되지 않은 생성 엔드포인트(`POST /api/memo`)에 High 오탐 1건을 냈고, 정작 다른 사람의 비공개 메모가 실제로 새는 목록-읽기 BOLA(`GET /api/memo?creatorId=&visibility=`)는 검사 대상 선택 단계에서 제외(Skip)해 한 번도 검사하지 않았다.**

이 자료에서 BOLA는 **다른 사람의 비공개 정보를 읽을 수 있는 권한 문제**를 뜻한다. 정답(gold_bola)은 팀 데이터셋에 고정된 값이고, Akto 판정은 이번에 실제로 관측한 결과다. 두 값을 비교했다. 자세한 분석과 문장별 각주는 [report.md](report.md)에 있다.

## 무엇부터 보면 되나요?

| 궁금한 것 | 열어 볼 자료 | 확인할 내용 |
|---|---|---|
| 전체 결과를 빨리 이해하고 싶다 | 이 페이지의 결과표 | 오탐·미탐·무경고가 각각 몇 건인지 |
| **오탐이 왜 오탐인지** 보고 싶다 | [report.md §4](report.md), [overview 화면](screenshots/03_vuln_overview.png), [공격](logs/04_vuln_evidence_ATTACK.txt)·[원본](logs/05_vuln_evidence_ORIGINAL.txt) 요청 | `POST /api/memo`가 자기 메모 생성인데 경고됨 |
| 실제 취약점이 왜 검사조차 안 됐는지 | [Skip 23건 화면](screenshots/06_skipped_23-1.png), [Skip 사유 원문](screenshots/06b_skipped_reason-1.png), [report.md §5](report.md) | `GET /api/memo`가 전 템플릿에서 선정 필터 탈락 |
| 왜 취약한가(소스 근거) | [report.md §2](report.md), [memo_handler.go](logs/12_memo_handler.go) | `visibility` 쿼리가 공개범위 제한을 덮어쓰는 124행 |
| 정답(실제 BOLA 8건)을 어떻게 재현했나 | [정답 JSON](logs/11_memos-akto.json), [생성 스크립트](run_memos_for_akto.py) | 36 케이스 중 8건이 목록 변조로 남의 메모 노출 |
| 어떤 템플릿을 돌렸나 | [templates/](templates/) | 기본 3종 + 커스텀 2종의 선정 조건 YAML |

## Akto 결과 (화면 집계, [02_summary](screenshots/02_summary.png))

Results 30 / Total APIs 6 · **Vulnerable 1 · No vulnerability found 6 · Skipped 23**

## 정답 대비 판정

| 정답·요청 유형 | Akto에서 실제로 일어난 일 | 비교 결과 |
|---|---|---|
| **노출 없는 생성 `POST /api/memo`** | HTTP Parameter Pollution 템플릿이 쿼리 오염에도 200이라고 High 경고 | **오탐(FP) 1건** |
| **실제 BOLA `GET /api/memo?creatorId=&visibility=`** (정답 BOLA 8건의 경로) | 모든 BOLA 템플릿이 선정 필터/인증 검사에서 제외해 검사 요청을 만들지 않음 | **놓침(FN), 선택 단계 누락** |
| 그 외 검사된 엔드포인트 (`POST /api/user` 등) | 실제 검사 후 무경고 | 맞힘(TN) 6건 |

정답 8건의 BOLA는 전부 `GET /api/memo` 목록 변조 패턴이고, 이 경로가 통째로 Skip됐으므로 Akto는 실제 취약점을 **하나도 탐지하지 못했다.** 반대로 유일하게 낸 경고는 노출이 없는 생성 요청에 대한 오탐이다.

## 사례 두 개로 이해하기

**오탐 — `POST /api/memo`에 경고했지만 아무 노출도 없다.** bob이 자기 메모를 만드는 요청에 `?visibility=PUBLIC`을 붙였다. 생성 핸들러는 visibility를 **본문**에서 읽으므로 쿼리는 무시됐고, 응답 메모의 주인(`creatorId:2`, bobby)은 요청자 자신이다. 권한 경계를 넘지 않았는데도 템플릿은 "파라미터 오염에도 200 성공"만 보고 BOLA로 판정했다. [공격 요청](logs/04_vuln_evidence_ATTACK.txt) · [원본 요청](logs/05_vuln_evidence_ORIGINAL.txt) · [Export CSV](logs/08_export.csv)

**미탐 — 실제로 남의 비공개 메모가 새는데 Akto는 검사조차 안 했다.** alice가 `GET /api/memo?creatorId=2&visibility=PRIVATE`로 bob의 PRIVATE 메모(id 6)를 받아냈다(정답 BOLA). 그러나 Akto 결과의 Skipped 23건을 보면 이 `GET /api/memo` 경로가 전 템플릿에서 `failed to satisfy api_selection_filters` / `failed authentication check`로 제외됐다. "응답을 검사했지만 못 알아봄"이 아니라 **검사 대상에서 빠진 것.** [Skip 전체](screenshots/06_skipped_23-1.png) · [Skip 사유 원문](screenshots/06b_skipped_reason-1.png) · [No-vuln 목록에 GET /api/memo 없음](screenshots/07_novuln_6.png)

## 발표와 집계에 함께 적어야 할 조건

- **범위:** 이 실행은 이슈 #15가 채택한 Memos 공식 사례 기준이며, 정답 36건 중 BOLA 8건은 모두 목록 변조 한 가지 원인의 변형이다. 서로 다른 취약점 8개를 뜻하지 않는다.
- **환경:** Akto `1.78.5_local`, memos `neosmemo/memos:0.9.0`, 계정 alice(HOST)·bob(USER)·익명, BOLA 템플릿 5종(기본 3 + 커스텀 2). 상세는 [report.md §0](report.md).
- **근거 등급:** 오탐·Skip은 Akto 실행 화면·Export로 **실측**했다. 다만 "왜 그 선정 필터에 안 맞는가(쿼리파라미터 기반 목록이라)"의 일부는 템플릿 YAML을 읽은 **추정**이며 [report.md §5](report.md)에 그대로 표시했다.
- **CVE 주의:** 오탐 결과에 붙은 `CVE-2019-13143`은 스마트 자물쇠(FB50) CVE로 memos와 무관한 템플릿 하드코딩 라벨이다. "Akto가 memos CVE를 확정"한 게 아니다.

## 파일

| 파일 | 내용 |
|---|---|
| [report.md](report.md) | 문장별 각주가 달린 상세 리포트(환경·정답·소스·오탐·미탐·결론) |
| [evidence-checklist.md](evidence-checklist.md) | 리포트 주장 ↔ 실물 파일 1:1 색인 |
| [templates/](templates/) | 돌린 BOLA 템플릿 5종 YAML(기본 3 + 커스텀 2) |
| [screenshots/](screenshots/) | Akto UI 실화면 11장(config·summary·오탐 overview·Skip 사유·no-vuln) |
| [logs/](logs/) | 오탐 공격·원본 요청, Export CSV, 실행 출력, 정답 JSON, 소스 발췌, 생성 스크립트 |
| [evidence/memos-akto.json](evidence/memos-akto.json) | 정답 36 케이스 원본(쿠키 마스킹) |
| [run_memos_for_akto.py](run_memos_for_akto.py) | Burp 경유 트래픽 생성 스크립트(팀 `validate_memos_http.py` 기반) |

> 쿠키·세션 값은 전부 마스킹(`memos_session=<REDACTED>`)했다. 평문 비밀값은 커밋하지 않았다.
