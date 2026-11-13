# #164 ARTEX 운영 연결 검증

2026-11-13, 별도 `feature/164-artex-ops` 사본에서 검증했다. [계약과 인계](../../../arch/164-artex-ops.md)가 기능 범위의 원본이다. 기존 작업 공간과 #138 실험의 컨테이너·미공개 커밋을 변경하지 않았다.

**후속 갱신:** 수정된 #155 `0f4b73c`와 ARTEX `artex/2`의 검증은 [update-155](update-155/README.md)에 있다. 아래 기록과 JSON은 최초 `artex/1` 실행 이력으로 보존하며 최신 실행으로 덮어쓰지 않는다.

## 확인 결과

실제 고정 ARTEX 0.9.0 Worker·전용 PostgreSQL·Docker 격리 자원·호스트 승인 broker·로컬 HTTP 대상을 사용했다. **모델 응답은 합성 OpenAI 호환 fixture**다. 실제 LLM 추론·탐지 성능·모델 비용이나 #138 비교 실험 완료를 증명하지 않는다. ARTEX 운영 경로에는 Akto 컨테이너/호출이 없다.

| 시나리오 | 실제 대상 GET | 최종 상태 | 실제 소유 자원 종료 | 저장 결과 |
|---|---:|---|---|---|
| 완료 | 2 | `completed` | 확인 | v3 근거, 객체 정책 사본, 초기 BOLA 판정 |
| 실행 중 취소 | 1 | `cancelled` | 확인 | 부분 근거 1건, 보류 |
| 준비 포함 30초 기한 | 1 | `timed_out` | 확인 | 부분 근거 1건, 보류 |
| 별도 컨트롤러 프로세스 강제 종료 후 새 앱 기동 | 1 | `interrupted` | 확인 | 저장된 부분 근거 보존, 재실행 없이 최종 참조 생성 |

복구 시험은 child 프로세스의 `os._exit`로 lifespan/finally를 건너뛴다. 새 앱이 기존 자원을 회수하고 모델 원장의 누적 호출 수를 저장했다. 프로세스 재시작 시험이며 호스트 전원 단절·다른 Docker 엔진·디스크 유실까지 검증하지 않았다. 호출 수는 [verification.json](verification.json)에 있고, 토큰·비용은 미확인이다.

종료 확인에는 engine/label/자원 이름 검증과 Docker 제거를 사용한다. 마지막 완료 회차에는 label로 남은 자원을 재조회하는 확인도 적용했다. 최종 작업 종료 전 네 회차의 소유 label 자원이 모두 없는지 별도로 확인했다. 모델 캐시와 기존 다른 실험 자원은 삭제하지 않았다.

## 회귀와 화면

| 검사 | 결과 / 범위 |
|---|---|
| `test_artex_ops` | 12개 통과. 실제 로컬 HTTP와 전용 운영 DB, 런타임 fixture. 단일 승인·권한·GET 중복/범위 거절·취소/시간 초과·부분 실패·미종료 차단·복구·서비스 종료 원인·다른 서비스 잠금·이력 불변/정책 버전 충돌·모델 lease/예산을 검사한다. |
| 기존 운영 API와 당시 새 수명 테스트 | 60개 통과. `test_artex_ops`, `test_ops`, `test_ops_integration`의 당시 합계다. 이후 추가된 새 테스트는 위 12개에서 재검증했다. |
| evidence/query/configured/model budget | 92개 통과. #155 v1/v2/v3·쿼리 비교와 기본 configured GET 회귀. |
| GET adapter | 30개 통과. 기존 엄격한 v1 decoder와 동시성/예산 경계. |
| isolation/Worker/routes | 37개 통과. #138 격리·Worker 연결·스케줄/경로 단위 회귀다. 테스트 메시지에 실제 모델 시작 문구가 있어도 여기서는 mocked Worker 호출이며 실제 추론이 아니다. |
| Chromium / `test_artex_ops_ui.mjs` | 실제 운영 HTML/CSS/JS + API fixture. ARTEX 선택·미리보기·승인 변경 시 취소·202 후 재조회·취소 후 자동 갱신·근거/이력 열기·정상/BOLA/보류/실패·종료 미확인·viewer 제한. 대상/모델 요청 없음. |
| Node `test_ops_scan.mjs`, `test_ops_inputs.mjs` | 실행 방식/AI 사용·구형 근거 미기록·HTML 이스케이프 및 기존 입력 상태 통과. |
| `git diff --check` | 통과. |

각 suite에 중복 사례가 있어 숫자를 전체 고유 테스트 수로 합산하지 않는다. 로컬 결과이며 호스팅 CI 통과로 표현하지 않는다. Python 실행 환경은 3.13.15, FastAPI 0.162.5, psycopg 3.3.9다.

초기 실패도 구분한다.

- 실제 Worker 시험의 첫 두 회차는 heartbeat 파일을 권한 제거된 root로 쓰려다 준비 후 실패했다(GET 0회, 소유 자원 회수). `/work` 소유 사용자로 원자적 교체하도록 수정했다. 이후 완료·취소·기한·재시작 시험이 통과했다.
- 기존 adapter 타이밍 테스트 `test_finish_drains_inflight_timeout_without_claiming_completion`가 전체 실행 중 한 번 `stopping != failed`로 실패했다. 기존 파일은 변경하지 않았고 해당 30개 suite를 별도로 실행해 모두 통과했다. 최초 122개 실행을 전체 통과로 기록하지 않는다. 관련 타이밍 실패 이력은 #138 [preflight 기록](../../akto/route-comparison-127/results.md)에도 있다.
- 실제 Chromium에서 ARTEX option 태그 오류를 발견해 수정했다. 문자열 렌더 검사만으로 선택 가능 여부를 확정하지 않았으며, 수정 후 브라우저 동선 전체가 통과했다.

## 재현

독립 DB와 캐시를 준비한 뒤 `src/`에서 실행한다. DB 테스트는 표를 비우므로 `AP_EYE_TEST_DATABASE_URL`은 **이 시험만의 `_test` DB**여야 한다. 이번에는 별도 `apeye164-pg-20261113` 컨테이너의 loopback 59911 포트를 사용했다. 공유 운영/실험 DB는 사용하지 않았다.

```powershell
$env:AP_EYE_TEST_DATABASE_URL = '<dedicated PostgreSQL DSN ending /ap_eye_test>'
$env:AP_EYE_ARTEX_RELEASE = '<local ZIP matching versions.lock.json>'
$env:PYTHONUTF8 = '1'
python -B -m unittest ap_eye.tests.test_artex_ops -q
python -B -m unittest ap_eye.tests.test_ops ap_eye.tests.test_ops_integration -q
python -B -m unittest ap_eye.tests.test_evidence ap_eye.tests.test_evidence_v2 ap_eye.tests.test_evidence_v3 ap_eye.tests.test_query_evidence ap_eye.tests.test_configured_scan ap_eye.tests.test_model_call_budget -q
python -B -m unittest ap_eye.tests.test_get_adapter -q
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/new-artex-complete --approve-local --scenario complete
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/new-artex-cancel --approve-local --scenario cancel
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/new-artex-deadline --approve-local --scenario deadline
python -B -m ap_eye.tests.run_artex_ops_smoke --output .runtime/new-artex-recovery --approve-local --scenario recovery
node platform_demo/test_ops_scan.mjs
node platform_demo/test_ops_inputs.mjs
# 로컬 Playwright와 Chromium 필요. 기존 설치를 쓰면 PLAYWRIGHT_PACKAGE를 지정한다.
node platform_demo/test_artex_ops_ui.mjs
```

smoke 출력 폴더는 새 경로여야 한다. 테스트 모델 fixture는 운영 설정에서 선택할 수 없고 이 검증 스크립트에서만 주입한다. test/smoke 실행은 같은 DB에서 순차적으로 수행한다. #138의 실측 모델과 경쟁하는 실제 추론은 수행하지 않았다.

## 남은 인계

실제 모델의 해당 운영 경로 실행, #149 정책 소비자·신원 검증원 연결, 운영/정책 담당 리뷰와 선행 PR 병합 후 develop 기준 재확인이 남아 있다. 객체 정책 재대조는 별도 채택/버전/근거 참조와 보류 사유를 저장하는 연결 지점까지 구현했다. 현재 초기 `read-bola/1` 결과와 새 정책의 `reuse-gate/1` 보류 이력을 구분하며 전체 정책 기능 완료로 취급하지 않는다.
