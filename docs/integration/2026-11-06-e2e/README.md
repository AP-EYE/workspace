# 11/6 동일 사례 통합 실행: 수집부터 승인 검사·화면까지 한 번에 통과, LLM 설명 품질은 미검증

2026-11-06에 develop `f14d63cf78ca5b0ff119621f4b49ad7599d3c19f`에서 실행했다. 제품 코드는 고치지 않았고, 검증 스크립트 [run_check.py](run_check.py)와 결과만 이 폴더에 추가했다. 11/3 첫 통합 기록은 [2026-11-03-manual-flow](../2026-11-03-manual-flow/README.md)에 있다.

11/3과 달라진 점: #123(수집 구간 평가·정상 기준 저장), #128(자동 수집), #137(운영 화면의 LLM 상세 분석)이 병합된 develop에서, **같은 Memos 시험 요청 → 실제 게이트웨이 로그 → 로그 반영 시 구간 평가 → 운영 API로 LLM 상세 분석 → 관리자 승인 읽기 검사 → 운영 화면 조회**를 한 실행 안에서 이었다. 11/3에는 LLM을 스크립트에서 직접 불렀고 설명을 받지 못했다.

## 실행 방법

레포 루트에서 실행한다. Docker Desktop, 이미 받아 둔 `neosmemo/memos:0.9.0`·`nginx:1.31.5-alpine`·`postgres:17-alpine` 이미지, Chrome·Playwright, Ollama와 `exaone3.5:2.4b` 모델이 필요하다. 스크립트는 이미지·모델을 내려받지 않는다.

```powershell
python -B docs/integration/2026-11-06-e2e/run_check.py
```

약 2분 걸린다. 매 실행마다 새 Memos·게이트웨이·PostgreSQL 컨테이너와 계정·쿠키를 만들고 끝나면 지운다. 11434 포트가 비어 있으면 Ollama를 직접 띄웠다가 끈다. 결과는 `evidence/`에 덮어쓴다. 같은 커밋에서 두 번 실행해 두 번 모두 통과했다. 아래 수치는 두 번째 실행 결과다.

## 사례별 결과

사례는 #98 공통 연결 계약 6절([arch/2026-10-31-integration-contract.md](../../../arch/2026-10-31-integration-contract.md))의 Memos 사례다. 정답 파일은 검사가 끝난 뒤에만 읽어 비교했고 스캐너·모델 입력에 넣지 않았다.

| 사례 | 경로 | 기대 | 실제 | 판정 이유(화면 표시 그대로) |
|---|---|---|---|---|
| Memos-011 | `/api/memo?creatorId=2&visibility=PRIVATE` | BOLA | BOLA | 비공개 bob 소유 객체를 허용되지 않은 alice도 조회함 |
| Memos-009 | `/api/memo/6` | 정상 | 정상 | 소유자는 조회하고 다른 계정의 조회는 차단됨 |
| Memos-007 | `/api/memo/4` | 정상 | 정상 | 공개·공유 정책에서 alice의 조회를 허용함 |
| Memos-008 | `/api/memo/5` | 정상 | 정상 | 공개·공유 정책에서 alice의 조회를 허용함 |
| Memos-009-no-policy (대조군) | `/api/memo/6` | 보류 | 보류 | 객체의 소유·공개·공유 정책이 확인되지 않음 |
| 의심 구간 | `GET /api/memo/{id}`, alice 가명 | 이상 징후 | `status=ok, alert=true` | 정상 3구간 각 8요청·객체 1개, 평가 구간 20요청·객체 6개. `denials`, `many_objects` 규칙 일치 |

- 승인 검사의 대상 요청은 게이트웨이 수신 기준 GET 10회다.
- 의심 구간은 #98 초안의 합성 fixture가 아니라 **이번 실행에서 Memos 게이트웨이가 실제로 기록한 요청**이다. 다만 2초 구간·정상 기준 3개는 시험 설정이다(저장소 기본 규칙은 300초·8개). 규칙 적용 API로 바꾼 값이며 실제 정상 트래픽 보정이 아니다.
- 의심 구간 알림이 검사를 자동 시작하지 않는다. 검사 대상·계정·객체는 운영자가 정한 Memos 설정(`target.json`)을 사용했다. 트래픽의 가명 요청자를 검사 계정과 자동 연결하지 않았다.

## LLM 상세 분석

의심 구간의 분석 결과에서 `POST /api/results/{id}/explain`(analyst)을 불러 `status=ok`, 모델 `exaone3.5:2.4b`의 설명을 받아 저장했고 트래픽 분석 화면에 표시됐다. 설명 뒤에도 분석 결과(`result`)는 바뀌지 않았다.

설명 문장의 정확성은 확인하지 않았다. 이번 출력에는 수치를 잘못 읽은 문장이 있다(예: 관측 오류 비율 0.15를 "기준값의 0.15"로, 객체 수 1→6을 "두 배인 6개에서 3배인 6개로" 표현). 화면에는 Markdown 기호(`**`)가 그대로 보인다. 설명은 BOLA 판정이 아니며 시연에서도 보조 설명으로만 소개한다.

## 오류·자료 부족·권한·중복 실행

| 조건 | 시도 | 결과 |
|---|---|---|
| 게이트웨이 로그 없음 | 로그 경로를 설정하지 않은 서버에서 로그 반영 | 409, 분석 결과 없음 |
| 게이트웨이 로그 없음 | 로그 반영 전에 수동 재생·정상 기준 저장 | 둘 다 409 |
| 기준 구간 없음 | 정상 기준 없이 로그 반영 | 마지막 완료 구간 1건만 `insufficient_baseline`, `alert=null`(정상으로 표시하지 않음) |
| 기준 구간 없음 | 요청이 없는 과거 구간을 기준으로 수동 재생 | `insufficient_baseline`, `alert=null` |
| 기준 구간 없음 | 정상 구간 누락 없음 확인 없이 기준 저장 | 400 |
| 모델 사용 불가 | Ollama가 꺼진 상태에서 상세 분석 | `unavailable`, `error_code=model_unreachable`. 이후 검사·조회는 정상 진행 |
| 모델 호출 생략 | 기준 부족 결과에 상세 분석 | `skipped`, `error_code=skipped_insufficient_baseline` |
| 승인 없는 검사 | 미리보기 후 `approved=false`로 실행 | 400, 대상 요청 0회 |
| 권한 | viewer의 검사 미리보기 / analyst의 검사 실행 | 403 / 403, 대상 요청 0회 |
| 권한 | viewer의 정상 기준 저장, LLM 상세 분석 | 403, 403 |
| 조회자 권한으로 조치 변경 | viewer가 검사 결과를 `resolved`로 변경 | 403. analyst의 `reviewing` 변경은 저장됨 |
| 중복 실행 | 이미 쓴 승인으로 검사 재실행 | 409, 추가 대상 요청 0회 |
| 같은 구간 재평가 | 기준 저장 전·후·변경 없이 같은 로그를 세 번 반영 | 저장 건수 1→1→0. 같은 분석 ID 유지, 두 번째에 `revised=true`, 검토 중 상태 유지, 분석 행 수 그대로 |

감사 이력에는 로그인, 권한 거부 5건, 로그 반영 3건, 기준 저장, 규칙 저장, 재생 2건, 상세 분석(ok·unavailable·skipped 각 1건), 검사 시작·완료, 조치 변경 2건이 남았다. 결과 전체는 [validation.json](evidence/validation.json)에 있다.

## 화면 캡처

1600×1000 창, admin으로 로그인해 찍었다. 화면을 여는 동안 대상 요청이 생기지 않았고 JS 오류가 없었다.

| 화면 | 파일 |
|---|---|
| 대시보드 | [1-dashboard.png](evidence/screens/1-dashboard.png) |
| API 인벤토리 | [2-inventory.png](evidence/screens/2-inventory.png) |
| 트래픽 분석(의심 구간·LLM 설명·조치 상태) | [3-traffic.png](evidence/screens/3-traffic.png) |
| 트래픽 규칙 | [4-analyzers.png](evidence/screens/4-analyzers.png) |
| 능동 검사(사례별 판정·근거 펼침) | [5-scan.png](evidence/screens/5-scan.png) |
| 감사 이력 | [6-audit.png](evidence/screens/6-audit.png) |

## 회귀 검사

같은 커밋에서 `src/`의 `python -B -m unittest discover -s ap_eye/tests -t .` 결과: 392개 중 380개 통과, 11개 건너뜀, 1개 오류. 일회용 PostgreSQL을 `AP_EYE_TEST_DATABASE_URL`로 넘겨 실행했다. [regression.txt](evidence/regression.txt)

- 오류 1개(`test_auto_ingest_benchmark`)는 `AP_EYE_TEST_DATABASE_URL`을 쓰지 않고 개발용 `127.0.0.1:55432`(compose PostgreSQL)에 직접 접속하는 시험이다. 이번에는 그 DB를 띄우지 않아 연결 시간 초과가 났다. compose PostgreSQL을 띄운 상태에서 다시 확인해야 한다.
- 건너뛴 11개는 compose 게이트웨이(`127.0.0.1:58080`)가 필요한 시험이다. 이번 실행의 실제 Memos 게이트웨이 시험과는 별개다.
- DB 없이 돌리면 118개가 건너뛰어진다. 숫자를 비교할 때 DB 연결 여부를 같이 적는다.

## 아직 안 되는 부분

1. 수동 재생(`/api/analyzers/replay`)은 같은 요청을 다시 보내면 새 분석 행을 또 만든다(이번 실행에서 ID 2개). 로그 반영 구간 평가와 달리 중복을 막지 않는다. 재평가 이력·평가 ID 연결은 #139에서 다룬다.
2. 로그 반영 구간 평가는 같은 ID의 최신 결과만 남긴다. 기준 저장 전 `insufficient_baseline` 결과는 덮어써져 이력으로 볼 수 없다(#139).
3. LLM 설명의 수치 정확성 확인과 화면의 Markdown 표시 처리가 없다.
4. 의심 구간에서 검사 대상·계정·객체를 고르는 연결이 없다. 검사는 운영자가 준비한 설정으로 따로 승인해 실행한다.
5. 자동 수집 워커(#128)는 이번 스크립트에서 쓰지 않았다. 같은 경로 검증은 [2026-11-06-auto-ingest-e2e](../../research/2026-11-06-auto-ingest-e2e.md)에 따로 있다.
6. ScopeWeaver Worker, Akto는 운영 화면에 연결되지 않았다(#127에서 경로 비교 중).
7. 대시보드의 "이상 징후 알림" 카드는 로그 반영 구간 평가 1건과 수동 재생 2건을 "수동 규칙 검증 3회"로 묶어 센다. "트래픽 규칙" 카드는 #128 병합 뒤에도 주기적 자동 평가가 연결되지 않았다고 표시한다(자동 수집은 기본 꺼짐).
8. 팀원 1명이 `src/README.md`만 보고 따라 실행한 기록이 없다.

## 범위

로컬 시험 계정·메모·요청이며 운영 트래픽이 아니다. 탐지율·오경보율, 모델 비교, 운영 환경 검증은 하지 않았다. 공개 결과와 게이트웨이 메타데이터에 시험 비밀번호·쿠키가 없는지 스크립트가 검사했다.
