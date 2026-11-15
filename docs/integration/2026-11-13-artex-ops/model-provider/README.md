# 팀 운영 대시보드의 정식 모델 연결 검증 (#164)

## 변경 목적

팀 대시보드의 기존 승인 → ARTEX → 근거 저장 → 결과/취소/이력 연결을 제품 실행 경로로 유지한다. 로컬 시연에서 쓴 별도 서버/런타임 대신 `python -m ap_eye.ops`와 기본 `DockerArtex`를 실행했다. 모델만 서버 설정으로 로컬 또는 OpenRouter를 선택한다. 대상 주소·시나리오 이름·fixture 계정은 제품 코드에 고정하지 않았다.

#155는 develop `9bff65e33577a2a965f856bd8effb1d732e6d0a3`으로 병합됐다. #138 `899d35b`는 Draft OPEN이며 사용자 결정에 따라 별도 경로 비교를 기다리지 않고 ARTEX로 진행한다. #138에서 재사용한 격리/Worker 구성은 유지한다. 전체 정책 소비자와 검증 신원 제공자는 이 변경의 완료 범위가 아니다.

## 재현 설정

기존 운영 의존성과 고정 ARTEX ZIP/Python/PostgreSQL 이미지를 준비한다. OpenRouter 모드에는 로컬 모델 가중치가 필요하지 않다.

```powershell
$env:AP_EYE_DATABASE_URL = '<운영 대시보드 DB>'
$env:AP_EYE_ARTEX_MODEL_PROVIDER = 'openrouter'
$env:AP_EYE_ARTEX_MODEL = 'liquid/lfm-3-1.7b:free'
$env:AP_EYE_ARTEX_MAX_OUTPUT_TOKENS = '1536'
# OPENROUTER_API_KEY와 AP_EYE_TARGET_*는 서버 환경에 별도로 설정한다.
python -m ap_eye.ops
```

모델 가격/가용성은 제공자에서 확인해야 한다. 제품은 자동 모델 선택·유료 fallback·자동 시험 요청을 하지 않는다. 로컬 시연에서는 별도 시험 DB와 `AP_EYE_OPS_TEST_SOURCE`를 사용하고 동일한 제품 앱에 시연용 API 설정을 입력했다. 이 모델 선택이 제품 기본 모델을 바꾸지는 않는다.

## 검증

- `test_ops`, `test_ops_integration`, `test_ops_local`, `test_artex_ops`, `test_remote_model`: **78개 통과**, 별도 PostgreSQL DB 사용. 모델 변경 후 재승인, 키 비노출, 고정 모델/출력 한도, 429 뒤 전송 중단, 진행 중 API 요청 취소, 미관측 비용 null을 포함한다.
- Node `test_ops_scan.mjs`, `test_ops_inputs.mjs`: 통과.
- 정식 앱 + 기본 `DockerArtex` + 실제 OpenRouter LFM3 + 별도 로컬 API: run `dbc452d425f4ae53cb10dfe5`, **completed / GET 2 / BOLA / 로컬 자원 종료 확인**.
- 같은 정식 앱의 진행 중 취소: run `2bff70ac3a048d7a55b6a98b`, **cancelled / 대상 GET 0 / 로컬 자원 종료 확인**.
- 완료 직후 Worker가 추가 모델 요청을 시작한 시점에 수집 종료가 적용되어 미완료 API 요청이 중단됐다. 따라서 해당 실행의 토큰/비용 전체 합계는 null, `upstream_request_state=unknown`으로 남겼다. 연결 종료만으로 원격 제공자의 내부 추론 중단이나 미청구를 확정하지 않는다.
- API 키/요청·응답 본문은 검증 원장에 남기지 않는다. 원장은 모델 설정·횟수·토큰/비용·수신 상태만 저장한다. 실제 요청 기록과 판정은 시연용 데이터다.

이 기록은 별도 시연 래퍼의 성공을 제품 검증으로 대체하지 않는다. 제품 코드의 실제 API 실행과 취소를 새로 확인한 결과다. 대상은 합성 로컬 API이므로 실서비스 탐지 성능 검증은 아니다.

## 화면·인계

능동 검사 미리보기는 모델과 외부 API 전송 여부를 표시한다. 기존 API 인벤토리·트래픽 분석·규칙·대시보드의 개별 화면은 이 변경에서 수정하지 않았다. 실제 소유 자원 종료와 원격 요청 상태를 구분하는 계약은 [현재 계약](../../../../arch/164-artex-ops.md)을 따른다.
