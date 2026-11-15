# 수정된 #155 소비자 통합과 ARTEX 마스킹 수정

2026-11-13, #166을 수정된 #155 기반으로 갱신하고 리뷰·머지 요청하는 검증이다. #155는 `0f4b73c80e65b2d9bc43d88b27bbb20a43e014ba`, #138은 `899d35b16052d9e644c79f084caf22680eeffe62`를 통합했다. 두 PR은 확인 시 미병합이며 원격 develop은 `3b169e76c1be4eb0068f4a5917097c26360466c1`이다. 이전 `artex/1` 결과는 [상위 폴더](../README.md)에 그대로 보존한다.

## 변경과 대조

- #155의 `configured/6`·짧은 보호 값 처리·미리보기 경고·만료 DB 참조 정리를 반영했다. 후속 `4f57f4c`의 context 4 비교 키 누락 차단, Worker 번들 `query_evidence` 포함과 v1/v3 대체 실행 결과 비교도 포함했다.
- ARTEX의 별도 부분 문자열 마스킹을 없애고 configured/ARTEX가 `query_evidence.observation_redactor`를 공유한다. `page=1`로 대상 주소 `127.0.0.1`·ID/소유자 `10`을 훼손하지 않는다. 정확히 같은 응답 값·목록 항목과 URL 쿼리의 원문/디코딩 반사는 계속 가린다. 공개 분류를 자동 변경하지 않는다.
- 의미가 바뀐 새 ARTEX 생산자는 `artex/2`다. evidence 3/context 4/mapping 2/`json-pointer/3`, Worker v1 다섯 필드·`ops/1`은 유지한다. 기존 `artex/1`·configured/5를 지원하되 이미 가려진 값을 복원하지 않는다. context 4의 보호 쿼리는 저장/기대값 어느 쪽의 비교 키가 없어도 보류한다.
- 병합 충돌 네 파일에서 양쪽 기능을 보존했다. ARTEX engine/호출 한도와 경고 응답, 경고 렌더링과 승인 초기화, 실행 방식 표시와 경고/XSS 테스트를 함께 유지했다.

## 검증

| 검사 | 결과 |
|---|---|
| 제품·근거·기존 adapter/Worker/route 및 새 ARTEX query | 173개 통과. 짧은 값·정확한 반사·인코딩 URL·공개 분류/인증 자격 우선·configured 대조·기존/신규 ARTEX의 HMAC 키 유무/조건 불일치 포함. |
| 운영 API 통합 | 최초 68개 중 기존 운영 54개와 ARTEX 13개 통과. 새 ARTEX 검사 1개에서 테스트의 `required_types` 인자 누락으로 `invalid_requirements` 발생. 테스트 입력 수정 후 ARTEX 14개 전체 재실행 통과. 제품의 재사용 검사를 완화하지 않았다. |
| 실제 로컬 GET·PostgreSQL | 보호 `page=1`을 `/notes/10?page=1`로 정확히 2회 전송하고 주소·ID/owner 10과 HMAC 문맥을 보존. 독립 설정과 합성 키를 이용한 과거 조건 비교 통과, `verdict=null`. 실제 신원 검증이나 확정 정책 판정이 아니다. |
| 기존 `artex/1` 자료 | 완료·취소·기한·복구 네 JSON의 기존 digest와 v3 schema 재검사 통과. 원본 미변경. |
| Chromium + 실제 운영 assets/API fixture | ARTEX 선택·보호 쿼리 경고/HTML 이스케이프·승인 초기화·202 이후 조회·취소 갱신·이력·상태/판정 표시·viewer 제한 통과. |
| Node | 실행 방식/AI 사용/구형 근거 및 미리보기 경고, 기존 입력 상태 렌더링 통과. |

실제 고정 ARTEX Worker와 합성 모델을 쓰는 `--short-query` 시험의 원본·자원 정리는 [verification.json](verification.json)과 [native-result.json](native-result.json)에 남긴다. 이 시험은 실제 Worker→승인 broker→로컬 HTTP→v3 저장 연결이며 실제 LLM 추론은 아니다. 운영 테스트는 런타임 fixture를 사용한다. 실제 LLM·전체 정책 소비자·검증 신원 제공자는 기존 인계의 미완료 범위를 유지한다.

## 재현

전용 `_test` PostgreSQL, 프로젝트 Python 의존성, 캐시된 고정 Docker 이미지와 ARTEX ZIP이 필요하다. 기본/공유 DB를 쓰지 않는다. 이번 작업의 DB 컨테이너는 `apeye164-update155-pg`(label `ap-eye.issue164=update155`), loopback 59911 포트다. DB 테스트와 native 시험은 순차 실행했다.

`src/`에서:

```powershell
$env:AP_EYE_TEST_DATABASE_URL = '<dedicated DSN ending /ap_eye_test>'
$env:PYTHONUTF8 = '1'
python -B -m unittest ap_eye.tests.test_artex_query ap_eye.tests.test_evidence ap_eye.tests.test_evidence_v2 ap_eye.tests.test_evidence_v3 ap_eye.tests.test_query_evidence ap_eye.tests.test_configured_scan ap_eye.tests.test_get_adapter ap_eye.tests.test_model_call_budget ap_eye.tests.test_scopeweaver_isolation ap_eye.tests.test_worker_integration ap_eye.tests.test_route_schedule ap_eye.tests.test_route_comparison -q
python -B -m unittest ap_eye.tests.test_artex_ops ap_eye.tests.test_ops ap_eye.tests.test_ops_integration -q
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/new-short-query-proof --approve-local --short-query
node platform_demo/test_ops_scan.mjs
node platform_demo/test_ops_inputs.mjs
# 로컬 Playwright/Chromium. 기존 패키지를 쓰면 PLAYWRIGHT_PACKAGE를 지정한다.
node platform_demo/test_artex_ops_ui.mjs
```

로그는 이 폴더에 보존한다. 첫 새 producer 테스트의 typed visibility 기대값을 문자열에서 `{type,value}`로 바로잡은 뒤 통과했으며, 첫 운영 테스트의 필수 요건 누락 실패도 보존했다. 테스트 중 사용자 작업 공간/다른 실행 자원/실제 운영 키를 수정하지 않았다.
