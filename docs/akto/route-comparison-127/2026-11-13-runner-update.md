# #138 호출 예산·여러 사례 실행 보완

현재 PR의 비교 실행기를 보완했다. 기존 132회 실측 파일은 보존하며, 이 변경으로 전체 사례의 실제 Worker 성능 검증을 완료했다고 주장하지 않는다.

## 전역 LLM 호출 횟수

- 기본값은 **하나의 실행(run_id)당 10,000회**다. `freeze --max-llm-calls N`으로 바꿀 수 있고 1~1,000,000,000의 정수만 허용한다. 각 사례·경로·반복은 별도의 실행이다.
- Worker의 프롬프트나 턴 수로 세지 않는다. 별도 네트워크 공간에 있는 모델 연결부가 실제 추론 HTTP 요청을 전달하기 직전에 계산한다. Worker·planner·goals와 재시도는 같은 실행 예산을 공유한다.
- 동시 요청은 SQLite 트랜잭션으로 계산한다. 상한을 넘은 요청은 모델에 전달하지 않고 429를 반환한다. 컨트롤러는 이를 실행 실패로 기록하고 검사 종료를 요청한다. 실행 중단 후 새 추론은 409로 거부한다.
- 예산 제어는 호스트의 컨테이너 제어 경로로만 가능하다. Worker가 접근하는 HTTP에는 초기화·상한 변경 API가 없다. 같은 실행 ID는 다시 등록하거나 초기화할 수 없다. SQLite가 남아 있는 동일 컨테이너 내 프로세스 재시작에도 카운터를 보존한다. 호스트 재시작 후 운영 실행 복구는 별도 범위다.
- 연결 실패를 포함한 **허용된 모델 전달 시도**가 예산을 소비한다. 이미 시작한 추론의 즉시 취소나 정확한 토큰 사용량을 보장하는 장치는 아니다. 기존 모델 원장과 별도로 `isolation.llm_call_budget`에 상한·전달·차단 수를 남긴다. 상한 차단과 종료 후 차단을 구분한다.
- 실행기(executor) 모드에서는 추론 전달을 허용하지 않는다. 모델 상태 조회는 호출 수에 포함하지 않는다.
- 기존 GET 12회·전체 900초·Worker 5턴/720초·출력 512토큰 제한은 유지한다. 높은 호출 상한이 다른 시간·턴·요청 한도를 해제하지 않는다.

## 여러 사례 실행

`freeze`는 다음 선택을 manifest에 고정한다. `run`은 고정된 값을 사용하고 실행 도중 덮어쓰는 옵션을 거부한다.

| 옵션 | 기본값 | 의미 |
|---|---|---|
| `--executor-cases` | C01~C08 | 모델 없는 실행기 사례. 값 없이 쓰면 이 구간 생략 |
| `--worker-cases` | C01~C08 | 실제 Worker 사례. `C05`만 쓰면 종전 사례 선택 |
| `--executor-routes` | R0 R1 R2 A D | 모델 없는 대조 경로 |
| `--worker-routes` | R0 R1 R2 R2S | 실제 Worker 경로 |
| `--repetitions` | 3 | 사례·경로별 반복 수 |
| `--seed` | 127 | 반복 블록 내 순서를 고정하는 난수 시드 |
| `--max-llm-calls` | 10000 | 각 실행에서 모든 에이전트가 공유하는 추론 호출 상한 |

기본 계획은 실행기 120회 + Worker 96회 = **216회**다. 이것은 생성되는 계획 수이며 완료한 실험 수가 아니다. `--worker-cases C05`를 지정하면 종전과 같은 132회 구성을 만들 수 있지만 새 소스·예산의 실험이므로 과거 실측과 동일한 실행이라고 하지 않는다.

다음은 새 lab 준비·검증 후, `src/`에서 정상·BOLA·보류 사례를 소규모로 묶는 예시다. 기존 데이터 디렉터리 대신 새 경로를 사용한다. 소스는 커밋된 상태여야 한다.

```powershell
python -m scopeweaver_lab.routes_experiment freeze --lab .runtime/routes-new --output .runtime/routes-expanded --executor-cases C01 C05 C07 --executor-routes D --worker-cases C01 C05 C07 --worker-routes R0 R1 R2 R2S --repetitions 3 --max-llm-calls 10000
python -m scopeweaver_lab.routes_experiment run --lab .runtime/routes-new --output .runtime/routes-expanded
python route_comparison.py collect --lab .runtime/routes-new --output .runtime/routes-expanded
python route_comparison.py report --output .runtime/routes-expanded
```

이 예시는 D 9회 + Worker 36회다. C02 공개 범위 대조·C03 비공개 차단·C08 객체 미발견 등도 같은 옵션으로 추가한다. 정답은 호스트 manifest에만 저장하며 모델·Akto에는 제공하지 않는다. 전체 Memos24·다른 앱·자기 조회 입력을 새로 추가한 변경은 아니다.

완료/누락은 계획의 `(mode, repeat, case_id, route)`로 대조한다. 결과가 하나도 없어도 예정 분모와 미완료 상태를 보고한다. 예산이 없는 과거 manifest를 새 코드로 live 재개하지 않으며 새 계획을 만들어야 한다. 과거 자료의 report/compare 재생은 지원한다.

## 대시보드 연결 범위

현재 기본 선택 D는 운영 화면의 `POST /api/scans/preview` → 관리자 승인 → `POST /api/scans/run` → `scan_target()` → 실행 기록 저장/조회로 이미 연결돼 있다. 이번 보완은 미리보기에 실행 방식을 명시하고, 결과 화면에서 실제 `execution.scanner`와 `execution.llm_used`를 표시한다. 출처가 없는 옛 기록은 미기록으로 표시한다.

운영 화면의 기본 검사는 AI를 호출하지 않는다. 따라서 이 화면에 10,000회 설정을 달아 Worker가 연결된 것처럼 표현하지 않는다. R0/R1/R2 실험기는 일회용 Memos와 호스트 제어에 의존하며 운영 화면에서 선택 실행할 수 있는 상태가 아니다.

R0/R1/R2를 운영 화면에서 실행하려면 승인된 대상 설정을 받는 운영 실행기, 비동기 실행 ID·상태 조회·취소, #107 근거 계약에 맞춘 저장과 인증 참조, 화면의 경로 선택을 함께 연결해야 한다. #100 통합 담당과 범위를 맞출 후속 작업이며 이번 비교 코드 보완으로 완료 처리하지 않는다.

## 검증

- Linux 컨테이너: 예산 HTTP 경계, 여러 사례 계획·집계, 기존 실행 경계·근거·Worker 계약·판정 관련 단위/로컬 HTTP 테스트 **127개 통과**. 일부 Worker 계약 테스트는 대역을 사용하며 실제 모델 성능 시험이 아니다.
- Windows: 새 계획·집계 테스트 **11개 통과**, CLI 옵션 확인.
- 별도 일회용 PostgreSQL: 대시보드 승인·역할·실제 로컬 GET·저장·재실행 방지 테스트 **2개 통과**. 기존 개발 DB는 사용하지 않았다.
- Node: 검사 실행 출처·알 수 없는 옛 기록·HTML 이스케이프, 기존 입력 상태 표시 테스트 통과. JS 문법 검사 통과.
- 기존 자료를 임시 사본에서 재집계해 **132회·기존 그룹 지표·제외된 중단 실행이 모두 동일**함을 확인했다.
- 별도 네트워크 공간을 거치는 모델 연결부 점검 통과: 상한 2회에서 실제 응답 서버 수신 2회, 다음 호출 429, 종료 후 409, Worker의 모델 직접 접근·카운터 접근 불가. [점검 결과](2026-11-13-model-budget-bridge.json). `python -m ap_eye.tests.run_model_budget_bridge --output <새 디렉터리>`로 재현한다. 가짜 로컬 응답 서버를 사용하며 실제 모델 호출·토큰 사용은 발생하지 않는다. 최초 점검의 lab 식별자 길이로 인한 정리 오류를 고친 뒤 다시 실행했고, 소유 리소스 정리와 기존 컨테이너 보존까지 확인했다.

전체 216회 live 실행, 확대 탐지 성능, 상주 엔진의 취소/복구 검증은 수행하지 않았다. #127은 열린 상태와 PR Draft를 유지한다.
