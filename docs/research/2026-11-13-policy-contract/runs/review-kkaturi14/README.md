# 민경님 추가 리뷰 반영 검증

리뷰: [kkaturi14의 변경 요청](https://github.com/AP-EYE/workspace/pull/155#pullrequestreview-5887534970). 제품 소스 `aba3b32c05782197a7d62ecc18ed3745ea386532`를 검증했다. `results.json`의 21개 LF 정규화 소스 해시는 checkout과 해당 커밋 양쪽에 일치한다.

| 리뷰 지적 | 변경과 확인 |
|---|---|
| 보호 `page=1`이 주소와 ID/소유자 `10`까지 덮어씀 | 전체 결과에 대한 부분 치환 제거. 응답에서 선택한 scalar/목록 항목의 정확한 일치와 URL 쿼리 구간만 검사. 설정·실행 메타데이터와 응답 값의 가림 경로 분리. ID/주소 보존 및 독립 문맥과 재사용 성공 확인 |
| 짧은 값의 영향이 미리보기에 보이지 않음 | 모든 보호 조건의 영향 안내, 1~3자 값 추가 경고. 공개 분류는 운영자가 결정. UI 경고·이스케이프 검증 |
| 만료된 값 없는 DB 참조가 누적됨 | 다음 유효한 미리보기에서 10분 지난 새 형식의 참조만 정리. 재시작 뒤 정리 및 유효 계획·이전 설정 원본·검사 이력 유지 확인 |

보호 `page=1`과 응답 소유자 `1`, 보호 `visibility=PRIVATE`와 응답 `PRIVATE`처럼 정확히 같은 값은 계속 가린다. 공개해도 되는 조회 조건임을 확인해 공개 항목으로 지정한 경우에 보존한다. 재사용에 필요한 값을 가렸으면 보류한다. 임의 텍스트·변환된 비밀값을 모두 탐지하는 기능은 아니다. 상세 계약은 [query-reuse.md](../../query-reuse.md)를 따른다.

- `regression.txt`: 제품·근거·실행 경계·어댑터 149개 통과. Worker 시작 문구는 mock 경로의 출력이다. 실제 모델을 실행하지 않았다.
- `ops.txt`: 별도 임시 PostgreSQL의 기본 13개와 승인/쿼리 통합 5개, 합계 18개 통과. 실제 loopback GET에 `page=1`과 합성 token을 전송하고 저장 결과의 재사용을 확인했다. 운영 DB를 사용하지 않았다.
- `ui.txt`: 미리보기 경고 표시, 입력 HTML 이스케이프, 경고 없는/이전 응답 처리. Node에서 실제 렌더링 함수를 실행했다. 브라우저의 시각 검사는 포함하지 않는다.
- `short-query-fixture.json`: 보호 `page=1`, 문서 ID 문자열 `10`, 응답 소유자 정수 `10`의 합성 사례. expected 문맥은 별도 설정에서 생성했고 결과는 `compatible=true, verdict=null`이다. 기술적 호환성만 확인하며 신원/정책 승인을 주장하지 않는다.
- `results.json`: 제품 계약 56건, 원본 실험 40건, 반례 후속 6건, 파서 3건. 이전 runtime 5의 query fixture도 기대 결과와 일치했다.
- [소비자 검증](../consumer-review-kkaturi14/compatibility.json): #138의 고정 커밋 `899d35b16052d9e644c79f084caf22680eeffe62`와 현재 제품의 격리 사본 결합 16개 통과. 원래 작업 폴더·브랜치·측정 자료를 수정하지 않았다.

runtime은 가림 동작 변경을 구분하기 위해 `configured/6`으로 올렸다. context 4/mapping 2/extractor `json-pointer/3`는 유지하며 v2 및 runtime 3/4/5의 저장 자료를 당시 계약으로 읽는다. 과거 자료에서 이미 가린 값을 복원하지 않는다. 이전 산출물은 덮어쓰지 않았다.

저장소 `src`에서 실행한다. 운영 테스트는 표를 비우므로 반드시 전용 시험 DB를 `AP_EYE_TEST_DATABASE_URL`에 지정한다. 출력 경로는 존재하지 않는 새 폴더를 쓴다.

```powershell
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_query_evidence ap_eye.tests.test_evidence_v3 ap_eye.tests.test_evidence_v2 ap_eye.tests.test_configured_scan ap_eye.tests.test_evidence ap_eye.tests.test_verdict ap_eye.tests.test_get_adapter ap_eye.tests.test_worker_integration -q
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_ops ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_query_plan_is_not_persisted_and_server_restart_requires_preview ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_query_plan_expiry_shutdown_and_other_operator_do_not_execute ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_preview_warns_about_short_protected_values_and_prunes_only_expired_references ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_approved_scan_sends_exact_gets_and_does_not_repeat_on_refresh ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_role_boundaries_and_unconfirmed_scan_never_sends -v
node platform_demo/test_ops_scan.mjs
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.product_check --output .runtime/new-review-result --check-fixture ../docs/research/2026-11-13-policy-contract/runs/review-final/query-fixture.json
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.check_consumer --ref 899d35b16052d9e644c79f084caf22680eeffe62 --output .runtime/new-review-consumer
```
