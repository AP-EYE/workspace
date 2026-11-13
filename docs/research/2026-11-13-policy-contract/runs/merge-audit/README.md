# 병합 전 자체 점검과 추가 회귀 수정

점검 시작 head는 `3649205dfab157803652cac9959ca67481939802`, 원격 develop은 `3b169e76c1be4eb0068f4a5917097c26360466c1`이었다. 제품 소스 `4f57f4c`에서 아래 두 종류의 회귀를 수정했다. `results.json`의 26개 소스 해시를 실제 파일과 해당 커밋에 대조했다.

## 발견한 문제와 수정

1. **이전 runtime의 보호 쿼리가 비교 자료 없이 통과했다.** runtime 5에서 비교키 없이 만든 기록은 쿼리 값이 null이고 proof가 unavailable이다. runtime 6으로 번호를 올리면서 키 부재 차단이 최신 runtime에만 적용되었다. 그 결과 원래와 다른 보호 쿼리도 동일한 빈 문맥으로 간주되어 `compatible=true`가 반환되는 것을 재현했다. 차단을 runtime 번호 대신 HMAC을 가진 context 4 계약에 적용했다. 저장 시/비교 시 키가 각각 없거나 둘 다 없는 경우, 같은/다른 보호 값의 조합을 runtime 5와 6 모두 검사하며 전부 명시적 보류한다. 키가 있는 동일 조건과 공개 조건만 있는 경우는 통과한다.
2. **실제 실행 묶음과 기존 검사 도구가 새 생산자 형식을 따라가지 못했다.** `Lab.python_role`이 만든 실제 archive에는 `query_evidence.py`가 없어 configured fallback import가 실패했다. 파일 복사 허용 목록에 의존성을 추가했다. 이전 검증은 제품 모듈 전체를 복사하거나 v1 함수만 import해서 이 문제를 놓쳤다. 이제 실제 생성 archive만 별도 디렉터리에 풀어 `-I` subprocess에서 boundary/worker 두 역할의 fallback을 실행한다. 네트워크만 합성 응답으로 대체하며 저장소 모듈을 추가 주입하지 않는다.

두 번째 문제의 후속 호환성도 함께 수정했다.

- 기존 Worker 검증은 v3 행 전체를 #103의 v1 행과 직접 비교하여 필드 추가/owner 타입 보존만으로 실패했다. 각 버전의 전체 행을 검증한 뒤 공통 5필드만 비교하고, owner만 v1의 문자열 규약으로 정규화한다. ID·상태·계정·오류의 차이는 그대로 실패하며 가려진 ID/owner와 잘못된 v3 형식도 거절한다. 새 필드는 전체 report에 유지한다.
- 합성 Memos 예제의 `creatorId`와 `visibility`는 공개 조회 조건임을 명시했다. 임의 사용자 쿼리를 자동으로 공개하지 않는다.
- 기존 Memos 통합 검사도 쿼리 포함 경로 문자열 전체를 비교하고 있었다. 현재 저장 계약에 맞춰 경로와 공개 쿼리를 **각각** 원래 gold와 비교한다. 필터 차이를 무시하지 않는다. 기존 #103/gold/과거 실행 자료는 변경하지 않았다.

## 결과와 확인 범위

| 확인 | 결과 |
|---|---|
| 제품·근거·승인 경계·어댑터·Worker 격리 회귀 | [160개 통과](regression.txt). 새 runtime 5/6 키 부재 행렬과 실제 생성 archive의 격리 실행 포함 |
| 별도 Memos 0.9.0 컨테이너 | [실제 GET 10회](memos-validation.json), 기존 gold 4/4 일치, 정책 미확인 대조군 보류, 보고서 인증값 미노출 검사 통과 |
| 새 Memos 결과와 #103 비교 | [검증된 공통 근거 10행 일치](fallback-comparison.json). 새 형식의 [전체 보고서](memos-report.json) 보존 |
| #138 고정 소비자 | [16개 통과](../consumer-merge-audit/tests.txt), 대상 커밋 `899d35b16052d9e644c79f084caf22680eeffe62` |
| 제품 계약/이전 실험 | [56건/40건](results.json), 반례 후속 6건·파서 3건, 이전 short-query fixture 재읽기 일치 |
| 운영 DB·미리보기 | 직전 [18개 운영](../review-kkaturi14/ops.txt) 및 [경고 UI](../review-kkaturi14/ui.txt) 검증을 유지. 이번 수정은 운영 라우트/프런트 코드를 변경하지 않음 |

최종 Memos 검사는 자체 임시 컨테이너만 생성하고 종료했다. 실행 중인 기존 Worker·모델·DB와 #138 작업 폴더는 변경하지 않았다. 새 모델 추론이나 전체 Worker Docker 토폴로지를 재실행한 검증은 아니다. #138의 16개 결과도 고정 소비자 단위 시험이며 전체 운영 통합을 뜻하지 않는다.

GitHub 점검 시 파일 충돌은 없었으나 팀원 승인은 0건이고 `CHANGES_REQUESTED` 상태였다. 등록된 check/workflow 결과도 없었다. 따라서 로컬 검증 통과를 GitHub CI 통과나 팀 승인으로 대체하지 않는다. 정책 연결 전체·실제 신원 검증·#164 운영 통합은 기존 합의 범위를 유지한다.

## 재현

저장소 `src`에서 실행한다. 출력 경로는 기존 자료와 다른 새 폴더를 사용한다. Memos 명령은 자체 테스트 계정·객체를 만들기 위한 POST 이후 승인한 GET 10회만 검사에 사용한다.

```powershell
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m unittest ap_eye.tests.test_query_evidence ap_eye.tests.test_evidence_v3 ap_eye.tests.test_evidence_v2 ap_eye.tests.test_configured_scan ap_eye.tests.test_evidence ap_eye.tests.test_verdict ap_eye.tests.test_get_adapter ap_eye.tests.test_worker_integration ap_eye.tests.test_scopeweaver_isolation -q
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m ap_eye.tests.run_memos_integration --output .runtime/new-merge-memos
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.product_check --output .runtime/new-merge-contract --check-fixture ../docs/research/2026-11-13-policy-contract/runs/review-kkaturi14/short-query-fixture.json
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.check_consumer --ref 899d35b16052d9e644c79f084caf22680eeffe62 --output .runtime/new-merge-consumer
```
