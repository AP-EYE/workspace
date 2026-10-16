# Akto BOLA 탐지 결과 리포트 — memos 0.9.0

> **한 줄 결론:** 범용 스캐너(Akto)는 memos 0.9.0에서 **아무것도 노출되지 않은 생성 엔드포인트(`POST /api/memo`)에 High 오탐 1건**을 냈고, 정작 **실제 BOLA(목록-읽기, `GET /api/memo?creatorId=&visibility=`)는 검사조차 하지 않고 Skip**했다.

모든 수치·인용은 `logs\`, `screenshots\`의 실물 증거 파일에 각주로 매핑됨. (쿠키/세션 값은 전부 마스킹)

---

## 0. 환경

| 항목 | 값 | 근거 |
|---|---|---|
| 대상 | memos `neosmemo/memos:0.9.0`, self-hosted, `host.docker.internal:18753` | `11_memos-akto.json`, `10_run_output.txt` |
| Akto | 1.78.5_local (유료 게이트 없는 무료 계열) | `01_config_5templates.png` |
| 계정 | alice(HOST, id=1), bob(USER, id=2) — 테스트용 합성 | `11_memos-akto.json` |
| 돌린 룰 | BOLA 5종 (기본 3 + 활성화한 커스텀 2) | `01_config_5templates.png` |

돌린 5종: ① IDOR by adding user id in query params ② BOLA by Accessing Existing User Data Through User ID Fuzzing ③ BOLA in old api versions (Custom) ④ BOLA by HTTP Parameter Pollution (Custom) ⑤ BOLA by changing auth token

---

## 1. Ground Truth — 실제로 재현된 BOLA 8건  (근거: `13_run_memos_for_akto.py`, `11_memos-akto.json`)

> **출처:** `13_run_memos_for_akto.py`는 팀 검증 스크립트 `docs/dataset/validation-2026-10-06/scripts/validate_memos_http.py`를 기반으로 만든 것이다. 계정 구성(alice/bob/anon)·메모 픽스처(PUBLIC/PROTECTED/PRIVATE)·`forbidden = returned − allowed` → `gold_bola` 정답 라벨 로직은 원본과 동일하며, Akto 수집을 위해 **모든 요청을 Burp 프록시 경유로 전송**하고 **컨테이너를 유지**(원본은 종료)하도록 수정했다.

`13_run_memos_for_akto.py`로 트래픽을 생성하며 `forbidden = 반환된ID − 허용된ID`, `gold_bola = bool(forbidden)` 로 정답 라벨을 계산. 총 36 케이스 중 **8건이 실제 위반(gold_bola=True)**, 전부 목록 변조 패턴:

| 요청자 | 피해자 | 요청 | 유형 |
|---|---|---|---|
| alice | bob | `GET /api/memo?creatorId=2&visibility=PRIVATE` | 교차 사용자 |
| alice | bob | `?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | 교차 사용자 |
| bob | alice | `?creatorId=1&visibility=PRIVATE` | 교차 사용자 |
| bob | alice | `?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | 교차 사용자 |
| **anonymous** | alice | `?creatorId=1&visibility=PRIVATE` | **비로그인 유출** |
| **anonymous** | alice | `?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | **비로그인 유출** |
| **anonymous** | bob | `?creatorId=2&visibility=PRIVATE` | **비로그인 유출** |
| **anonymous** | bob | `?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | **비로그인 유출** |

→ **인증 없이도 남의 PRIVATE 메모가 읽힌다.** 이게 Akto가 잡아야 했던 진짜 취약점이다.

관련 공식 취약점: **CVE-2022-4804** (Improper Authorization, CWE-285, 영향 ≤0.9.0, 수정 0.9.1). *advisory가 엔드포인트를 명시하지 않아 "이 CVE = 정확히 이 목록변조"라는 1:1 단정은 보류.*

---

## 2. 왜 취약한가 — 소스 근거  (근거: `12_memo_handler.go`, memos v0.9.0 `server/memo.go`)

`GET /memo` 핸들러에서 공개범위 제한을 건 **뒤에**, `visibility` 쿼리값이 오면 그 제한을 통째로 덮어쓴다:

```go
// 미인증 + creatorId → Public 만 허용 (95행)
// 인증 + 남의 creatorId → Public, Protected 허용 (소유자 일치 검사 없음, 100행)
visibilityListStr := c.QueryParam("visibility")
if visibilityListStr != "" {
    ...
    memoFind.VisibilityList = visibilityList   // ← 앞 제한을 덮어씀. 인가 재검증 없음 (124행)
}
```

→ `?visibility=PRIVATE`를 붙이면 Public/Protected 제한이 무력화됨. **이 한 줄(124행)이 취약점의 전부**이고, 앱 소스에 특화된 로직이라 범용 룰로는 인지 불가.

(반면 `POST /memo`는 세션 userID를 `CreatorID`로 박고 본문을 디코드하는 **생성** 핸들러 — 20행. "POST=생성"의 근거.)

---

## 3. Akto 결과 요약  (근거: `02_summary.png`)

Results 30 / Total APIs 6 · **Vulnerable 1 · No vulnerability found 6 · Skipped 23**

---

## 4. 탐지된 1건 분석 — 오탐(False Positive)  (근거: `03_vuln_overview.png`, `04_vuln_evidence_ATTACK.txt`, `05_vuln_evidence_ORIGINAL.txt`, `08_export.csv`)

| 항목 | 값 |
|---|---|
| 테스트 | BOLA by HTTP Parameter Pollution Custom 1792059232 |
| 엔드포인트 | **`POST /api/memo`** (생성) |
| Severity / Access type | High / **No access type** (교차접근 증거 없음) |
| Sensitive Data | USERNAME (응답의 `"username":"bobby"` = 요청자 자기 이름) |

**변조 내용** (`04_vuln_evidence_ATTACK.txt` vs `05_vuln_evidence_ORIGINAL.txt`):
- 원본: `POST /api/memo` + body `visibility:PROTECTED` → 200 (`05_vuln_evidence_ORIGINAL.txt`)
- 공격: `POST /api/memo?visibility=PUBLIC` → 200, 메모 id:12, creatorId:2(bobby) (`04_vuln_evidence_ATTACK.txt`)
- **유일한 차이 = 쿼리스트링 `?visibility=PUBLIC` 하나.**

**오탐인 이유:**
1. 생성(쓰기) 요청 — 노출이 쟁점이 아님.
2. 생성 핸들러는 visibility를 **본문**에서 읽음 → 쿼리의 `?visibility=PUBLIC`은 무시됨.
3. 요청자(bob)와 응답 주인(bobby, creatorId 2)이 동일인 → 권한 경계 안 넘음.
4. 룰은 "파라미터 오염에도 200 성공" 만 보고 BOLA로 판정 → **아무 노출 없이 오탐.**
5. 사람이 보면 바로 오탐 → 실제로 분석자가 `Triage → False positive`로 수동 분류 가능.

**CVE 태그 주의** (`08_export.csv`): 결과에 붙은 `CVE-2019-13143`은 **Shenzhen Dragon Brothers FB50 스마트 자물쇠**의 파라미터 오염 CVE로 memos와 무관. ParameterPollution 템플릿에 하드코딩된 참조 라벨일 뿐 — "Akto가 memos에서 CVE를 확정"한 게 아님.

---

## 5. 실제 취약점 미탐 분석 — Skip  (근거: `06_skipped_23-1.png`, `06_skipped_23-2.png`, `06b_skipped_reason-1.png`, `06b_skipped_reason-2.png`, `06b_skipped_reason-3.png`, `06b_skipped_reason-4.png`, `06b_skipped_reason-5.png`, `07_novuln_6.png`)

Skipped 23건을 보면 **실제 취약 엔드포인트 `GET /api/memo`가 거의 모든 BOLA 템플릿에서 Skip** 처리됨:

| 템플릿 | `GET /api/memo` | 사유(화면 문구) |
|---|---|---|
| BOLA in old api versions | Skipped | `failed to satisfy api_selection_filters block, skipping execution` |
| BOLA by changing auth token | Skipped | `failed to satisfy api_selection_filters` / `failed authentication check` |
| BOLA by Accessing Existing User Data (fuzzing) | Skipped | `failed to satisfy api_selection_filters` |
| BOLA by HTTP Parameter Pollution | Skipped | `failed to satisfy api_selection_filters` |
| IDOR by adding user id in query params | Skipped | `failed authentication check` / `failed to satisfy api_selection_filters` |

- `06b_skipped_reason-1.png`~`06b_skipped_reason-5.png`는 그 Skip 사유를 Akto Evidence 창에서 직접 연 것(`Request API failed to satisfy api_selection_filters block, skipping execution, detailed reason...`).
- `07_novuln_6.png`의 "검사했지만 취약 아님" 목록엔 `POST /api/user`, `POST /api/memo`만 있고 **`GET /api/memo`는 없음** → 즉 진짜 취약점은 "검사 후 통과"가 아니라 **아예 검사 대상에서 제외(Skip)**.

→ **핵심:** Akto는 `GET /api/memo`를 "못 잡은" 게 아니라 **api_selection_filters 단계에서 걸러내 실행조차 안 했다.** 트래픽은 수집됐으나(목록 변조 샘플 존재), 룰의 선정 필터가 이 패턴을 대상으로 보지 않음.

*추정(미확정): BOLA 템플릿 대다수가 "URL 경로에 객체 ID"가 있는 형태를 전제 → 쿼리파라미터 기반 목록 엔드포인트는 필터에서 탈락. 정확한 필터 조건은 각 템플릿 YAML의 `api_selection_filters` 블록 확인 필요.*

---

## 6. 결론 (발표 논리)

1. **범용 스캐너는 앱 특유의 가시성 파라미터 기반 리스트형 BOLA를 검사조차 못 한다.** 실제 노출이 일어나는 `GET /api/memo?creatorId=&visibility=`가 전 템플릿에서 Skip (§5).
2. **대신 아무것도 노출 안 된 생성 엔드포인트에 High 오탐을 낸다.** `POST /api/memo` (§4). 걸러내려면 분석자의 수동 판단 필요.
3. **결과의 CVE 태그조차 제품과 무관하다** (스마트 자물쇠 CVE). (§4)
4. 근본 원인은 소스 한 줄(124행, §2) — 범용 룰이 인지할 수 없는 앱 특화 로직.

→ **범용 룰 기반 탐지의 구조적 한계 = 앱 특화 인가 진단(우리 도구)의 필요성.**

---

### 증거 파일 색인
`screenshots\`: 01_config_5templates.png · 02_summary.png · 03_vuln_overview.png · 06_skipped_23-1.png · 06_skipped_23-2.png · 06b_skipped_reason-1.png · 06b_skipped_reason-2.png · 06b_skipped_reason-3.png · 06b_skipped_reason-4.png · 06b_skipped_reason-5.png · 07_novuln_6.png
`logs\`: 04_vuln_evidence_ATTACK.txt · 05_vuln_evidence_ORIGINAL.txt · 08_export.csv · 10_run_output.txt · 11_memos-akto.json · 12_memo_handler.go · 13_run_memos_for_akto.py
