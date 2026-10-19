# Memos 36건 Akto 실행 (2026-10-15)

공식 Memos 36건([cases.jsonl](../../../../dataset/validation-2026-10-06/cases.jsonl))을 로컬 Akto 두 버전에 같은 방식으로 넣고 돌린 결과다. 대조표 반영과 96건 집계는 [../../summary.md](../../summary.md)에 있다.

## 결과 한눈에

| 1.78.5 = 1.85.6 (36/36 동일) | 건수 | 판정 |
|---|---:|---|
| 상세, 다른 사용자/비로그인, PRIVATE·PROTECTED 차단(403) | 6 | 정상 (TN) |
| 상세, 자기 조회 PROTECTED·PRIVATE (같은 사용자 대조군) | 4 | BOLA (FP, 대조군) |
| 상세, 다른 회원의 PROTECTED 조회(허용) | 2 | BOLA (FP) |
| 상세, PUBLIC (인증 없이도 200) | 6 | 미검사 (해당없음) |
| 목록, 기본 조회 | 6 | 미검사 (해당없음) |
| 목록, `visibility` 조건 변경, 정답 BOLA | 8 | 미검사 (FN) |
| 목록, `visibility` 조건 변경, 자기 조회 | 4 | 미검사 (해당없음) |

## 파일

| 파일 | 내용 |
|---|---|
| [memos36-results.csv](memos36-results.csv) | 사례별 정답, 두 버전의 판정·결과·템플릿별 단계 |
| [summary.json](summary.json) | 버전·판정 기준(strict/loose)별 집계 |
| `evidence/v1785/*.json`, `evidence/v1856/*.json` | 사례별 run ID, 템플릿별 단계, 생략 사유 원문, 실제 전송 요청 대조 결과 |
| `provenance/` | 실행 코드(`prepare.py`, `run.py`, `publish.py`), 사전 재현 결과, 버전별 동결 manifest(템플릿 해시) |

인증 쿠키와 Mongo 원본 문서는 로컬 비공개 폴더에만 두고 커밋하지 않았다. 공개 근거의 `raw_private_sha256`으로 원본과 연결된다.

## 실행 방법

1. **대상 앱**: `neosmemo/memos:0.9.0`을 새 컨테이너로 띄웠다(image ID `sha256:e6037339…`, 데이터셋 기록과 같음). 데이터셋 검증 스크립트와 같은 순서로 alice/bobby와 메모 6개를 만들었다. 36건 모두 공식 상태 코드·JSON 본문(시간 필드 제외)과 일치함을 확인한 뒤 진행했다(`provenance/preflight.json`).
2. **Akto**: `1.78.5_local`(팀 기준, digest가 PR #25와 같음)과 `1.85.6_local`(차단 화면 없는 마지막 태그)을 동시에 띄웠다. 두 버전 모두 BOLA 템플릿 3종의 YAML 해시가 같다.
3. **사례 연결** (PR #25 wger 방식과 같음): 사례마다 컬렉션 1개를 만들고, 주인이 같은 요청을 보낸 성공 응답을 HAR로 넣었다. `ATTACKER_TOKEN_ALL` 역할의 Cookie는 공식 요청자 세션으로 바꿨다.
   - 자기 조회: Akto가 같은 인증 문자열이면 헤더를 지우므로, 같은 세션 앞에 무해한 쿠키를 붙인 값을 썼다.
   - 비로그인: 원본과 같은 값을 넣어 Akto가 헤더를 지우게 했다.
4. **검증**: Akto가 실제로 보낸 요청의 경로·쿼리·Cookie·상태·본문을 공식 재현값과 대조했다.
   - `strict`(기본): 정확히 같은 요청을 보낸 실행만 센다.
   - `loose`: 요청을 바꾼 실행(`ADD_USER_ID`가 쿼리를 덧붙인 경우 등)도 센다.
   - 이번에는 두 기준의 집계가 같았다.

## 실행 중 고친 것

- Akto는 컬렉션 ID를 생성 시각(초)으로 정해서, 같은 초에 컬렉션을 두 개 만들면 500 오류가 났다. 1.2초 간격을 두고 재시도하게 바꿨다.
- 결과 요약이 `COMPLETED`이고 템플릿 결과 3개가 다 저장됐는데도 상위 run이 `RUNNING`으로 남는 경우가 있었다. 결과 요약 기준으로 완료를 판단하고, 상위 상태는 `completed.json`에 기록했다.
- 위 두 수정은 판정 로직을 건드리지 않는다. `run-manifest`의 `runner_sha256`은 수정 전 첫 버전 기준이고, 최종 코드는 `provenance/run.py`다. 템플릿·사전 재현 해시는 실행 내내 같았다.

## provenance 코드에 대해

`provenance/`의 스크립트는 실제로 실행한 그대로 보존한 사본이라 고치지 않았다(경로도 실행한 WSL 기준 절대 경로다). 다시 돌릴 때 주의할 점:

- `publish.py`는 비고 칸에 run_id·stages를 덧붙이기만 해서, 같은 대조표에 다시 돌리면 문구가 중복된다. 다시 돌리려면 Memos 행 비고 칸의 `run_id=...` 이후 부분을 먼저 지운다.
- `publish.py`는 결과 칸을 빈칸으로 둔다. 실행 뒤에 상위 폴더에서 `python3 add_reasons.py`(판정 이유·결과)를 돌리고 `python3 compute_results.py answer-key.csv --check`로 확인한다.
- 판정은 템플릿 단위로, 그 템플릿이 보낸 요청이 모두 공식 사례와 같을 때만 센다(`all_emitted_exact`). 이번에는 템플릿마다 보낸 요청이 1건이라 "모두"와 "하나라도"의 차이가 없다.
