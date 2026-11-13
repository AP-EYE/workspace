# ARTEX 운영 실행·취소·근거 이력 계약 (#164)

2026-11-13 기준 구현 제안이다. 운영 기본은 기존 configured GET이며, 운영자가 ARTEX를 선택한 새 경로에는 Akto를 넣지 않는다. 팀 리뷰 전이며 심재훈·곽민경의 담당 수락이나 전체 정책 기능 완료를 뜻하지 않는다.

## 선행 계약 대조

| 원본 | 적용과 차이 |
|---|---|
| develop `3b169e76c1be4eb0068f4a5917097c26360466c1` | #149 정책 설계 포함. 정책 생성·API 규칙 변환·검증 신원 제공자는 구현돼 있지 않다. |
| [#155](https://github.com/AP-EYE/workspace/pull/155) `0f4b73c80e65b2d9bc43d88b27bbb20a43e014ba` | evidence 3/context 4/mapping 2/extractor `json-pointer/3`, configured runtime 6과 [쿼리 재사용 계약](../docs/research/2026-11-13-policy-contract/query-reuse.md)을 사용한다. 호스트 broker가 v3를 생산하고 저장한다. 짧은 보호 값의 과도한 마스킹, 과거 context 4의 비교 키 누락, Worker 대체 경로 번들 호환 수정까지 포함한다. 계정 속성은 `operator_config`/`unverified`이며 검증 신원으로 승격하지 않는다. |
| [#138](https://github.com/AP-EYE/workspace/pull/138) `899d35b16052d9e644c79f084caf22680eeffe62` | 고정 ARTEX 0.9.0, network none Worker, 읽기 전용 루트/채널, 권한 제거, 전용 DB/모델 자원 및 호출 횟수 차단기를 재사용한다. Worker에는 기존 다섯 필드의 v1 도구 근거를 보내며 기존 decoder는 바꾸지 않는다. |
| #164 추가 | 호스트 승인 broker, Docker exec 파이프, 비동기 운영 실행, 취소·기한·재시작 회수, 분리 저장·화면. 모델 호출은 20회 기본/1,000회 상한이다. 이미 허용된 추론의 종료는 호출 차단과 별도로 소유 컨테이너 제거를 확인한다. |

두 PR은 위 확인 시 미병합이다. 사용자가 미병합 head를 별도 사본에 통합해 구현하도록 착수 조건을 변경했다. 별도 `feature/164-artex-ops`의 최초 통합 커밋은 `38fc57c`이며, 이후 수정된 #155의 위 head를 다시 통합했다. 다른 채팅의 미공개 커밋과 진행 중인 #138 실험은 포함하지 않았다. 이 PR이 #138 확대 평가나 경로 우열을 대신 확정하지 않는다.

## 실행과 승인

| API | 권한 / 동작 |
|---|---|
| `POST /api/scans/preview` | admin. `config`, `engine=configured\|artex`, `max_llm_calls`를 검증한다. 미리보기 자체의 대상·모델 요청은 0회다. ARTEX 계획은 최대 100개, 10분 동안 메모리에만 보존한다. DB에는 참조와 engine/호출 한도만 남긴다. |
| `POST /api/scans/run` | admin + `approved=true`. 같은 사용자 계획을 한 번만 소비한다. ARTEX는 `202`와 새 24자리 run ID를 반환한다. configured는 기존 동기 `200`을 유지한다. |
| `GET /api/scans/{id}` | viewer 이상. 실행·부분/최종 결과, 참조된 정책과 판정 이력을 조회한다. 조회는 실행을 시작하지 않는다. |
| `POST /api/scans/{id}/cancel` | admin. 추가 GET 입구를 먼저 닫고 비동기 종료를 요청한다. 반복 요청은 같은 실행에 적용된다. |
| `POST /api/scans/{id}/judgments` | admin + 별도 `adopt=true`. 독립 과거 설정과 객체 정책 ID/버전/출처를 채택해 보류 판정 이력을 추가한다. 대상·모델 요청은 0회다. |

ARTEX는 로컬 GET 최대 200회, 준비를 포함해 최대 900초, 모델 호출 1~1,000회를 허용한다. 실제 한도는 승인 미리보기의 설정이다. 대상 자격증명은 서버의 `AP_EYE_TARGET_*` 환경변수로만 받고 Worker에는 전달하지 않는다. Worker는 승인된 API 키·객체·계정 조합만 선택한다. 임의 URL·헤더·메서드는 받지 않는다. 같은 선택의 재호출은 첫 근거를 반환하며 GET을 추가하지 않는다.

모든 ARTEX 인스턴스는 별도 자원을 사용한다. 새 대상/모델 호출 승인은 이전 실행에 재사용하지 않는다. 미종료/종료 미확인 ARTEX 기록이 있으면 새 검사를 거절한다. 운영 서비스는 DB 수명 잠금으로 한 인스턴스만 기동한다(uvicorn worker 1). 같은 DB를 사용하는 두 번째 서비스가 첫 서비스의 실행을 복구 대상으로 회수하지 못한다.

## 상태·종료·재시작

`queued → running → stopping → completed/cancelled/timed_out/failed`를 사용한다. 컨테이너 또는 파이프 종료 확인이 실패하면 최종 상태는 `termination_unconfirmed`다. 재시작은 `interrupted` 또는 `termination_unconfirmed`다. 기존 조치 상태 `open/reviewing/resolved`와 별개다.

- `cancel_requested_at`: 취소 접수. 이미 송신한 GET은 원래 요청 시간 한도 안에서 끝난다.
- `admission_closed_at`: 새 대상 요청 차단. 모델은 호출 차단기를 닫고 소유한 Worker/모델/DB 자원을 회수한다.
- `termination_confirmed`, `termination_checked_at`: 실제 자원 회수 확인. 취소 응답만으로 완료 처리하지 않는다.
- 모델 입구는 원래 기한 또는 컨트롤러 heartbeat 10초 초과 시 새 호출을 거부한다. heartbeat는 원자적으로 교체하며 호출 횟수를 초기화하지 않는다. 이미 진행 중인 추론은 컨테이너 회수가 확인될 때 종료된 것으로 취급한다.
- 서버 재시작은 원래 설정·자격증명·승인 계획을 복원하지 않는다. 저장한 engine ID, run ID, 자원 이름과 label 소유권을 검사하고 잔여 자원만 제거한다. 부분 근거는 불변 근거/판정으로 고정한다. 실제 모델 원장을 회수하지 못하면 최종 호출 수를 `null`로 두고 마지막 관측값을 별도 보존한다.
- DB 장애 중에도 런타임 종료는 시도한다. 마지막 저장 이후 장애로 잃은 관측은 복원했다고 주장하지 않는다. 미완료 DB 기록은 다음 기동 때 회수하며 자동 재개하지 않는다.

## 저장과 판정 범위

기존 `ops_records`에 별도 kind를 사용한다. 최종 세 레코드와 실행 참조는 한 DB 트랜잭션으로 저장한다.

| kind / ID | 내용 |
|---|---|
| `scan` / run ID | 승인 참조, 상태, 실행 기한, task ID, 요청/모델 호출 수, 취소/종료 시각, 진행 중 근거와 최종 참조 |
| `scan_evidence` / `{run}:evidence:1` | 관측 시각·문맥·추출 버전·digest를 포함한 최종 v3 근거. 이후 정책 대조에서 변경하지 않는다. |
| `scan_policy` / `{run}:policy:1` | 최초 `operator_config` 객체 정책 입력 사본. 실행 승인을 정책 채택으로 간주하지 않아 `adopted=false`. |
| `scan_judgment` / `{run}:judgment:1` | 기존 `read-bola/1` 판정, 위 근거/정책 참조 및 관측 시점 범위. 기존 configured 판정 의미를 유지한다. |
| `scan_policy` / `policy:{hash(policy_id@version)}` | 운영자가 별도로 채택한 객체 정책 사본·출처·버전. 같은 ID/버전의 다른 내용은 409이며 동시 생성도 직렬화한다. |
| `scan_judgment` / `judgment:{new_id}` | `reuse-gate/1`, 평가 시각, 과거 근거/새 정책 참조, 재사용 보류 사유. 이전 판정을 덮어쓰지 않는다. |

새 호스트 근거 생산자는 `artex/2`다. configured/6과 같은 `observation_redactor`를 사용해 보호 값과 정확히 같은 관측 scalar/목록 항목, 보호 값이 포함된 URL 쿼리 구간(디코딩 포함)을 가린다. 독립 설정의 주소·ID·계정·승인 참조에는 인증 자격 가림만 적용한다. Worker의 v1 다섯 필드 반환에도 관측 ID/소유자 가림을 적용하되 형식·decoder는 유지한다. 미리보기는 보호 조건과 1~3자 값의 영향을 경고하고, 다음 유효한 미리보기에서 만료된 값 없는 DB 참조만 정리한다.

`assess_reuse`는 기존 `artex/1` 및 configured/5와 새 `artex/2` 및 configured/6을 각 생산자 계약으로 읽는다. 이전에 가려진 값을 복원하거나 버전을 덮어쓰지 않는다. context 4에서 저장값/독립 기대값 어느 쪽이든 보호 쿼리 비교 키가 없으면 `query_comparison_key_unavailable`로 보류한다. 같은 null 표지만으로 같다고 판단하지 않는다. v1 도구 반환을 v3 근거로 승격하지 않는다. 보호 쿼리 비교에는 #155의 서버 HMAC 키를 사용한다. 원본 보호 쿼리·토큰·응답 본문은 운영 결과에 저장하지 않는다. 미관측 토큰·비용은 0 대신 `null`/미확인이다.

**새 정책 판정은 현재 항상 보류다.** `require_verified_identity=True`를 유지하며 실제 신원 검증원과 #149 정책 소비자/변환기가 없음을 드러낸다. `compatible=true`도 취약성 판정이 아니다. 현재 화면의 객체 정책 채택은 전체 #149 API 정책 채택 UI를 대신하지 않는다. 초기 `read-bola/1` 결과는 운영자 입력에 의존한 기존 판정이며 새 정책의 확정 판정으로 재표시하지 않는다.

## 배포 준비와 인계

Python 운영 의존성과 Docker CLI/엔진이 필요하다. 서버를 신뢰 실행 경계로 취급하며, Docker 권한과 상태 디렉터리는 운영자만 관리한다. 네트워크·이미지·바이너리를 실행 중 자동 설치하지 않는다.

- `AP_EYE_ARTEX_RELEASE`: `scopeweaver_lab/versions.lock.json`의 archive/binary SHA256과 일치하는 로컬 ZIP. 기본은 `src/.runtime/scopeweaver-releases/{archive_sha256}.zip`.
- `AP_EYE_ARTEX_STATE`: 재시작에서도 같은 절대 경로를 유지할 보호된 상태 디렉터리. 기본은 `src/.runtime/artex-ops`. 실행 중 삭제하거나 다른 호스트의 상태로 교체하지 않는다.
- `AP_EYE_ARTEX_DOCKER_WSL=1`: 필요한 Windows 환경에서 기존 Docker Desktop WSL 엔진 연결 방식을 선택한다. 보통은 Docker CLI 기본 context를 쓴다.
- 고정 Python/PostgreSQL 이미지, `scopeweaver_lab/worker.lock.json`의 모델 이미지·가중치 볼륨을 기존 준비 절차로 준비한다. 모델 캐시는 읽기 전용으로 재사용하며 실행별 정리에서 삭제하지 않는다.
- 쿼리 키는 [#155 계약](../docs/research/2026-11-13-policy-contract/query-reuse.md)에 따라 서버에서 관리한다. 키 미설정/폐기 시 재사용을 보류한다.

양유상 구현 제안을 운영 API/저장/화면은 심재훈과, 정책 소비자·확정 판정은 곽민경과 리뷰할 경계다. 담당 수락·전체 분리 저장 책임은 아직 확인되지 않았다. [검증 기록](../docs/integration/2026-11-13-artex-ops/README.md)은 실제 Worker 연결과 합성 모델 시험을 구분한다. 사용자 요청에 따라 수정된 #155를 통합한 #166을 리뷰·머지 요청한다. 실제 LLM의 이 운영 경로 검증과 전체 정책 소비자 연결은 완료로 표시하지 않으며, 선행 PR 병합 반영과 작성자 외 팀원 승인 후 병합해야 한다.
