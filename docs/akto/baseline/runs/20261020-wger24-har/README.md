# wger 2.4 케이스별 HAR 재현 (2026-10-20)

팀의 공식 wger 60건 중 **2.4 버전 30건**을, 사례마다 요청 1건짜리 **HAR을 Akto에 직접 업로드**하는 방식으로 Akto `1.85.6_local`에서 재현했다. (Burp 프록시 캡처 대신 HAR 업로드 → 사례별 컬렉션 분리가 깔끔함.) 템플릿은 팀 기본 3종 + 커스텀 2종, 총 **5종**으로 돌렸다.

## 결과

| wger 2.4 (30건) | 값 |
|---|---:|
| TP / TN | 8 / 12 |
| 오탐(FP) / 놓침(FN) | 4 / 6 |
| 해당없음(NA) | 0 |
| 정밀도 / 재현율 | **66.7% / 57.1%** |

- **단건조회 BOLA 8건 = 탐지(TP)** — `GET /api/v2/{nutritionplan\|meal}/{id}/nutritional_values/`, `REPLACE_AUTH_TOKEN`이 잡음.
- **자기조회 4건 = 오탐(FP)** — 본인이 본인 것 조회(gold=정상)인데 엔드포인트가 취약해 플래그.
- **목록조회 BOLA 6건 = 놓침(FN)** — `GET /api/v2/{repetitions-config\|max-repetitions-config}/`, 요청에 식별자가 없어 선정필터에서 Skip.
- 정밀도·재현율은 팀 2.4 기준값과 일치. (혼동행렬의 TN/NA 분할만 집계 규칙 차이로 TN12/NA0 — 목록 정상케이스를 '정상'으로 집계. 정밀도·재현율엔 영향 없음.)

## 파일

| 파일 | 내용 |
|---|---|
| `results-json/wger-NNN.json` | 사례별 Akto 판정(= per-case `completed.json`): countIssues, 템플릿별 VULNERABLE/SECURED/SKIPPED, run ID. 인증값 없음 |
| `results.csv` | 사례별 정답·Akto 판정·TP/FP/FN/TN·템플릿별 결과 (엑셀용) |
| `results.md` | 혼동행렬 + 사례별 결과표 |
| [`../../../issue-38/skip.md`](../../../issue-38/skip.md) | **(이슈 #38 산출물)** memos·wger의 Skip/오탐 원인분석 |
| [`../../../issue-38/template.md`](../../../issue-38/template.md) | **(이슈 #38 산출물)** 템플릿으로 잡히는 것 vs 코드로 고칠 것 구분 |
| [`../../../issue-38/improvement.md`](../../../issue-38/improvement.md) | **(이슈 #38 산출물)** 선정·판정 개선안 (Akto 소스 근거) |
| `provenance/` | 결과를 만든 실행 코드 — `prepare.py`·`run.py`·`score.py`, fixture 빌더, `cases.jsonl`, 토큰 비운 `akto-config.json`, 실행법 `README.md` |

## 실행 방법

- **대상 앱**: wger 2.4 공식 이미지(`sha256:fd230252…`, 데이터셋 기록과 같음)로 새 컨테이너. 팀 fixture 스크립트(`wger_bootstrap.py` 등)로 데이터를 넣고, 30건 모두 공식 상태 코드·JSON 본문과 일치함을 먼저 확인했다.
- **연결 방식**: 사례마다 컬렉션 1개. 성공 seed는 소유자의 `token`, 공격자 역할은 공식 요청자의 `Token`, 비로그인은 seed와 같은 값(Akto가 헤더 제거). 사례별 HAR을 `/api/uploadHar`로 올리고 결과도 Akto API로 수집(= 팀 원본의 Mongo 직접조회와 다른 점, 판정 규칙은 동일).
- **Akto**: `1.85.6_local`. 템플릿 5종 — `ADD_USER_ID`, `FUZZ_USER_ID`, `REPLACE_AUTH_TOKEN`(기본 3) + `PARAMETER_POLLUTION_CUSTOM_*`, `REPLACE_AUTH_TOKEN_OLD_VERSION_CUSTOM_*`(커스텀 2).
- **비공개**: 인증 토큰, HAR(요청 헤더에 토큰 포함), role/fixture 값은 **로컬 비공개 폴더에만** 두고 이 폴더(repo)에는 넣지 않는다. 공개 근거로는 `results-json/` 판정 결과, `provenance/` 실행 코드를 올린다. 분석·개선안 문서는 [`../../../issue-38/`](../../../issue-38/)에 있다.
