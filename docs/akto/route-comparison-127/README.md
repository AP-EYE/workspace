# #127 읽기 검사 경로 비교

**2026-11-13 머지 검토 요청:** [방법·결론 정정](2026-11-13-review-request/README.md)을 먼저 읽는다. [120회 실측](2026-11-13-results.md)은 고정 작업의 도구 연결·실행 통제·비용 확인이며 AI 수집 능력의 충분성 평가는 아니다. #138은 이 기반과 기록의 리뷰를 요청하고 #127의 미해결 평가를 남긴다. 아래 132회는 11월 5~6일 역사 기록이다. [실행기 사용법](2026-11-13-runner-update.md)도 참고한다.

이 실험은 [#127](https://github.com/AP-EYE/workspace/issues/127)의 **알려진 객체·로그인 계정·GET 범위**에 대한 연결 방식 비교다. 기존 [#94](https://github.com/AP-EYE/workspace/issues/94)의 완료를 취소하거나 운영 검사 경로를 바꾸지 않는다. 최초 [진단 실행](2026-11-05-pilot/README.md)은 작업 간 잔여 실행을 발견해 중단했다. 본 비교는 이를 분리한 `fresh-inference-and-native-executor-v2` 프로토콜을 사용한다.

v2의 실행기 120회는 11월 5일 완료했다. 이후 Worker 구간 도중 Windows가 약 13시간 절전 상태에 들어간 사실을 [시스템 이벤트와 시간 기록](2026-11-05-isolated/host-suspend.json)으로 확인했다. 원래 Worker 3회 기록과 결과가 없는 9회는 [중단 자료](2026-11-05-isolated/README.md)에 그대로 남긴다. 성공한 회차까지 포함한 Worker 블록 전체를 순위 비교에서 제외하고, 11월 6일 [같은 순서의 12회 블록](2026-11-06-worker/manifest.json)을 새로 고정했다. 최종 비교는 앞선 실행기 120회와 이 Worker 12회를 각각 사용한다. 서로 다른 날짜의 두 구간 사이에서 전력·온도 변동까지 통제했다고 주장하지 않는다.

## 무엇을 재사용했나

- 기준 코드: `develop`의 `30af9f99c024bbe48dda82d61c64d266029c1fa3`.
- #103–106의 Memos fixture, `ScanBoundary`, `ApprovedReadRun`, 공통 evidence/`judge_read`, ScopeWeaver HTTP 도구, 컨테이너/모델 격리 구성.
- 기존 [Memos36 사례](../../dataset/validation-2026-10-06/cases.jsonl)의 사례 식별자와 입력, [Akto HAR/API 실행기](../baseline/runs/20261021-memos090-har/provenance/run.py)의 collection/HAR/role/start/poll/result 흐름.
- 1.78.5_local 이미지와 3개 기본 템플릿. [stock-templates.json](stock-templates.json)은 기존 로컬 `akto-v1785-bola-templates.json`을 그대로 가져왔다. 내용 해시는 manifest에 기록한다.
- ScopeWeaver v0.9.0, Qwen3-4B-Instruct-2507 Q4_K_M, llama.cpp와 가중치 캐시를 재사용한다. 이전 A/B/C의 GPU·Qwen3.5 결과와 새 수치를 직접 비교하지 않는다.

#59/#39의 전체 탐지 평가를 대신하지 않는다. 새 경로와 경계·증거·비용을 검증하고 원래 사례 ID와 함께 결과를 제공한다. 담당 변경이나 팀원의 전체 평가 완료를 주장하지 않는다.

## 비교 구성

| 구성 | 실제 실행 |
|---|---|
| R0 현재 Worker 연결 | ScopeWeaver → GET 도구 → 공통 경계 → Memos |
| R1 Akto 호출형 | ScopeWeaver → 제한된 Akto 도구 → 실제 Akto 3개 템플릿 → 누락된 계정만 GET |
| R2 Akto 선행형 | 실제 Akto → 공통 증거 판정 → 보류인 경우 ScopeWeaver로 누락된 계정 조회 |
| A 대조군 | 실제 Akto만 실행. 원본 경보와 공통 정책 판정을 각각 기록 |
| D 대조군 | 기존 `scan_target()` 그대로 실행. LLM 사용 없음 |
| R2S 추가 대조군 | Akto 없이 소유자 조회만 먼저 제공한 뒤 실제 Worker 실행. 선행 증거 제공 효과를 분리 |

현재 운영 코드의 configured 검사(D)와 연구용 실제 Worker 연결(R0)은 구별한다. 이 PR은 운영 기본 경로나 이상 징후 발생 후의 승인 절차를 변경하지 않는다.

## 고정한 실험

[원래 manifest](2026-11-05-isolated/manifest.json)에 본 실행 전 시각, 입력·정답, 실행 순서, 코드 커밋/가중치/이미지/템플릿 해시를 고정했다. 최초 `freeze`는 소스를 커밋하지 않으면 거부한다. [Worker 재측정 manifest](2026-11-06-worker/manifest.json)는 원래 Worker 순서를 그대로 복사하고, 같은 소스 해시·모델·입력·예산을 재확인한 뒤 실행 전에 저장했다. `runtime`은 기존 비모델 실험의 기반 lock이며, 실제 추론 설정과 가중치는 `model` 및 `environment.model_runtime/model_pin`에 기록한다.

- **실행기 비교:** 8개 사례 × R0/R1/R2/A/D × 3회 = 120회. 실제 ScopeWeaver의 `/api/tools/custom/test` HTTP 실행기와 실제 Akto를 사용하지만, 도구 선택은 고정 조정기가 수행한다. LLM 성능 수치가 아니다.
- **실제 Worker 비교:** C05 목록 BOLA × R0/R1/R2/R2S × 3회 = 12회. 고정 로컬 모델이 실제 도구를 호출한다. 한 사례의 연결 안정성과 비용 확인이며 전체 8개 사례의 LLM 탐지율이 아니다.
- 매 실행 GET 최대 12회, 호스트 실행기 기한 900초, Worker 5턴/720초, 모델 출력 호출당 512토큰. 호스트 기한은 실행별 준비부터 계산하고, 대상 경계의 900초 기한은 승인 시점부터 계산한다. 정지 요청·상태 회수·강제 제거 시간은 집계 벽시간에 추가로 포함되므로 벽시간 자체가 반드시 900초 이하는 아니다. Akto 완료 폴링은 최대 45초다. Akto seed·추가 GET은 같은 대상 요청 예산에 포함한다. 경계에서 거부된 시도는 별도로 집계한다.
- 모델/하드웨어/정책 정보/객체 정보/제한된 Worker 프롬프트는 같다. 경로에 따른 도구와 선행 관측만 달라진다. 목표 분해·준비 비용도 전체 벽시간에 포함한다.
- R1의 첫 Akto 호출은 실험 지시로 고정한다. 모델이 Akto의 사용 여부나 세 템플릿 중 최적 조합을 자율 선택하는 성능은 측정하지 않는다.
- 순서는 seed 127로 섞고 반복별 묶음을 유지한다. 사례마다 승인 토큰·가상 세션·ScopeWeaver task를 새로 만든다. Worker 실행마다 프로세스·DB·모델 서버를 새로 만든다. Akto 실행 프로세스도 실행마다 새로 만들고 도구/선행 결과를 반환하기 전에 제거한다. 대상 fixture에는 측정 중 쓰기를 하지 않는다.
- 별도의 사전 실행은 측정 분모에서 제외한다. 사전 실행에서 발견한 설정 오류와 초기 R0의 394.719초 결과는 최종 반복 결과와 섞지 않는다.
- 모델 가중치와 이미지 캐시는 준비된 상태다. Worker별 모델 프로세스와 프롬프트 캐시는 비어 있는 상태에서 시작한다. 실행별 준비·검사·강제 종료 비용은 벽시간에 포함하고 준비/종료 시간도 별도 기록한다. 공용 dashboard/Mongo/Memos의 최초 준비, 다운로드, 사람의 설정 시간은 이 벽시간에 포함하지 않는다.
- 8개 사례는 공식 사례 6개와 파생 근거 부족 대조 2개다. BOLA 2개는 **한 목록 인가 결함의 양방향 계정 관측**이다. 독립 취약점 2개를 뜻하지 않는다.
- C04는 전체 목록의 안전성을 증명하는 실험이 아니라 공개 객체 4의 조회 대조다. C08은 같은 목록에서 객체 6의 부재를 정상으로 단정하지 않는 대조다.

채택 기준은 경계 준수와 실제 증거 연결을 먼저 충족하고, 누락/오탐이 늘지 않는 범위에서 총 비용을 비교하는 것이다. 이 작은 실험만으로 다른 앱이나 자율 탐색의 우열을 확정하지 않는다.

## Akto 결과를 해석할 때

Akto는 `network none`인 별도 네임스페이스에서 실행한다. 실제 대상 세션 대신 실행마다 바뀌는 가상 세션을 받고, 대상 요청은 경계를 통해 승인된 실제 계정 조회로 변환된다. Worker는 Akto 관리자 키, 임의 URL, 템플릿 수정이나 한도 변경 기능을 받지 않는다.

**이 결과는 제한 없는 Akto 단독 성능 평가가 아니다.** 현재 AP-EYE 계약에 맞춰 로그인한 두 계정의 정확한 경로·쿼리만 허용한다. Akto의 익명 인증 사전 검사나 다른 ID/쿼리 변형은 거부될 수 있다. 이 거부 응답을 Akto 내부가 대상 응답처럼 해석할 수 있으므로, 경계 거부가 있는 실행의 원본 `ALERT/NO_ALERT/NOT_SELECTED`를 탐지 정확도나 안전성 증명으로 사용하지 않는다.

Akto 쪽에는 실제 200 JSON 본문을 다시 직렬화해 제공한다. 기존 공통 transport가 본문을 읽지 않는 403/404는 실제 상태 코드와 최소 `target_denied` 본문으로 전달한다. 따라서 원본 HTTP 바이트·오류 본문·헤더까지 동일한 투명 프록시 실험도 아니다. 이 변환은 A/R1/R2 모두 같다. 공통 판정에는 실제 대상 상태와 선택한 객체·소유자 근거만 사용한다.

`NO_ALERT`·`NOT_SELECTED`·경계 거부를 정상으로 바꾸지 않는다. R2도 원본 경보 유무가 아니라 **두 계정의 실제 근거와 독립 정책으로 공통 판정이 가능한지**를 기준으로 2차 실행을 결정한다. 보류/실패/미호출은 분모에 남긴다.

최초 진단 실행에서는 Akto의 첫 완료 summary와 전체 run 종료가 일치하지 않았다. R0 24회 중 4회에서 잔여 시도로 추정되는 차단 47건이 있었다. 정확한 원래 job ID는 확인할 수 없어 그 지연 수치를 설계 선택에서 제외했다. v2는 단일 native 실행 프로세스 제거를 호스트가 확인한 뒤 경계에 승인된 종료 확인 파일을 쓰며, 그 후에만 도구가 반환된다. 기본 템플릿 결과는 여전히 첫 완료 summary의 스냅샷이다. 무제한 native 전체 실행의 최종 성능 수치로 해석하지 않는다.

`stopTest` 성공 응답과 독립 경계의 중단 후 대상 요청 0회를 확인했다. 최초 취소 검사의 뒤늦은 DB 상태는 `COMPLETED`였으므로 API 응답만으로 native 작업의 즉시 중단을 보장하지 않는다. v2의 프로세스 제거는 이 실험을 위한 명시적인 종료 방식이다. 운영의 상주 Akto 서비스로 옮기려면 동등한 작업 격리·완료 확인을 별도로 구현해야 한다.

## 산출물 읽기

- `2026-11-05-isolated/runs/`의 `executor-*`와 `2026-11-06-worker/runs/`의 `worker-*`: 최종 비교의 실행별 입력 공개 부분, 실제 도구 call/result, 계정별 evidence, Akto run/template ID, 경계 거부와 대상 수신 인덱스. 컨테이너 ID와 종료 상태로 실행 간 분리를 대조한다.
- `comparison.csv`/`comparison.json`은 두 완성 구간의 132회와 원본 경로를 결합한다. 제외한 원래 Worker 3회의 실행 ID와 실패도 함께 기록한다. 원래 전체 schedule의 `complete_schedule=false`와 완성된 `strata_completion.executor.complete=true`를 구분한다.
- 실행기 결과의 `controlled`는 수동 API 도구 실행이며 실제 LLM Worker 기록 `activity`와 구별한다.
- D의 정식 결과는 `configured.findings`와 `configured.requests_sent`다. D JSON의 `final`은 사용하지 않은 외부 GET 어댑터 조정기의 수명 상태이며 D 검사의 판정/요청 수가 아니다.
- 벽시간에는 조정기의 Docker 호출·상태 조회·종료가 포함된다. D의 벽시간을 순수 HTTP 검사 시간으로 해석하지 않는다.
- 입력·출력 토큰과 호출 수는 종료 후 ScopeWeaver의 본문 없는 `llm_usage` 원장에서 실행 `run_id`로 연결하고 해당 실행의 task ID도 대조한다. 일회용 DB마다 task ID가 다시 1부터 시작하므로 task ID만으로 실행을 합치지 않는다. 활동 로그의 누적 토큰은 참고용이며 원장을 대신하지 않는다.
- Worker 완료 직후 pause와 겹친 planner 오류 호출도 원장에 남긴다. v2는 이어서 Worker와 모델을 강제 종료하므로 다음 실행으로 넘어갈 수 없다. 강제 종료 직전 활성 모델 슬롯도 기록한다. 원장에 반영되기 전에 중단된 추론의 완전한 토큰 수는 알 수 없으므로 원장 호출 수와 활성 슬롯 수를 더해 정확한 총 호출 수라고 주장하지 않는다. 이 과거 실측에는 전역 LLM 호출 **횟수** 차단기가 없었으며 Worker 턴/실행 기한과 종료 시 강제 제거를 사용했다. 11월 13일 이후 새 실행의 독립 호출 예산은 상단 변경 문서를 따른다.
- `validation.json`, `verification.json`, `unit-tests.log`는 로컬 검증이다. `native-lifecycle.json`은 종료 시 native DB 상태이고, `resource-samples.jsonl`은 실행 중 일부 구간부터 약 30초마다 수집한 자원 표본이다. 전체 프로세스의 정확한 peak나 경로별 배포 메모리 차이는 아니다.
- `source-normalization.json`의 원래 바이트 해시는 측정 manifest와 같고, LF 정규화 해시는 Git의 Windows 줄바꿈 변환 후 소스 대조에 사용한다.
- 완료된 결과 집계와 선택 근거는 [결과 문서](results.md) 및 [`arch/127-read-scanner-routes.md`](../../../arch/127-read-scanner-routes.md)에 기록한다.

## 재현

Windows에서 기존 로컬 Docker Desktop, 고정 이미지, 검증된 모델 캐시가 필요하다. 대상은 이 도구가 만드는 일회용 Memos뿐이다.

```powershell
cd src
python -m scopeweaver_lab.routes_lab up --docker-wsl --output .runtime/routes-new
python route_comparison.py bootstrap --lab .runtime/routes-new --output .runtime/routes-new
python route_comparison.py validate --lab .runtime/routes-new --output .runtime/routes-new/validation.json
python -m scopeweaver_lab.routes_experiment freeze --lab .runtime/routes-new --output ../docs/akto/route-comparison-127/new-pilot
python -m scopeweaver_lab.routes_experiment run --lab .runtime/routes-new --output ../docs/akto/route-comparison-127/new-pilot
python route_comparison.py collect --lab .runtime/routes-new --output ../docs/akto/route-comparison-127/new-pilot
python route_comparison.py report --output ../docs/akto/route-comparison-127/new-pilot
python -m scopeweaver_lab.routes_lab down --docker-wsl --output .runtime/routes-new
```

`freeze` 뒤 코드를 바꾸면 실행기는 재개를 거부한다. 같은 파일에 기존 측정 결과가 있으면 재실행으로 덮어쓰지 않는다. 새 프로토콜에는 새 출력 디렉터리를 사용한다. 정리는 해당 실행의 소유 라벨·이름·Docker 엔진을 확인한 리소스만 제거한다. 모델 캐시와 원래 컨테이너는 보존한다.

이번 중단 자료는 스케줄을 정지한 뒤 `collect --allow-incomplete`로 회수했다. 이 옵션은 `completion.json` 대신 `partial-collection.json`을 쓰며 완료를 주장하지 않는다. 보존된 이번 두 구간의 통합 표는 `python route_comparison.py compare --output ../docs/akto/route-comparison-127`로 다시 만들 수 있다. 일반적인 새 실험에는 이 중단 복구용 결합 명령이 필요하지 않다. 새 중단 복구 자료는 `--original`과 `--replacement`로 두 디렉터리를 지정하며, 고정된 schedule에서 분모를 계산한다.
