# v3 검증 산출물

- 제품 소스: `bb3eb146231a8a73509ddab7bd93a5cefaeffd0d`.
- `results.json`: 소켓을 막은 제품 계약 56건, 과거 실험 40건, 반례 후속 6건, 파서 3건. 저장된 v2 fixture 재읽기 일치와 LF 정규화 소스 해시 포함.
- `fixture-v3.json`: 제품 함수로 생성한 합성 응답·고정 시각 fixture. `requests_sent=0`이며 실제 대상 실측이 아니다.
- `regression.txt`: 제품/기존 회귀 135개 통과. 합성 loopback HTTP 포함, 실제 Worker/LLM 호출 없음. 로그의 Worker 시작 문구는 mock된 오케스트레이션 시험에서 출력된다.
- `ops-regression.txt`: 전용 임시 PostgreSQL에서 승인·저장 2개 통과. 시험 클래스명을 잘못 지정한 첫 실행은 로드 오류였고, 실제 `OpsIntegrationTests`로 정정한 실행을 기록했다. 제품 실패를 수정한 결과가 아니다.
- [소비자 검사](../consumer-899d35b-v3/compatibility.json): #138 커밋 `899d35b16052d9e644c79f084caf22680eeffe62`의 임시 소스 사본과 이 제품을 결합한 16개 검사. 원래 작업 폴더·Worker 실행 결과를 변경하지 않았다.

저장소 루트에서 `src`로 이동한 뒤 다음 테스트를 실행한다. 가상환경은 저장소 의존성을 설치한 로컬 환경이다. 운영 테스트는 별도 테스트 DB에만 `AP_EYE_TEST_DATABASE_URL`을 지정해야 한다.

```powershell
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_evidence_v3 ap_eye.tests.test_evidence_v2 ap_eye.tests.test_configured_scan ap_eye.tests.test_evidence ap_eye.tests.test_verdict ap_eye.tests.test_get_adapter ap_eye.tests.test_worker_integration -q
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_approved_scan_sends_exact_gets_and_does_not_repeat_on_refresh ap_eye.tests.test_ops_integration.OpsIntegrationTests.test_role_boundaries_and_unconfirmed_scan_never_sends -v
```

fixture/소비자 결과를 재생성하는 명령은 [v3 계약](../../product-v3.md)에 있다. 새 출력 폴더를 사용하며 이 결과와 v2/초기 결과를 덮어쓰지 않는다. 소스 해시는 checkout과 해당 제품 커밋 양쪽의 파일 내용에 일치함을 확인했다. 원래 `run-1`, `product-v2`, `consumer-899d35b`, `cases.json`, `model.py`, `run.py`는 직전 v2 산출물 커밋 `6dcb724` 이후 변경하지 않았다.
