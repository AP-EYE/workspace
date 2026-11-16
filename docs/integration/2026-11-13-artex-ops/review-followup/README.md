# #166 후속 리뷰 수정과 목적 달성 확인

2026-11-15, [재훈님의 후속 리뷰](https://github.com/AP-EYE/workspace/pull/166#discussion_r4565432801)를 반영했다. 최신 원격 develop `7b45297110e8e3b300cd8ef63f27c29b4d7d183b`을 통합한 `e6c7d63` 위에서 수정·검증했다. 변경한 제품 파일의 SHA256과 실제 컨테이너 번들 일치는 [verification.json](verification.json)에 남겼다.

## 리뷰 세 항목

| 지적 | 반영 | 확인 |
|---|---|---|
| 관측을 모두 모은 뒤 native 실패가 오면 수집도 실패로 기록됨 | `broker.complete`를 task/Worker 실패보다 먼저 판단한다. 이미 수집한 관측이 모두 있으면 `completed`이며 함께 조회한 native 상태는 보존한다. 운영자 취소·호스트 기한·종료 미확인은 계속 우선한다. | task failed/paused/timeout, Worker failed 각각의 완전/부분 관측 대조, 취소·호스트 기한 우선 검사 |
| 첫 `work#N` 결과를 전체 Worker 종료로 판단 | activity 이벤트 대신 현재 task의 intent 목록을 한 번의 조회로 집계한다. open/running이 있으면 계속 실행한다. 같은 슬롯의 다음 작업·재개된 작업도 현재 상태로 판정한다. | 여러 intent 중 하나만 done/blocked/exhausted/stopped이고 다른 작업이 open/running인 반례, 슬롯 재사용·재개, 전체 종료 대조 |
| 0.25초마다 Docker exec 상태 조회 | 무거운 snapshot/heartbeat는 직전 조회 완료 후 최소 2초 간격. 로컬 제어 확인은 최대 0.25초 대기이며 취소 이벤트가 대기를 깨운다. | snapshot 간격, 조회 사이 수집 완료·취소의 1초 이내 반영, 실제 컨테이너 취소·기한·재시작 |

`workers=1`은 **동시 실행 수**다. 고정 소스의 [Worker 실행 슬롯 생성](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/engine.go#L760), [현재 intent 조회](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/server.go#L2489), [intent 종료 상태](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/db/exploration.go#L381)를 대조했다. 모델 응답·Planner 결과·과거 activity를 전체 종료 근거로 쓰지 않는다.

조회 결과가 비어 있으면 미확인이다. endpoint 상한인 500건에 닿으면 누락 가능성을 기록하고 작업 소진으로 판정하지 않는다. 이 경우에도 필수 관측 수집 완료, 부모 task 종료, 취소와 원래 기한은 적용된다. 상태별 개수만 저장하고 작업 본문은 저장하지 않는다. 다중 intent 반례는 계약 fixture 검사이며 실제 컨테이너 시험은 현재 제품 설정의 단일 seed 작업이다.

## #164 / #166 목적 대조

| 완료 조건 | 현재 근거와 판단 |
|---|---|
| ARTEX 전용 운영 경로와 기존 configured GET 호환 | 기본 `DockerArtex` 경로를 유지한다. 최신 develop을 충돌 없이 통합했고 기존 운영·configured GET·Worker 회귀가 통과했다. #155는 develop에 포함된다. |
| 승인 입력·상태·취소·근거·저장 계약 | [계약 문서](../../../../arch/164-artex-ops.md)에 실행 ID, 권한, 예산, 종료 확인, 분리 저장과 운영/정책 리뷰 경계를 기록했다. 담당자의 인수 수락을 대신 확정하지 않는다. |
| 승인된 범위·GET·계정·요청/모델 예산만 실행 | 무승인·잘못된 역할·중복 승인·미허용 선택 차단, 모델 설정 변경 후 재승인, 요청/모델 한도 및 lease 회귀 통과. |
| 취소·시간 초과·서비스 재시작 | 실제 고정 ARTEX 시험 3종과 API 회귀 통과. 부분 근거 보존, 자동 재개 없음, 종료 미확인 시 다음 실행 차단을 확인했다. |
| 같은 실행 ID로 성공·실패·부분 근거와 정책/판정 추적 | 실제 PostgreSQL에 별도 kind로 저장하고 digest·참조를 검사했다. 추가 정책 이력은 과거 근거를 덮어쓰거나 대상 GET을 다시 보내지 않는다. |
| 정상·공유·보류·BOLA·취소·실패 화면 및 기존 흐름 | 공개·공유 허용은 정상, 정책 없음은 보류, 비공개 비허용 조회는 BOLA로 API 저장·재조회 확인. Chrome에서는 제품 화면과 API fixture로 상태·판정·취소·이력·권한·입력 보존을 검사했다. 실제 새 LLM 추론을 포함한 전체 브라우저 동선을 이번에 재실행한 것은 아니다. |
| 재현 기록·팀 승인 후 develop 병합 | 재현 기록 완료. 작성자 외 승인·팀 인계 수락·실제 병합은 남아 있다. |

구현과 이 문서의 검증 범위에서 추가 병합 차단 결함을 발견하지 않았다. **#164 전체를 이미 완료·병합했다고 처리하지 않는다.** 작성자 외 팀원 1명 이상 승인 규칙은 그대로다. 이번 확인 시 PR의 자동 check는 0건이며 저장소에 제품 코드 테스트 workflow가 없으므로 로컬 통과를 CI 통과로 표현하지 않는다.

#138은 확인 시 `fa19bf0`의 non-Draft OPEN 상태다. 이 PR에 포함된 선행 구현은 `899d35b`이며, #138의 최신 확대 평가·방법 정정을 이 변경으로 완료하거나 병합했다고 표시하지 않는다. ARTEX 운영 연결을 진행한다는 #164의 기존 사용자 결정은 유지한다. 전체 #149 정책 생성/변환기·검증 신원 제공자는 별도 미완료 범위다. 새 정책 재대조가 보류 이력을 남기는 현재 경계도 유지한다.

## 검증 결과

- Python **355개, 서로 다른 test ID 355개, 실패·건너뜀 0개**: [운영·권한·규칙 154개](ops-regression.txt), [근거·어댑터·Worker·격리 200개](evidence-worker-regression.txt), [공개·공유·정책 없음 저장/조회 1개(하위 사례 3개)](verdict-storage.txt). 초기 42개 검사를 다시 합산하지 않았다.
- [브라우저·Node 기록](ui-tests.txt): Chrome headless와 제품 자산/API fixture 검사, Node 렌더/입력 검사 2종, `operations.js` 구문 검사 통과. 실행 후 ARTEX 선택·호출 상한·설정 JSON 유지, 소비한 승인 해제, 취소·이력, 정상/BOLA/보류·실패/종료 미확인 표시, viewer 제한을 확인했다.
- 실제 고정 ARTEX v0.9.0 + 별도 PostgreSQL + 로컬 HTTP 대상 + **합성 모델 응답** 6개 시나리오 통과. 기존 시연/운영 DB는 사용하지 않았다. 실제 외부 모델 요청은 0회다. 기존 실제 모델 연결 근거는 [11/13 기록](../model-provider/README.md)에 보존한다.

| 실제 컨테이너 시나리오 | 대상 GET | 결과 | 판정 | 시험 전체 시간(초) |
|---|---:|---|---|---:|
| partial_done | 1 | failed / artex_ended_before_required_observations | 보류 | 18.604 |
| worker_fail | 1 | failed / artex_worker_failed | 보류 | 25.640 |
| complete | 2 | completed / required_observations_collected | BOLA | 20.327 |
| cancel | 1 | cancelled / operator_cancelled | 보류 | 18.086 |
| deadline | 1 | timed_out / time_budget_exceeded | 보류 | 35.870 |
| recovery | 1 | interrupted / service_restarted | 보류 | 20.236 |

시간은 시험 프로세스 시작부터 fixture 준비·검사·정리까지이며 운영 성능 측정치가 아니다. `deadline`의 승인 기한은 30초이고 나머지 정리 시간이 포함된다. 여섯 실행 모두 실제 자원 종료를 확인했고, 종료 후 해당 run label로 컨테이너·볼륨·네트워크를 다시 조회한 잔여 수는 각각 0개다. 실행 ID·관측 수·digest·저장 참조·소스 해시는 [검증 JSON](verification.json)을 참고한다.

## 재현

`src/`에서 실행한다. 테스트는 테이블을 비우므로 **전용 `ap_eye_test` DB**를 `AP_EYE_TEST_DATABASE_URL`에 지정한다. 고정 이미지와 검증된 ARTEX ZIP을 미리 준비하고 `AP_EYE_ARTEX_RELEASE`로 가리킨다. 원래 근거 파일은 수정하지 않는다.

```text
python -B -m unittest -v ap_eye.tests.test_artex_ops ap_eye.tests.test_ops ap_eye.tests.test_ops_integration ap_eye.tests.test_ops_local ap_eye.tests.test_security_ops ap_eye.tests.test_remote_model ap_eye.tests.test_behavior_rules ap_eye.tests.test_rule_config
python -B -m unittest -v ap_eye.tests.test_artex_task_status ap_eye.tests.test_artex_query ap_eye.tests.test_configured_scan ap_eye.tests.test_evidence ap_eye.tests.test_evidence_v2 ap_eye.tests.test_evidence_v3 ap_eye.tests.test_query_evidence ap_eye.tests.test_verdict ap_eye.tests.test_get_adapter ap_eye.tests.test_worker_integration ap_eye.tests.test_scopeweaver_isolation ap_eye.tests.test_model_call_budget ap_eye.tests.test_route_comparison ap_eye.tests.test_route_schedule
```

현재 첫 명령에는 추가 저장/조회 사례까지 포함되어 155개가 실행된다. 기록은 기존 154개와 추가 1개를 나누어 실행한 결과다. Python/package 버전은 검증 JSON에 있다.

```text
node platform_demo/test_ops_scan.mjs
node platform_demo/test_ops_inputs.mjs
node --check ap_eye/ops/web/operations.js
node platform_demo/test_artex_ops_ui.mjs
python -B -m ap_eye.tests.run_artex_ops_smoke --output <새-출력-폴더> --approve-local --scenario <시나리오>
```

브라우저 검사는 `PLAYWRIGHT_PACKAGE`로 기존 Playwright 패키지 경로, `PLAYWRIGHT_CHANNEL=chrome`으로 설치된 Chrome을 사용할 수 있다. 컨테이너 시험에서는 `AP_EYE_ARTEX_MODEL_PROVIDER=local`을 지정하고 표의 여섯 시나리오마다 새 출력 폴더를 사용한다. `SmokeLab`은 시험 코드에서만 합성 응답을 제공하며 제품 모델 설정에는 시험 제공자를 추가하지 않았다.
