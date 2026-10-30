# 구성 A(Akto만) Memos 36건 재실행 (2026-10-24)

[세 구성 비교 실험 계획](../../2026-10-24-akto-artex-three-way-evaluation-plan.md)의 구성 A를 이 PC에서 다시 실행한 기록이다. 목적은 10/15 기준선([runs/20261015-memos36](https://github.com/AP-EYE/workspace/tree/6ab1c78/docs/akto/baseline/runs/20261015-memos36))을 같은 조건으로 재현해 B·C와 같은 실행 환경을 확보하는 것이다.

**36건 모두 10/15 기준선과 판정(strict·loose)과 템플릿별 단계(ALERT/NO_ALERT/NOT_SELECTED)가 같다.**

## 결과

| 결과 | 건수 | 내용 |
|---|---:|---|
| TP | 0 | |
| FN | 8 | 목록 `visibility` 조건 변경 BOLA. 템플릿 3종이 모두 실행 전 제외(미검사) |
| FP | 6 | 같은 사용자 대조군 4, 다른 회원의 PROTECTED 상세 조회 2 |
| TN | 6 | 다른 사용자·비로그인의 PRIVATE·PROTECTED 상세 차단(403) |
| 해당없음 | 16 | 정답 정상인데 미검사 |

사례별 값은 [results.csv](results.csv)에 있다. 판정 기준은 기준선과 같다. Akto가 공식 사례와 정확히 같은 요청을 보낸 템플릿만 센다(strict). 이번에도 strict와 loose 집계가 같다.

## 실행 조건

| 항목 | 값 |
|---|---|
| Akto | `aktosecurity/akto-api-security-dashboard@sha256:9d29015de04c11ad715e75fd23fb82cd35db1452f92ab43ae7a3b3fef09c6f64`, `aktosecurity/akto-api-testing@sha256:a53205e44f55feb3f7e00d963cb591c66f34c32d9ec3c3d10a4bfa4b2e7157e3` (`1.78.5_local`, 기준선 기록과 같은 digest) |
| 템플릿 | 수정하지 않은 `ADD_USER_ID`, `FUZZ_USER_ID`, `REPLACE_AUTH_TOKEN`. YAML SHA-256이 기준선 manifest와 같다([run-manifest.json](provenance/run-manifest.json)) |
| 대상 앱 | `neosmemo/memos:0.9.0` (image ID `sha256:e603733905dc…`), 새 컨테이너 |
| 데이터 | `docs/dataset/validation-2026-10-06/cases.jsonl`의 Memos 36건(PR #22 머지 커밋 `6ab1c78` 기준). preflight에서 36건 모두 공식 상태 코드·본문(시간 필드 제외)과 일치 |
| 실행 | 사례당 1회, 사례마다 컬렉션 1개. 2026-10-24 14:35~14:45 UTC, 약 9분 |
| 환경 | Windows 11, Docker Desktop 28.1.1. 포트는 127.0.0.1에만 열었다(Akto 9090, Memos 5230) |

## 기준선과 달라진 점

- 실행 코드는 기준선 `provenance/prepare.py`, `run.py`에서 저장 경로 줄만 바꿨다([prepare.py.diff](provenance/prepare.py.diff), [run.py.diff](provenance/run.py.diff)). 판정 로직은 같다.
- Akto는 Akto 소스(`v2.36.9`)의 `docker-compose.yml`을 바탕으로 이미지 태그를 `1.78.5_local`로 고정해 띄웠다([docker-compose.yml](provenance/docker-compose.yml)). Memos를 같은 네트워크에 `memos-090` 별칭으로 붙였고, puppeteer-replay 서비스는 쓰지 않았다.
- 메모리 제한이 없으면 Akto JVM이 힙 크기를 잘못 계산해 시작하지 못했다. dashboard와 testing에 `mem_limit: 3g`를 줬다.
- Akto 계정과 API 키는 로컬 인스턴스에서 새로 만들었다.

## 파일

| 파일 | 내용 |
|---|---|
| [results.csv](results.csv) | 사례별 정답, 10/15·10/24 판정, 결과, 템플릿별 단계, run ID |
| `evidence/Memos-NNN.json` | 사례별 run ID, 템플릿별 단계, 실행 전 제외 사유 원문, 실제 전송 요청 대조 결과 |
| `provenance/preflight.json` | 36건 사전 재현 결과와 HAR·역할 값의 해시 |
| `provenance/run-manifest.json` | 실행 전 동결한 템플릿·preflight 해시 |
| `provenance/run-output.txt` | 실행 화면 출력(사례 ID와 단계만) |
| `provenance/compare.py` | 기준선 evidence와 사례별로 대조한 스크립트. 경로는 실행한 임시 폴더 기준이다 |

세션 쿠키, Akto 계정 비밀번호, API 키, Mongo 원본 문서는 커밋하지 않았다. 커밋 전에 이 값들이 공개 파일에 들어 있지 않은지 문자열로 검사했다. 원본과는 `evidence`의 `raw_sha256`, preflight의 해시로 연결된다.
