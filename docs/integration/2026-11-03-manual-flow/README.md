# 첫 수동 통합 검증: 분석·승인 검사·화면 조회 확인, LLM 설명 성공은 미확인

2026-11-03에 develop `2eb35c49a5d803a28ddb1da28f0dae502e71207a`를 검증했다. #97의 자동 구간 분석·알림 저장은 제외했다. 제품 코드는 수정하지 않았고, 별도 검증 스크립트와 실행 결과만 이 폴더에 추가했다.

현재 연결된 것은 **Memos 시험 요청 → 실제 게이트웨이 로그 → 수동 반영·재생 API → 분석 결과 DB 저장·화면 조회**, 그리고 별도 **범위 미리보기 → 관리자 승인 → 읽기 검사 → 결과 DB 저장·화면 조회**다. LLM은 동일한 분석 결과로 별도 호출했으며, 완성된 설명을 받는 데에는 실패했다. 전체 자동 흐름 완료로 표시하지 않는다.

## 확인한 결과

| 확인 항목 | 실행 결과 | 근거 |
|---|---|---|
| 실제 대상·계정 | 변경하지 않은 Memos 0.9.0의 새 컨테이너. alice와 bobby를 만들었고 검사 계정 별칭은 alice/bob이다 | [실행 결과](evidence/validation.json) |
| 명세 반영 | GET/POST 합계 5개 API를 별도 DB에 반영했다 | [인벤토리 화면](evidence/inventory.png) |
| 실제 요청 로그 | alice로 GET 44회 생성. HTTP 200은 41회, 403은 3회. 시작 상태 확인 GET 1회까지 로그 45줄을 해석했고 익명 1건을 제외한 44건을 분석에 사용했다 | [원본 메타데이터 로그](evidence/gateway-metadata.jsonl) |
| 수동 구간 분석 | 정상 기준 3구간은 각각 8요청·1객체, 평가 구간은 20요청·6객체. `status=ok`, `alert=true`를 저장했다 | [API 입력](evidence/replay-input.json), [API 반환](evidence/replay-response.json) |
| 자료 부족 | 요청이 없는 과거 구간을 정상 기준으로 주면 `insufficient_baseline`, `alert=null`. 모델 연결부도 `skipped`를 반환했다 | [실행 결과의 missing_baseline/missing_baseline_model](evidence/validation.json) |
| 로그 없음 | 반영 전 재생 요청은 409로 거부했다. 분석 결과를 만들지 않았다 | [실행 결과의 no_traffic](evidence/validation.json) |
| 기본 모델 | 현재 설정의 `exaone3.5:2.4b`가 이 PC에 없어 `unavailable` 및 설명 없음으로 처리됐다. 연결부 코드를 실제로 호출했다 | [default_model](evidence/validation.json) |
| 설치된 다른 모델 | 이미 설치된 `qwen3.5:4b-q4_K_M`을 출력 한도 1200·시간 한도 90초의 별도 시험 설정으로 호출했다. `done_reason=length`여서 `error`, 설명 없음으로 처리됐다 | [alternate_model_configuration/alternate_model](evidence/validation.json) |
| 모델 서버 연결 실패 | 닫힌 루프백 포트를 지정해 `unavailable`을 확인했다. 이후 읽기 검사와 결과 조회는 정상 진행됐다 | [model_unavailable](evidence/validation.json) |
| 승인한 읽기 검사 | 실제 게이트웨이 수신 기준 GET 10회. 기존 정답 4/4 일치: 비공개 목록 BOLA, 비공개 상세·공개·공유 상세 정상. 정책을 뺀 별도 대조군은 보류 | [gold_comparisons/approved_scan](evidence/validation.json) |
| 승인·권한·중복 실행 | 미승인 400, 조회자의 미리보기 403, 사용한 승인 재요청 409. 이 거부 시험에서 추가 대상 요청은 0회였다 | [boundary_controls](evidence/validation.json) |
| 조치 상태 | 조회자의 상태 변경은 403. 분석가는 검사 결과를 `reviewing`으로 변경했고 다시 조회해 저장을 확인했다 | [boundary_controls](evidence/validation.json) |
| 실제 운영 화면 | 인벤토리·트래픽·능동 검사·규칙 화면을 1920×1080 viewport로 열었다. JS 오류와 추가 대상 요청이 없었다 | [트래픽](evidence/traffic.png), [검사 결과 카드](evidence/scan.png), [규칙](evidence/analyzers.png) |
| 회귀 검사 | 플랫폼 313개 중 302개 통과·11개 건너뜀. 별도 모의 분석기 10개와 화면 스크립트 검사 통과. 건너뛴 것은 기존 게이트웨이 fixture 의존 검사이며 이번 실제 Memos 게이트웨이 시험과 구분한다 | [회귀 로그](evidence/regression.txt) |
| 정리 | 이 실행의 Memos·게이트웨이·네트워크·DB를 제거하고 임시 Ollama 서버를 종료했다. 기존 컨테이너는 보존했다 | [cleanup](evidence/validation.json) |

## 아직 연결되지 않은 부분

1. 수동 재생은 `/api/analyzers/replay`로 호출했다. 운영 화면에는 API·정상 구간·평가 구간을 선택해 재생하는 입력폼이 없다.
2. LLM은 스크립트가 같은 재생 결과를 `analyze_anomaly()`에 직접 전달했다. 운영 화면의 모델 호출 API, 설명 저장, 설명 표시와는 연결되지 않았다. 이번 실행에서는 실제 모델의 완성된 설명 자체도 확보하지 못했다.
3. 분석 결과에서 검사 대상·계정·객체를 자동 선택하지 않았다. 운영자가 별도로 확정한 Memos 설정과 승인 API를 사용했다. 트래픽 요청자의 가명 ID를 검사 계정 신원으로 자동 연결했다고 주장하지 않는다.
4. ScopeWeaver Worker를 운영 화면에서 시작하는 연결은 확인하지 않았다. 이번 승인 검사는 기존 `scan_target()` 경로다. #113의 별도 Worker 검증 기록과 구분한다.
5. #97의 자동 반영·분석·알림 저장 및 재평가 중복 방지는 이번 범위 밖이다. 입력 배치는 스캔 전 45줄이고, 스캔 후 파일을 직접 읽은 트래픽 그래프는 55줄이다. 같은 출처라도 반영 시점이 다르며, 검사 요청이 인벤토리·분석 입력에 자동 반영된 것으로 보지 않는다.

## 시험 데이터와 판정 범위

- 운영 트래픽이 아닌, 로컬 Memos에서 새로 만든 계정·메모와 시험 요청이다. HTTP 응답과 게이트웨이 기록은 실제 실행 결과다.
- 2초 구간·정상 기준 3개는 짧은 연결 검증을 위한 시험 설정이다. 저장소 기본 규칙의 300초·8개를 수정하거나 실제 정상 트래픽으로 간주하지 않았다.
- 원본 로그를 복제하거나 시각을 바꾸지 않았다. 실제 게이트웨이에 기록된 시각에서 서로 겹치지 않는 구간을 선택했다.
- 처음 세 시도는 검증 스크립트의 구간 선택 때문에 중단됐다. 특히 Windows 시각으로 고른 구간과 게이트웨이 기록이 어긋난 시도에서는 `insufficient_baseline`이 반환됐다. [두 번째 시도](evidence/attempt-2/replay-response.json)에 실패 기록을 보존했고, 이후 게이트웨이 기록 시각 기준으로 구간을 선택하도록 검증 스크립트만 수정했다. 이 실패를 제품 결함이나 모델 성공으로 기록하지 않는다.
- 모델은 정답표나 BOLA 판정을 받지 않았다. 정답 비교는 읽기 검사가 끝난 뒤 기존 정답 파일과 수행했다.
- 검증 결과와 게이트웨이 메타데이터에 시험 비밀번호·원본 쿠키가 없는지 검사했다. 인증값은 Git 제외 경로인 `src/.runtime/memos-target/`에만 생성했다.
- 탐지율·오경보율, 모델 설명 품질, 전체 자동 통합 완료를 주장하지 않는다.

## 재현 방법

Docker Desktop, 이미 준비된 Memos·nginx·PostgreSQL 이미지, Python 의존성, Chrome·Playwright가 필요하다. 스크립트는 이미지나 모델을 다운로드하지 않는다. 설치된 Ollama가 있으면 별도 포트로 시작하고 종료한다.

레포 루트에서 다음을 실행한다.

```powershell
python -B docs/integration/2026-11-03-manual-flow/run_check.py
```

같은 소스 커밋의 회귀 검사를 이미 완료한 뒤 검증 스크립트만 다시 실행할 때는 `--reuse-regression`을 사용할 수 있다. 최종 실행은 같은 커밋에서 완료한 회귀 결과를 재사용했다. 출력은 `evidence/`에 저장되며, 매 실행마다 새로운 대상·DB·인증값을 쓴다.

원본 실행 스크립트: [run_check.py](run_check.py). 검사 결과 카드 스크린샷은 근거를 접은 기본 상태이며 상세 판정·근거는 `validation.json`의 `approved_scan`에 보존했다.

다음 작업은 시연에 쓸 로컬 모델과 출력 예산을 정해 완성된 설명 반환을 확인하고, 수동 재생·설명·승인 검사의 화면 연결 범위를 확정하는 것이다. #97 완료와 전체 시연 확인은 별도로 남아 있다.
