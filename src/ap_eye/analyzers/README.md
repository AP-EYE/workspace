# 기본 분석기 JSON 규칙 설정

정규화된 HTTP 이벤트가 들어오면 `pipeline.analyze_behavior`의 기본 분석기 `baseline-rules`가 같은 `api_id`·`actor`·시간 구간을 묶는다. 기본 설정은 최근 5분 요청·오류 건수를 **관측만** 한다. 임계값·알림 규칙이 없으므로 이를 이상 징후나 BOLA 인가 판정으로 표시하지 않는다. 별도 설정한 규칙이 있을 때만 해당 조건을 평가한다. 레거시 `baseline-1nn`은 제거했다. 운영 화면의 로그 반영과 선택적 자동 수집은 `ops/live_analysis.py`에서 이 결과의 계산·저장을 연결한다. 실제 탐지율·오경보율은 측정되지 않았다.

## 코드 구조

분석기는 입력 계약, 분석 로직, JSON 설정 검증을 나눠 둔다. `pipeline.py`는 정규화 이벤트를 `baseline-rules`에 보낸다. 벡터 기반 조직 ML 예시는 데모에서 이벤트를 숫자 특징으로 변환해 별도 분석기에 전달한다.

| 파일 | 역할 |
|---|---|
| `contract.py` | 분석기 공통 입력·결과 형식, 입력 검증, 결과 계약 검사, 예외를 `error` 결과로 바꾸는 실행 래퍼를 제공한다. |
| `baseline.py` | `DEFAULT_ANALYZER`(`baseline-rules`)를 등록하고 `behavior_rules.py`의 재생·평가 함수를 호출한다. |
| `behavior_rules.py` | HTTP 이벤트를 구간별 숫자 지표로 집계하고, 정상 구간에서 경계를 보정한 뒤 `rules.json` 조건을 평가한다. `run_replay()`는 이 과정을 오프라인으로 이어 실행한다. |
| `rule_config.py` | `rules.json`을 읽고 지표·연산자·규칙 구조를 검증한다. JSON 안의 문자열을 Python 코드로 실행하지 않는다. |
| `rules.json` | 기본 구간 크기, 이벤트 집계 변수, 경계, 알림 규칙을 담는 설정 파일이다. |
| `__init__.py` | 다른 모듈이 분석기·입력 생성기·공통 실행 함수를 가져다 쓸 수 있도록 공개 API를 모아 내보낸다. |
| `../pipeline.py` | 정규화된 이벤트 입력을 기본 규칙 분석기에 전달한다. 벡터 입력에는 자동 대체 분석기가 없다. |

흐름은 **이벤트 → `contract.py` 입력 검증 → `baseline.py` 분석기 선택 → `behavior_rules.py` 집계·보정·규칙 평가 → 공통 결과 계약** 순서다. 설정은 `rule_config.py`가 불러와 평가 전에 검증한다. 회귀 테스트는 `../tests/test_analyzers.py`(공통 계약), `../tests/test_behavior_rules.py`(집계·규칙), `../tests/test_default_analyzer.py`(기본 분석기와 파이프라인 연결)에 나뉘어 있다.

## `rules.json` 설정 따라하기

설정 파일은 이 디렉터리의 [`rules.json`](rules.json)이다. **DB에 저장된 규칙 적용본이 없는 경우에만** 다음 평가에서 이 기본 파일을 읽는다. 저장된 규칙·기존 결과는 기본 파일 변경으로 바뀌지 않는다. 실행 중인 평가에는 이미 읽은 설정의 스냅샷을 사용한다. 먼저 원본을 복사해 두고, 다음 순서대로 수정·검증한다. 아래 전체 예시는 예전 정상 기준 규칙을 명시적으로 재구성한 별도 설정이며, 현재 배포 기본값이 아니다.

1. `event_variables`에 정규화된 요청 이벤트를 숫자로 집계할 변수를 추가한다. `window_seconds`를 넣으면 각 변수의 관측 기간을 지정한다. 아래의 `not_found_count`는 기존 구간의 HTTP 404 건수이고 `recent_reads`는 평가 시점 직전 10분의 요청 수다.
2. `derived_metrics`에 기존 지표나 집계 변수를 조합한 계산식을 추가한다. `not_found_ratio`는 404 건수를 요청 수로 나눈다.
3. 정상 기준 비교가 필요한 경우에만 `limits`에 이전 정상 구간으로부터 계산할 경계를 등록한다. 아래 `requests_high`는 예시 안에서 정의한다.
4. `rules`에 조건을 추가한다. `enabled`는 평가 여부, `alert`는 조건 성립 시 최종 알림 발생 여부다. `alert: false`인 규칙은 결과의 보조 신호만 만든다.

다음은 **파일 전체 형태**로 쓴 예시다. 이전의 `many_objects`·`burst`·`denials` 규칙을 재구성하고 `many_404`와 고정 숫자 규칙 `recent_burst`를 추가한다. **현재 기본값에는 이 규칙들이 없다.** 그대로 붙여 넣기 전 대상 환경의 경보 의도를 확인해야 한다.

```json
{
  "version": 1,
  "window_seconds": 300,
  "min_normal_windows": 8,
  "event_variables": {
    "not_found_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404},
    "recent_reads": {"aggregate": "count", "window_seconds": 600}
  },
  "derived_metrics": {
    "not_found_ratio": {
      "op": "div",
      "args": [{"metric": "not_found_count"}, {"metric": "requests"}]
    }
  },
  "limits": {
    "distinct_ids_high": {"metric": "distinct_ids", "quantile": 0.95},
    "distinct_ratio_high": {"metric": "distinct_ratio", "quantile": 0.95},
    "requests_high": {"metric": "requests", "quantile": 0.95},
    "median_gap_low": {"metric": "median_gap_seconds", "quantile": 0.05},
    "error_ratio_high": {"metric": "error_ratio", "quantile": 0.95},
    "not_found_ratio_high": {"metric": "not_found_ratio", "quantile": 0.95}
  },
  "rules": {
    "many_objects": {
      "enabled": true, "alert": true,
      "all": [
        {"metric": "distinct_ids", "op": "gt", "limit": "distinct_ids_high"},
        {"metric": "distinct_ratio", "op": "gt", "limit": "distinct_ratio_high"}
      ]
    },
    "burst": {
      "enabled": true, "alert": false,
      "all": [
        {"metric": "requests", "op": "gt", "limit": "requests_high"},
        {"metric": "median_gap_seconds", "op": "lt", "limit": "median_gap_low"}
      ]
    },
    "denials": {
      "enabled": true, "alert": false,
      "all": [
        {"metric": "distinct_ids", "op": "gt", "limit": "distinct_ids_high"},
        {"metric": "error_ratio", "op": "gt", "limit": "error_ratio_high"}
      ]
    },
    "recent_burst": {
      "enabled": true, "alert": true,
      "all": [{"metric": "recent_reads", "op": "gte", "value": 10}]
    },
    "many_404": {
      "enabled": true, "alert": true,
      "all": [
        {"metric": "requests", "op": "gt", "limit": "requests_high"},
        {"metric": "not_found_ratio", "op": "gt", "limit": "not_found_ratio_high"}
      ]
    }
  }
}
```

이 예시에 한해 `recent_burst`는 **정상 기준 없이** 최근 10분 요청 수가 10 이상이면 알린다. 이 숫자는 배포 기본값에 포함되지 않는다. 5분은 평가 간격이며 `recent_reads`의 10분은 변수의 관측 기간이다. 각 변수의 기간은 같은 평가 구간 끝 시각을 기준으로 거슬러 계산하므로 서로 다른 기간의 변수를 규칙 하나에 묶을 수 있다. `many_404`는 **요청 수와 404 비율이 각각 이전 정상 구간의 95백분위를 초과할 때** 주 알림을 낸다. `gt`는 경계와 같을 때 발동하지 않는다. `not_found_ratio`의 분모가 0인 구간은 정상으로 처리하지 않고 자료 부족으로 유보한다. 어떤 트래픽 경보도 BOLA 확정이 아니다.

### 필드·연산자 선택

| 영역 | 가능한 값과 의미 |
|---|---|
| 기본 지표 | `requests`(요청 수), `distinct_ids`(서로 다른 객체 수), `distinct_ratio`(객체 수/요청 수), `median_gap_seconds`(요청 간격 중앙값), `error_ratio`(403·404 비율) |
| `event_variables` | `count`(전체 건수), `distinct`(서로 다른 값 수), `count_if`(조건에 맞는 건수), 숫자 필드의 `sum`/`avg`/`min`/`max`, 시간 필드의 `span_seconds`(첫·마지막 이벤트 간 초). 변수마다 선택적 `window_seconds`(1~86400초); 생략 시 공통 평가 구간 길이 |
| `count_if.compare` | 숫자 `status`는 `eq`/`ne`/`gt`/`gte`/`lt`/`lte`; 그 밖의 필드는 `eq`/`ne` |
| `derived_metrics` | `{"metric": "이름"}`·`{"const": 숫자}`를 `add`/`sub`/`mul`/`div`로 조합. 연산마다 `args`는 정확히 2개 |
| `limits` | `{"metric": "지표명", "quantile": 0.95}`처럼 0과 1 사이의 분위수. 등록된 정상 구간 값의 최근접 순위로 계산 |
| `rules`의 `all` | 조건 1~16개를 **모두** 만족해야 발동. 각 조건은 지표와 같은 종류의 등록된 `limit` 또는 유한한 고정 숫자 `value` 중 하나를 비교한다. 연산자는 `lt`/`lte`/`eq`/`gte`/`gt` (`<`/`≤`/`=`/`≥`/`>`). 고정 숫자는 절댓값 1조 이하 |
| `rules`의 `when` | `all` 대신 사용. 수식 간 `gt`/`gte`/`lt`/`lte`/`eq`/`ne` 비교와 `and`/`or`/`not` 조합 가능. `{ "limit": "이름" }`도 피연산자로 사용 가능 |

집계에 허용된 이벤트 필드는 `timestamp`(시간), `api_id`·`actor`(문자열), `record_id`(문자열/정수 ID), `status`(숫자)뿐이다. `count`에는 `field`를 쓰지 않는다. `distinct`는 이들 필드에 쓸 수 있고, `span_seconds`는 `timestamp`에만, `sum`/`avg`/`min`/`max`는 `status`에만 쓸 수 있다. `count_if`는 `field`·`compare`·`value`가 모두 필요하다. 변수·규칙·경계 이름은 영문 소문자로 시작하고 영문 소문자·숫자·밑줄만 허용한다(최대 64자). JSON은 주석·후행 쉼표를 허용하지 않는다.

운영 화면의 **시간별 요청 수**에서 이름과 변수별 관측 기간(1~1440분)을 정한 뒤 규칙의 관찰 지표로 선택하고 **고정 숫자**와 비교한다. 기존 이벤트 집계 변수는 참조를 유지하며 그 외 기존 집계 형태는 이 화면에서 편집하지 않는다. 계산 변수와 지원되는 복합 조건은 기존 편집기를 사용한다. 규칙 적용은 설정만 저장하고 과거 자료를 자동 재분석하지 않는다. **고정 숫자 조건에는 정상 구간 8개가 필요 없다.** 정상 백분위 기준을 참조하는 규칙만 해당 기준이 없으면 유보되며, 그 유보는 별도 고정 규칙의 확정 알림을 지우지 않는다. 공통 평가 간격보다 긴 변수를 정상 백분위 기준에 연결하는 설정은 검증에서 거부한다. 선택한 정상 구간 바깥의 요청까지 정상값에 섞일 수 있기 때문이다.

### 적용 전 확인

`src/`에서 아래 명령으로 **수정한 파일을 파싱하고 설정 계약까지 검증**한다. 성공하면 `rules.json: valid`가 출력된다.

```bash
python -c "from ap_eye.analyzers.rule_config import load_rules; load_rules(); print('rules.json: valid')"
python -m unittest ap_eye.tests.test_rule_config -v
```

설정 유효성 통과는 탐지 품질 검증이 아니다. 변경 전후에 같은 독립적인 정상·이상 이벤트로 재생해 `status`, `alert`, `signals`를 비교하고, 실제 배포 전에는 별도 승인·버전 관리·되돌리기 경로를 마련해야 한다. 위 예시의 8개 정상 구간·95백분위는 운영 임계치로 검증된 수치가 아니다.

## 입력·구간

- 이벤트 필수 키: `timestamp`(시간대 있는 ISO 8601), `api_id`(메서드 + 템플릿 경로), `actor`(안정적인 가명 사용자 식별자), `status`(HTTP 코드), `record_id`(조회 객체 식별자; 없으면 `null`). 쿠키·토큰·응답 전문은 넣지 않는다.
- `aggregate_window(events, api_id, actor, start, duration_seconds=300)`는 `[start, start + duration)`에 속한 이벤트만 집계한다. 요청 수, 서로 다른 객체 수, 서로 다른 객체 수/요청 수, 요청 간격의 중앙값(초), 403·404 비율을 계산한다. ID 자체는 결과에 남기지 않는다. `actor`가 없으면 무작위로 전체 사용자를 합치지 않고 오류로 처리한다.
- 기본 평가 간격은 5분이다. 기본 변수 `recent_requests`는 최근 5분 요청 수, `recent_errors`는 최근 5분 HTTP 400~599 응답 수다. 별도 기간을 가진 변수는 그 평가 구간 끝부터 거슬러 집계한다. 완료된 구간에 요청이 있을 때 집계하며 매분 연속 실행하는 방식은 아니다. 정상 백분위 경계를 **별도로 설정한 경우에만** 이전 정상 구간이 필요하다. 정상 기준의 구간이 겹치거나 관측 구간 이후에 오면 거부한다.

## 기본 규칙과 결과 읽기

현재 `rules.json`에는 5분짜리 `recent_requests`·`recent_errors` 변수만 있다. `limits`와 `rules`는 비어 있으므로 `status: disabled`, `alert: null`이고, `observed_variables`에 값과 각각의 `window_seconds: 300`을 기록한다. 트래픽 화면에서는 **관측 전용**으로 표시하며 알림·정상 판정으로 취급하지 않는다. 이전의 `many_objects`·`burst`·`denials` 규칙은 새 기본값에는 없지만 이미 저장된 규칙 적용본과 과거 결과는 삭제하지 않는다. `/traffic`의 정상 기준 선택 UI는 제거됐으며, 저장된 정상 기준을 이용한 기존 규칙의 평가 경로는 유지한다.

`calibrate`는 **해당 사용자·API의 이전 정상 구간**에서만 백분위 경계를 계산한다. 고정 숫자 규칙은 보정 없이 평가한다. 결과의 `signals`에는 규칙별 관측값·경계·일치 여부가 담긴다. 기준 없는 규칙은 `matched: null`로 유보하지만 다른 고정 규칙의 확정 알림은 남는다. `status: ok`에서 `alert: true`면 주 알림 규칙이 하나 이상 발동했다는 뜻이다. `alert: false`는 모든 활성 규칙이 판정 가능하고 발동하지 않았다는 뜻이며, 자동 수집의 완결성 증명이 없다면 다시 `insufficient_data`로 유보한다. 정상 기준 의존 규칙이 남으면 `insufficient_baseline`, 관측값이 없으면 `insufficient_data`, 주 알림 규칙이 전혀 없으면 `disabled`다. 유보의 `alert`는 `null`이며 정상 판정이 아니다.

### 복잡한 조건을 추가할 때

단순한 AND 조건이면 위 전체 JSON 예시의 `all`을 쓰고, 수식 비교·OR·NOT이 필요하면 **`all` 대신** `when`을 쓴다. 예를 들어 `event_variables`에 `"elapsed_seconds": {"aggregate": "span_seconds", "field": "timestamp"}`를 추가한 후, `rules`에 다음 항목을 추가하면 404 비율 20% 이상이고 첫·마지막 요청 간격이 30초 미만인 구간을 알릴 수 있다. 아래 블록은 **규칙 항목 하나**이므로 전체 파일을 대체하지 않는다.

```json
"many_404_fast": {
  "enabled": true, "alert": true,
  "when": {"op": "and", "args": [
    {"op": "gte", "args": [
      {"metric": "not_found_ratio"}, {"const": 0.2}]},
    {"op": "lt", "args": [
      {"metric": "elapsed_seconds"}, {"const": 30}]}
  ]}
}
```

`not_found_ratio`는 위 전체 JSON 예시의 `derived_metrics`를 재사용한다. `when`은 수식끼리 비교할 수 있고 `{ "limit": "requests_high" }`처럼 보정된 경계도 참조한다. `and`/`or`는 결론이 정해지면 나머지 분기를 계산하지 않는다. 어느 분기가 자료 부족이어도 다른 분기에서 참·거짓이 확정되면 그 결론을 쓰고, 확정할 수 없으면 유보한다. **정상 구간 보정은 참조할 가능성이 있는 지표의 완전성을 먼저 요구**하므로 관측 구간보다 보수적이다.

### 유보와 한계

- 관측 구간에 요청이 없거나, 필요한 값을 계산할 수 없거나, 파생 지표의 0으로 나누기·비유한 값이 나오면 정상으로 간주하지 않는다. 정상 기준의 문제면 `insufficient_baseline`, 관측 구간의 문제면 `insufficient_data`로 유보한다.
- `record_id`에 의존하는 지표(`distinct_ids`·`distinct_ratio`, `record_id`의 `distinct` 또는 특정 ID/`null`이 아닌 값의 `count_if`)는 누락된 ID가 결과를 과소 계산할 수 있다. 이런 값이 필요한 기본 `all` 규칙에서는 누락 시 유보한다. `record_id == null`을 세는 `count_if`는 누락 자체가 측정 대상이므로 사용할 수 있다.
- 이름을 붙인 변수·파생 지표·규칙은 JSON에서 추가할 수 있지만, **새로운 이벤트 필드나 집계 연산자**는 Python 코드와 입력 계약 수정이 필요하다. 한 요청의 원시 문자열을 식에 직접 넣을 수 없고 같은 API·사용자·구간으로 집계한 숫자만 계산한다. 원시 ID·인증값·헤더·본문은 근거에 넣지 않는다.
- 200으로 성공한 권한 위반은 403·404 신호가 없어도 발생한다. 저속·소수 객체 접근은 놓칠 수 있고, 정상적인 대량 조회는 오경보일 수 있다. **이 규칙은 트래픽 이상 탐지이며 BOLA 판정은 별도 `ap_eye/verdict/` 경로다.**

## 로컬 재생

```bash
cd src
python -m unittest ap_eye.tests.test_rule_config -v  # JSON 규칙·ID 누락·단락 평가 회귀 테스트
cd platform_demo
python run_behavior_rules.py                           # 기본 합성 이벤트 JSON (85개 이벤트)
python run_behavior_rules.py /path/to/replay.json      # 저장된 이벤트로 오프라인 재생; 네트워크 요청 없음
npm test                                               # 플랫폼 테스트 자동 발견 포함
```

재생 파일 형식은 `fixtures/behavior_replay.json` 참고: `events`, `api_id`, `actor`, `normal_starts`, `observed_start`, 선택적 `control_start`, `duration_seconds`. 기본 예시는 정상 구간과 독립된 정상 대조·다수 객체 조회 구간을 함께 실행한다. **합성 대조 1건의 통과는 실환경 탐지율·오경보율이 아니다.** 실제 비교에는 독립적인 정상·이상 트래픽과 수집·구간 입력 경로가 필요하다.

기본 합성 재생은 같은 입력을 쓰지만 현재 기본 파일에는 알림 규칙이 없어 두 사례 모두 `status=disabled`, `alert=null`이다. 과거 정상 기준 규칙을 시험하려면 테스트의 `legacy_rules.json`을 **별도 설정으로 지정**해야 한다. 이를 실환경 탐지율·오경보율이나 BOLA 탐지 실적으로 해석하지 않는다.

## 플랫폼 연결

수집·마스킹된 이벤트를 `build_event_input(events, api_id=..., actor=..., normal_starts=..., observed_start=...)`로 묶어 `pipeline.analyze_behavior(input)`에 넘기면 `DEFAULT_ANALYZER`가 `rules.json`을 읽고 결과 계약의 `status`·`score`·`anomalous`·`detail.signals`를 반환한다. 기본 파일은 알림 규칙이 없어 `unavailable`/`anomalous=null`이다. 명시적으로 알림 규칙을 설정해 평가가 확정된 경우에만 `score`는 주 알림 여부를 뜻하는 0/1이다. 정상 구간 부족·객체 ID 누락도 `unavailable`/`anomalous=null`로 남겨 정상으로 오해하지 않는다. 원시 객체 ID는 근거 결과에 포함하지 않는다.

정상 기준을 요구하는 규칙에서 `normal_starts`는 수집/저장 경로에서 이미 정상으로 분류되고 관측 시점보다 이전인 구간이어야 한다. 이 코드는 정상 구간의 신뢰성을 자동 증명하지 않는다. 데모의 `pipeline.run()`은 합성 이벤트를 재생하며, 운영의 로그 반영·자동 수집은 별도 경로다. 데모의 `mock-iforest`는 `platform_demo/mock_analyzer.py`에서 이벤트를 벡터로 바꿔 실행한다. 다른 벡터 기반 조직 ML에도 같은 유형의 어댑터가 필요하다. 관리자 웹에서는 규칙 적용·이력·권한을 관리한다.
