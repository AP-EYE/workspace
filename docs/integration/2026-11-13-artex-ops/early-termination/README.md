# ARTEX 조기 종료 리뷰 반영

> 이 문서는 2026-11-13 `725e080`의 검증 이력이다. 2026-11-15 후속 리뷰에서 완료 판정 순서, 전체 intent 상태 집계, 조회 간격을 수정했다. 현재 계약과 재검증은 [후속 리뷰 기록](../review-followup/README.md)을 따른다.

[PR #166 리뷰](https://github.com/AP-EYE/workspace/pull/166#discussion_r4562018199)는 ARTEX가 실패하거나 일부 관측만 수집하고 종료해도 호스트가 승인 기한까지 기다리는 문제를 지적했다. 이제 작업 상태와 Worker 종료 이벤트를 조회해 즉시 요청 승인을 닫고, 소유 자원을 정리하고, 수집된 부분 근거·정책·판정을 불변 레코드로 저장한다.

## 종료 계약

- 고정 v0.9.0의 [작업 종료 상태](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/db/tasks.go#L71)는 `done`, `failed`, `timeout`이다. `paused`도 이 일회성 실행에서는 재개하지 않고 정리한다.
- [작업 조회](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/server.go#L1847)와 [activity 증분 조회](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/server.go#L2763)를 사용한다. 상위 작업은 `running`이어도 단일 수집 Worker가 끝날 수 있으므로 `work#N`의 `kind=result` / `is_error`를 함께 확인한다. Planner의 결과, 도구 결과, 모델 응답의 DONE 문자열은 종료로 간주하지 않는다.
- activity는 cursor를 넘겨 100개씩 읽는다. 처음 100개만 반복해서 읽으며 뒤의 종료 이벤트를 놓치지 않는다. 작업 설정·모델 출력·오류 본문은 호스트 저장소에 복사하지 않는다.
- 필수 관측이 부족한 종료는 `failed/artex_ended_before_required_observations`, Worker 실패는 `failed/artex_worker_failed`다. 불완전한 계정 대조는 보류이며 정상 또는 BOLA 근거를 만들어내지 않는다.
- 자원 회수 확인이 실패하면 `termination_unconfirmed`를 유지하고 다음 실행을 막는다. 상태 조회 자체가 실패해도 요청 차단·정리·부분 근거 저장을 시도한다.

## 검증

별도 PostgreSQL과 실제 로컬 HTTP 대상으로 수행한 lifecycle/API 테스트 및 상태 어댑터 단위 테스트 **33개 통과**(77.022초). 기존 운영 API·통합·로컬 실행·모델 전송 테스트 **63개 통과**(119.302초). 합계 **96개**, 건너뛴 테스트 없음. Node 검사 화면 테스트도 통과했다.

추가한 18개 테스트에는 다음이 포함된다.

- 관측 0건/1건 이후 작업 실패, 1건 이후 작업 정상 종료
- 상위 작업이 running인 동안 Worker 실패/정상 종료
- ARTEX 자체 timeout, 외부 pause, 상태 조회 예외
- 모든 관측 수집 후 정상 완료, Worker 실패와 이미 수집된 보안 근거의 분리
- 종료 확인 실패 시 다음 실행 차단
- 부분 근거·digest·정책·판정의 불변 저장, 종료 후 GET 거절, 정상 정리 후 다음 실행 가능
- 실제 상태 API 계약, Planner/도구 이벤트 제외, 민감한 본문 미반출, cursor 페이지 진행

실제 고정 ARTEX 바이너리와 Docker에서도 `partial_done` 및 `worker_fail`을 재현했다. 두 경우 모두 상위 작업 상태는 `running`이었다. 수정된 호스트가 Worker 종료를 감지해 180초 기한보다 일찍 종료했다.

| 시나리오 | 실제 GET | 실행 결과 / 이유 | 판정 | 실행~정리 시간 | 자원 종료 |
|---|---:|---|---|---:|---|
| 1건 수집 후 정상 응답 종료 | 1 | failed / artex_ended_before_required_observations | 보류 | 30.016초 | 확인 |
| 1건 수집 후 모델 HTTP 400 → Worker 실패 | 1 | failed / artex_worker_failed | 보류 | 28.358초 | 확인 |
| 정상 수집 대조군 | 2 | completed / required_observations_collected | BOLA | 68.140초 | 확인 |

[검증 요약 JSON](native-verification.json)에 실행 ID, 부분 근거 수·digest, 정책/판정 참조, 요청 차단 시각과 실제 자원 종료를 기록했다. 세 실행 모두 해당 소유권 label의 잔여 컨테이너·볼륨·네트워크가 0개임을 별도로 조회했다.

이 컨테이너 시험의 모델은 실패/조기 종료를 재현하기 위한 **시험용 응답**이며 실제 LLM 추론이나 탐지 성능 평가가 아니다. 제품의 모델 선택 경로에는 시험 모드를 추가하지 않았다. 기존 시연 서버와 그 기록은 변경하지 않았다. 정상 모델 연결 검증은 [별도 기록](../model-provider/README.md)에 있다.

## 재현

`src/`에서 전용 `AP_EYE_TEST_DATABASE_URL`을 지정한다. 단위/통합 테스트는 해당 테스트 DB의 표를 비우므로 운영·시연 DB를 사용하지 않는다. 컨테이너 시험은 별도 `ap_eye_test` DB, 캐시된 고정 ARTEX 바이너리와 Docker 이미지를 요구한다. `AP_EYE_ARTEX_MODEL_PROVIDER=local`로 실행하며 실제 모델 가중치는 로드하지 않는다.

```text
python -B -m unittest -v ap_eye.tests.test_artex_task_status ap_eye.tests.test_artex_ops
python -B -m unittest -v ap_eye.tests.test_ops ap_eye.tests.test_ops_integration ap_eye.tests.test_ops_local ap_eye.tests.test_remote_model
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/review-partial --approve-local --scenario partial_done
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/review-failure --approve-local --scenario worker_fail
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/review-complete --approve-local --scenario complete
```
