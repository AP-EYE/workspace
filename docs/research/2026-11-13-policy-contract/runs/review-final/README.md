# 최종 리뷰 검증

제품 소스 커밋 `f8e4d26`. 소스별 LF 정규화 해시를 checkout 및 해당 커밋과 대조했다. 모든 응답/키는 합성 시험용이며 실제 Worker/LLM 호출은 없다.

- `regression.txt`: 제품·근거·설정/실행 경계·어댑터 회귀 145개. Worker 시작 문구는 mock된 실행 경로의 출력이다.
- `ops.txt`: 별도 임시 PostgreSQL의 운영 기본 13개와 승인/쿼리 통합 4개. 실제 loopback GET과 DB 기록으로 쿼리 전달·원문 미저장·같은 조건의 과거 근거 재사용을 확인한다. 서버/CLI용 실제 운영 비밀키는 만들거나 변경하지 않았다.
- `results.json`: 기존 제품 재사용 계약 56건, 원본 실험 40건 재실행, 반례 후속 6건/파서 3건, 옛 v3 fixture 읽기 일치. 신규 쿼리 정책의 양성/음성·키 수명·구형 번들 검증은 `test_query_evidence`의 8개 시험에 포함된다.
- `query-fixture.json`: 공개 view는 보존, 보호 token은 HMAC 비교값만 남긴 합성 자료. known synthetic key의 사용례이지 운영 키나 실제 검증된 신원이 아니다. expected 문맥은 별도 config로 생성했다. 이 fixture를 복사하는 것 자체가 정책의 적용 범위를 검증하지 않는다.
- [소비자 결과](../consumer-review-final/compatibility.json): #138 `899d35b16052d9e644c79f084caf22680eeffe62`와 현재 제품의 격리 사본 결합 16개.

저장소 `src`에서 로컬 저장소 의존성이 설치된 가상환경으로 실행한다. ops는 전용 테스트 DB URL을 `AP_EYE_TEST_DATABASE_URL`에 지정한다. 이전 결과 폴더를 덮어쓰지 않는다.

```powershell
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_query_evidence ap_eye.tests.test_evidence_v3 ap_eye.tests.test_evidence_v2 ap_eye.tests.test_configured_scan ap_eye.tests.test_evidence ap_eye.tests.test_verdict ap_eye.tests.test_get_adapter ap_eye.tests.test_worker_integration -q
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_ops ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_query_plan_is_not_persisted_and_server_restart_requires_preview ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_query_plan_expiry_shutdown_and_other_operator_do_not_execute ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_approved_scan_sends_exact_gets_and_does_not_repeat_on_refresh ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_role_boundaries_and_unconfirmed_scan_never_sends -q
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.product_check --output .runtime/new-final-result --check-fixture ../docs/research/2026-11-13-policy-contract/runs/product-v3/fixture-v3.json
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.check_consumer --ref 899d35b16052d9e644c79f084caf22680eeffe62 --output .runtime/new-consumer-result
```
