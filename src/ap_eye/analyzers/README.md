# 기본 분석기 JSON 규칙 설정

정규화된 HTTP 이벤트가 들어오면 `pipeline.analyze_behavior`의 기본 분석기 `baseline-rules`가 같은 `api_id`·`actor`·시간 구간을 묶는다. 기본 설정은 최근 5분 요청·오류 건수를 관측 변수로 기록하고, 알림 규칙은 미보정 `denied_multi_object_403` 하나만 활성이다(아래 "출고 기본 규칙"). 이 규칙은 BOLA/IDOR 탐색 의심 신호일 뿐 인가 판정이 아니며, 관측 변수만으로는 이상 징후나 BOLA 판정으로 표시하지 않는다. 규칙을 비운 설정(명시적 빈 규칙 fixture 등)에서는 관측만 한다. 규칙은 지표·계산 지표를 **고정 숫자(fixed value)와만** 비교한다. 정상 기준·백분위 경계(calibrated baseline)는 더 이상 쓰지 않는다. 운영 화면의 로그 반영과 선택적 자동 수집은 `ops/live_analysis.py`에서 이 결과의 계산·저장을 연결한다. 실제 탐지율·오경보율은 측정되지 않았다.

## 코드 구조

분석기는 입력 계약, 분석 로직, JSON 설정 검증을 나눠 둔다. `pipeline.py`는 정규화 이벤트를 `baseline-rules`에 보낸다. 벡터 기반 조직 ML 예시는 데모에서 이벤트를 숫자 특징으로 변환해 별도 분석기에 전달한다.

| 파일 | 역할 |
|---|---|
| `contract.py` | 분석기 공통 입력·결과 형식, 입력 검증, 결과 계약 검사, 예외를 `error` 결과로 바꾸는 실행 래퍼를 제공한다. |
| `baseline.py` | `DEFAULT_ANALYZER`(`baseline-rules`)를 등록하고 `behavior_rules.py`의 재생·평가 함수를 호출한다. |
| `behavior_rules.py` | HTTP 이벤트를 구간별 숫자 지표로 집계한 뒤 `rules.json`의 고정 숫자 조건을 평가한다. `run_replay()`는 이 과정을 오프라인으로 이어 실행한다. |
| `rule_config.py` | `rules.json`을 읽고 지표·연산자·규칙 구조를 검증한다. JSON 안의 문자열을 Python 코드로 실행하지 않는다. |
| `rules.json` | 기본 구간 크기, 이벤트 집계 변수, 계산 지표, 알림 규칙을 담는 설정 파일이다. |
| `__init__.py` | 다른 모듈이 분석기·입력 생성기·공통 실행 함수를 가져다 쓸 수 있도록 공개 API를 모아 내보낸다. |
| `../pipeline.py` | 정규화된 이벤트 입력을 기본 규칙 분석기에 전달한다. 벡터 입력에는 자동 대체 분석기가 없다. |

흐름은 **이벤트 → `contract.py` 입력 검증 → `baseline.py` 분석기 선택 → `behavior_rules.py` 집계·규칙 평가 → 공통 결과 계약** 순서다. 설정은 `rule_config.py`가 불러와 평가 전에 검증한다. 회귀 테스트는 `../tests/test_analyzers.py`(공통 계약), `../tests/test_behavior_rules.py`(집계·규칙), `../tests/test_default_analyzer.py`(기본 분석기와 파이프라인 연결)에 나뉘어 있다.

## 출고 기본 규칙: `denied_multi_object_403` (미보정)

- 뜻: 같은 사용자·API·300초 창에서 HTTP **403**을 받은 **서로 다른 객체 ID가 5개 이상**이면 BOLA/IDOR 탐색 의심 신호를 낸다. 인가 판정이 아니며 거짓 양성이 없다는 주장도 하지 않는다.
- 임계값 5는 보정하지 않은 고정값이다. 실제 트래픽으로 조정해야 한다.
- 변수 `denied_distinct_objects`는 `{"aggregate": "distinct", "field": "record_id", "status": 403}`이다. `status`는 `record_id`의 `distinct`에만 붙일 수 있는 선택 키이며 100~599 정수(bool·문자열 불가)만 허용한다. 키가 없으면 기존과 동일하다. 결과에는 개수만 담기고 원본 ID는 담기지 않는다.
- 해당 상태 코드 요청 중 객체 ID가 없는 것이 있으면 값은 불확정이며 `insufficient_data`로 남는다(다른 상태의 ID 누락은 영향 없음).
- 의도적으로 기본값에서 제외: 404 다객체(삭제·정합성 점검과 겹침), 성공 응답만의 다객체(페이지 순회와 겹침), 세 번째 신호(요청 순서·소유권 데이터 없이는 임계값 변형밖에 안 됨).

## `rules.json` 설정 따라하기

설정 파일은 이 디렉터리의 [`rules.json`](rules.json)이다. **DB에 저장된 규칙 적용본이 없는 경우에만** 다음 평가에서 이 기본 파일을 읽는다. 저장된 규칙·기존 결과는 기본 파일 변경으로 바뀌지 않는다. 실행 중인 평가에는 이미 읽은 설정의 스냅샷을 사용한다. 먼저 원본을 복사해 두고, 다음 순서대로 수정·검증한다. 아래 전체 예시는 고정 숫자 규칙을 구성한 별도 설정이며, 현재 배포 기본값이 아니다.

1. `event_variables`에 정규화된 요청 이벤트를 숫자로 집계할 변수를 추가한다. 변수 정의 자체에는 관측 범위를 넣지 않는다. 각 규칙에서 선택한 범위로 해당 변수를 다시 집계한다. 아래의 `not_found_count`는 해당 규칙 범위의 HTTP 404 건수다.
2. `derived_metrics`에 기존 지표나 집계 변수를 조합한 계산식을 추가한다. `not_found_ratio`는 404 건수를 요청 수로 나눈다.
3. `rules`에 조건을 추가한다. `enabled`는 평가 여부, `alert`는 조건 성립 시 최종 알림 발생 여부다. `alert: false`인 규칙은 결과의 보조 신호만 만든다. 각 조건은 지표를 **고정 숫자**와만 비교한다.

다음은 **파일 전체 형태**로 쓴 예시다. 고정 숫자 규칙 `recent_burst`·`many_404`를 정의한다. **현재 기본값에는 이 규칙들이 없다.** 그대로 붙여 넣기 전 대상 환경의 경보 의도를 확인해야 한다.

```json
{
  "version": 1,
  "window_seconds": 300,
  "event_variables": {
    "not_found_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404},
    "recent_reads": {"aggregate": "count"}
  },
  "derived_metrics": {
    "not_found_ratio": {
      "op": "div",
      "args": [{"metric": "not_found_count"}, {"metric": "requests"}]
    }
  },
  "rules": {
    "recent_burst": {
      "enabled": true, "alert": true,
      "all": [{"metric": "recent_reads", "op": "gte", "value": 10}]
    },
    "many_404": {
      "enabled": true, "alert": true,
      "all": [
        {"metric": "requests", "op": "gt", "value": 50},
        {"metric": "not_found_ratio", "op": "gt", "value": 0.2}
      ]
    }
  }
}
```

`recent_burst`는 기본 5분 평가 구간의 요청 수가 10 이상이면 알린다. 이 숫자는 배포 기본값에 포함되지 않는다. `many_404`는 **요청 수가 50을 초과하고 404 비율이 20%를 초과할 때** 주 알림을 낸다. `gt`는 기준값과 같을 때 발동하지 않는다. `not_found_ratio`의 분모가 0인 구간은 정상으로 처리하지 않고 자료 부족으로 유보한다. 어떤 트래픽 경보도 BOLA 확정이 아니다.

### 규칙별 평가 범위

`scope`를 생략한 기존 규칙은 여전히 전역 `window_seconds`의 정렬된 고정 구간을 사용한다. 규칙에만 다음 중 하나를 추가할 수 있다(각 규칙의 지표·계산 지표는 그 규칙 범위에서 독립적으로 다시 계산한다).

```json
"scope": {"type": "time_window", "seconds": 600}
"scope": {"type": "last_requests", "count": 1}
```

시간 창은 1~86400초이며 기존 평가 구간 **끝**을 기준으로 `[끝 - seconds, 끝)`를 사용한다. 이 구간 중간에서만 발생하고 끝에서는 끝난 급증은 **잡히지 않는다** — 설계상 의도된 한계이며 우회하지 않는다(`test_time_window_scope_only_checks_the_trailing_seconds_at_bucket_end`가 이 동작을 고정한다). 최근 요청은 같은 API·요청자에서 기본 평가 구간에 들어온 **각 요청**을 끝점으로 직전 N건(1~5000)을 각각 평가하고, 하나라도 일치하면 그 규칙을 일치로 표시한다. N=1은 마지막 요청만 검사하지 않고 현재 구간의 모든 개별 요청을 검사한다. 서로 다른 API의 호출 순서나 세션 경계를 판단하는 기능은 아니다. 로그 반영은 기존처럼 공통 구간의 마지막 완료 버킷에 요청이 있을 때만 평가하며, 매 요청마다 즉시 실행하지 않는다. 수동 재생은 제공된 이벤트 이력을 대상으로 하고, 반영된 로그는 보존 시작점 이전에 필요한 시간이 걸리거나 N건의 이력이 부족하면 해당 규칙을 유보한다. 확인된 다른 규칙의 경보는 유지한다. 완전한 입력을 증명할 수 없는 반영 결과의 `alert: false`도 유보한다. 화면의 규칙 편집에서 공통 시간 창·규칙별 시간 창·최근 N건 중 선택할 수 있다.

**`last_requests` 비용:** 구현은 평가 구간의 요청마다 직전 N건을 다시 집계하므로, 비용은 대략 (구간 내 요청 수) × min(N, 구간 내 요청 수)에 비례한다. 검증된 상한인 구간 5,000건·N=5,000의 최악 입력을 재면 commodity 하드웨어에서 약 28초다(`test_last_requests_scope_worst_case_cost_is_bounded`). 이 정도로 큰 구간·N 조합을 실제로 활성화하면 반영이 눈에 띄게 느려질 수 있으니, 운영에서는 N을 실제로 필요한 작은 값(대개 수십 이하)으로 쓰는 것을 권장한다. 상한 자체(1~5,000)는 이번에는 낮추지 않았다.

### 필드·연산자 선택

| 영역 | 가능한 값과 의미 |
|---|---|
| 기본 지표 | `requests`(요청 수), `distinct_ids`(서로 다른 객체 수), `distinct_ratio`(객체 수/요청 수), `median_gap_seconds`(요청 간격 중앙값), `error_ratio`(403·404 비율) |
| `event_variables` | `count`(전체 건수), `distinct`(서로 다른 값 수), `count_if`(조건에 맞는 건수), 숫자 필드의 `sum`/`avg`/`min`/`max`, 시간 필드의 `span_seconds`(첫·마지막 이벤트 간 초). 규칙마다 선택한 범위로 집계한다 |
| `count_if.compare` | 숫자 `status`는 `eq`/`ne`/`gt`/`gte`/`lt`/`lte`; 그 밖의 필드는 `eq`/`ne` |
| `derived_metrics` | `{"metric": "이름"}`·`{"const": 숫자}`를 `add`/`sub`/`mul`/`div`로 조합. 연산마다 `args`는 정확히 2개 |
| `rules`의 `all` | 조건 1~16개를 **모두** 만족해야 발동. 각 조건은 지표와 유한한 고정 숫자 `value`를 비교한다. 연산자는 `lt`/`lte`/`eq`/`gte`/`gt` (`<`/`≤`/`=`/`≥`/`>`). 고정 숫자는 절댓값 1조 이하 |
| `rules`의 `when` | `all` 대신 사용. 수식(지표·`const`·산술) 간 `gt`/`gte`/`lt`/`lte`/`eq`/`ne` 비교와 `and`/`or`/`not` 조합 가능. 피연산자는 지표·상수·산술식뿐이다 |

집계에 허용된 이벤트 필드는 `timestamp`(시간), `api_id`·`actor`(문자열), `record_id`(문자열/정수 ID), `status`(숫자)뿐이다. 예외로 선택 필드 `path_query_conflict`(1/0/−1)가 있으나 지정한 경로의 이벤트에만 붙으며, 해당 후보 규칙(아래 "후보 규칙")에서만 쓴다. `count`에는 `field`를 쓰지 않는다. `distinct`는 이들 필드에 쓸 수 있고, `span_seconds`는 `timestamp`에만, `sum`/`avg`/`min`/`max`는 `status`에만 쓸 수 있다. `count_if`는 `field`·`compare`·`value`가 모두 필요하다. 변수·규칙 이름은 영문 소문자로 시작하고 영문 소문자·숫자·밑줄만 허용한다(최대 64자). JSON은 주석·후행 쉼표를 허용하지 않는다.

운영 화면에서 이름을 지정한 **계산 변수**를 만들어 규칙의 관찰 지표로 선택하고 **고정 숫자**와 비교한다. 기존 이벤트 집계 변수는 참조를 유지하되 이 화면에서는 표시 전용이며 편집하지 않는다. 규칙별로 범위를 선택할 수 있고, 변수 자체에는 범위가 없다. 규칙 적용은 설정만 저장하고 과거 자료를 자동 재분석하지 않는다. **고정 숫자 조건은 정상 구간 없이 바로 평가한다.**

### 적용 전 확인

`src/`에서 아래 명령으로 **수정한 파일을 파싱하고 설정 계약까지 검증**한다. 성공하면 `rules.json: valid`가 출력된다.

```bash
python -c "from ap_eye.analyzers.rule_config import load_rules; load_rules(); print('rules.json: valid')"
python -m unittest ap_eye.tests.test_rule_config -v
```

설정 유효성 통과는 탐지 품질 검증이 아니다. 변경 전후에 같은 독립적인 정상·이상 이벤트로 재생해 `status`, `alert`, `signals`를 비교하고, 실제 배포 전에는 별도 승인·버전 관리·되돌리기 경로를 마련해야 한다. 위 예시의 고정 숫자는 운영 임계치로 검증된 수치가 아니다.

## 입력·구간

- 이벤트 필수 키: `timestamp`(시간대 있는 ISO 8601), `api_id`(메서드 + 템플릿 경로), `actor`(안정적인 가명 사용자 식별자), `status`(HTTP 코드), `record_id`(조회 객체 식별자; 없으면 `null`). 쿠키·토큰·응답 전문은 넣지 않는다.
- `aggregate_window(events, api_id, actor, start, duration_seconds=300)`는 `[start, start + duration)`에 속한 이벤트만 집계한다. 요청 수, 서로 다른 객체 수, 서로 다른 객체 수/요청 수, 요청 간격의 중앙값(초), 403·404 비율을 계산한다. ID 자체는 결과에 남기지 않는다. `actor`가 없으면 무작위로 전체 사용자를 합치지 않고 오류로 처리한다.
- 기본 평가 간격은 5분이다. 기본 변수 `recent_requests`는 기본 구간의 요청 수, `recent_errors`는 기본 구간의 HTTP 400~599 응답 수다. 규칙에 `scope`가 있으면 동일 변수를 해당 규칙 범위에서 별도로 집계한다. 완료된 기본 구간에 요청이 있을 때 집계하며 매분 연속 실행하는 방식은 아니다.

## 기본 규칙과 결과 읽기

현재 출고 `rules.json`에는 5분짜리 `recent_requests`·`recent_errors` 관측 변수와 활성 규칙 `denied_multi_object_403`이 있다. 이 규칙이 판정 가능하면 `status: ok`와 `alert: true/false`, 확정 못 하면 `insufficient_data`·`alert: null`이다. `observed_variables`에는 값과 각각의 `window_seconds: 300`을 기록한다. 반면 `rules`를 비운 설정(명시적 빈 규칙 fixture, 사용자가 규칙을 모두 제거한 경우)은 `status: disabled`, `alert: null`로 **관측 전용**이며 트래픽 화면에서 알림·정상 판정으로 취급하지 않는다. 이전의 정상 기준 규칙은 새 기본값에는 없지만 이미 저장된 규칙 적용본과 과거 결과는 삭제하지 않는다. `/traffic`의 정상 기준 선택 UI는 제거됐다.

`evaluate(observed, rules_config)`는 집계된 관측 구간에서 고정 숫자 조건만 평가한다. 결과의 `signals`에는 규칙별 관측값·일치 여부가 담긴다. 관측값을 계산할 수 없는 규칙은 `matched: null`로 유보하지만 다른 규칙의 확정 알림은 남는다. `status: ok`에서 `alert: true`면 주 알림 규칙이 하나 이상 발동했다는 뜻이다. `alert: false`는 모든 활성 규칙이 판정 가능하고 발동하지 않았다는 뜻이며, 자동 수집의 완결성 증명이 없다면 다시 `insufficient_data`로 유보한다. 관측값이 없으면 `insufficient_data`, 주 알림 규칙이 전혀 없으면 `disabled`다. 유보의 `alert`는 `null`이며 정상 판정이 아니다. 결과 상태는 `ok`·`insufficient_data`·`disabled` 셋뿐이다.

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

`not_found_ratio`는 위 전체 JSON 예시의 `derived_metrics`를 재사용한다. `when`은 수식끼리 비교할 수 있으며 피연산자는 지표·상수·산술식뿐이다. `and`/`or`는 결론이 정해지면 나머지 분기를 계산하지 않는다. 어느 분기가 자료 부족이어도 다른 분기에서 참·거짓이 확정되면 그 결론을 쓰고, 확정할 수 없으면 유보한다.

### 유보와 한계

- 관측 구간에 요청이 없거나, 필요한 값을 계산할 수 없거나, 파생 지표의 0으로 나누기·비유한 값이 나오면 정상으로 간주하지 않고 `insufficient_data`로 유보한다.
- `record_id`에 의존하는 지표(`distinct_ids`·`distinct_ratio`, `record_id`의 `distinct` 또는 특정 ID/`null`이 아닌 값의 `count_if`)는 누락된 ID가 결과를 과소 계산할 수 있다. 이런 값이 필요한 규칙에서는 누락 시 유보한다. `record_id == null`을 세는 `count_if`는 누락 자체가 측정 대상이므로 사용할 수 있다.
- 이름을 붙인 변수·파생 지표·규칙은 JSON에서 추가할 수 있지만, **새로운 이벤트 필드나 집계 연산자**는 Python 코드와 입력 계약 수정이 필요하다. 한 요청의 원시 문자열을 식에 직접 넣을 수 없고 같은 API·사용자·구간으로 집계한 숫자만 계산한다. 원시 ID·인증값·헤더·본문은 근거에 넣지 않는다.
- 200으로 성공한 권한 위반은 403·404 신호가 없어도 발생한다. 저속·소수 객체 접근은 놓칠 수 있고, 정상적인 대량 조회는 오경보일 수 있다. **이 규칙은 트래픽 이상 탐지이며 BOLA 판정은 별도 `ap_eye/verdict/` 경로다.**

## 로컬 재생

```bash
cd src
python -m unittest ap_eye.tests.test_rule_config -v     # JSON 규칙·ID 누락·단락 평가 회귀 테스트
python -m unittest ap_eye.tests.test_behavior_rules -v  # 집계·고정 숫자 규칙 평가 회귀 테스트
```

`run_replay(events, api_id=..., actor=..., observed_start=..., config=...)`는 하나의 관측 구간을 집계해 고정 숫자 규칙으로 평가한다. 정상 구간 입력은 필요 없다. **합성 사례 1건의 통과는 실환경 탐지율·오경보율이 아니다.** 실제 비교에는 독립적인 정상·이상 트래픽과 수집·구간 입력 경로가 필요하다.

출고 기본값의 활성 규칙은 `denied_multi_object_403` 하나뿐이며 합성 사례의 결과는 이 규칙에 대한 것이다(규칙을 비운 fixture에서는 `status=disabled`, `alert=null`). 이를 실환경 탐지율·오경보율이나 BOLA 탐지 실적으로 해석하지 않는다.

## 플랫폼 연결

수집·마스킹된 이벤트를 `build_event_input(events, api_id=..., actor=..., observed_start=...)`로 묶어 `pipeline.analyze_behavior(input)`에 넘기면 `DEFAULT_ANALYZER`가 `rules.json`을 읽고 결과 계약의 `status`·`score`·`anomalous`·`detail.signals`를 반환한다. 출고 기본 파일은 `denied_multi_object_403`이 활성이라 평가가 확정되면 `score`는 주 알림 여부를 뜻하는 0/1이다. 규칙을 비운 설정이면 `unavailable`/`anomalous=null`이다. 관측값 부족·객체 ID 누락도 `unavailable`/`anomalous=null`로 남겨 정상으로 오해하지 않는다. 원시 객체 ID는 근거 결과에 포함하지 않는다.

관측 구간은 수집/저장 경로에서 하나의 완료된 공통 5분 창으로 집계된다. 데모의 `pipeline.run()`은 합성 이벤트를 재생하며, 운영의 로그 반영·자동 수집은 별도 경로다. 데모의 `mock-iforest`는 `platform_demo/mock_analyzer.py`에서 이벤트를 벡터로 바꿔 실행한다. 다른 벡터 기반 조직 ML에도 같은 유형의 어댑터가 필요하다. 관리자 웹에서는 규칙 적용·이력·권한을 관리한다.

## PyOD ML 이상 탐지 분석기 (#175)

조직이 직접 학습한 PyOD 탐지기를 분석기 계약에 꽂는 선택 모듈이다. 이름은 `pyod-screening`, 버전은 `0.1.0`이며 어떤 탐지기로 학습했든 같다. 탐지기 이름은 결과의 `detail.detector_name`에만 나타난다. 이 모듈은 이상 **신호**만 낸다. **임계값은 PyOD가 학습 데이터로 정한 값 그대로이며 검증되지 않았다.** 탐지 품질 평가가 아니고 BOLA 판정도 아니다. 기본 분석기·`pipeline.py`(데모)에는 연결하지 않았다. 운영 대시보드의 가져오기 평가 경로(`ops/live_analysis.py`의 `evaluate_import()`)에는 아래 ‘운영 대시보드 기본 ML 신호’ 절의 합성 자리표시자 번들로 연결되어 `payload['ml_result']`로 추가 저장된다.

| 파일 | 역할 |
|---|---|
| `ml_detectors.py` | 허용된 탐지기 이름(`iforest`, `hbos`, `ocsvm`, `pca`, `copod`, `ecod`, `gmm`, `inne`, `kpca`, `loda`, `mcd`, `qmcd`, `rgraph`, `cblof` → 같은 이름의 PyOD 클래스. 아래 표 참고)만 만든다. 설정에서 받은 임의의 import 경로·클래스 이름은 실행하지 않는다. |
| `ml_bundle.py` | 학습된 탐지기 번들의 구조·검증과 skops 직렬화(`dump_bundle_bytes`/`load_bundle_bytes`)·파일 저장·불러오기. |
| `ml_screening.py` | `create_ml_analyzer(detector_name=..., model_path=...)`(또는 `model_bytes=...`)가 `Analyzer`를 돌려준다. |
| `train_ml_screening.py` | 오프라인 학습 함수 `train_bundle(...)`와 CLI. |
| `requirements.txt` | `pyod`·`numpy`·`skops`·`joblib`(출처 기록용) (이 환경에서 확인한 버전으로 고정). |

설치(`src/`에서):

```bash
pip install -r ap_eye/analyzers/requirements.txt
```

학습: 입력 JSON은 벡터 계약의 `api_id`, `features`, `baseline_windows`만 쓴다(`observed_window`는 무시). 출력 파일이 이미 있으면 거부하며 덮어쓰려면 `--force`를 준다. 학습 실패는 0이 아닌 종료 코드로 끝난다.

```bash
python -m ap_eye.analyzers.train_ml_screening --detector iforest --input traffic.json --output models/iforest.skops --params '{"contamination": 0.1, "random_state": 0}'
python -m ap_eye.analyzers.train_ml_screening --detector hbos   --input traffic.json --output models/hbos.skops   --params '{"contamination": 0.1}'
```

추론은 탐지기와 상관없이 같은 방식으로 호출한다. 요청의 `baseline_windows`는 계약 검증만 거치고 점수 계산에는 쓰지 않는다(비교 기준은 학습된 번들). 번들은 호출마다 새로 읽는다.

```python
from ap_eye.analyzers import run_analyzer
from ap_eye.analyzers.ml_screening import create_ml_analyzer

analyzer = create_ml_analyzer(detector_name="hbos", model_path="models/hbos.skops")
result = run_analyzer(analyzer, vector_input)   # score = PyOD decision_function, threshold = PyOD threshold_, anomalous = score > threshold
```

번들은 **skops 아카이브**다. pickle/joblib 역직렬화는 하지 않는다. 불러오기는 탐지기별로 코드에 고정된 허용 목록(아래 표)에 있는 타입만 신뢰하며, 그 밖의 타입이 하나라도 있으면 파일을 읽기 전에 거부한다. 허용 목록은 업로드 내용으로 늘어나지 않는다. 불러오기 전에 ZIP 항목 수·압축 해제 크기를 먼저 검사한다. 파일 확장자로 형식을 판단하지 않는다(`.joblib` 이름에도 새 skops 바이트를 저장할 수 있다). 이 검사는 pickle 실행 경로를 없애지만 임의 파일에 대한 완전한 샌드박스는 아니다. skops 0.16 변경 기록에 따르면 악의적으로 조작된 `Tree` 내부 노드 값은 추론 중 네이티브 충돌을 일으킬 수 있어 기본 신뢰 대상에서 빠졌다. 그래서 **관리자가 직접 학습·검증한 파일만** 올려야 한다. 공격자가 만든 모델에도 서비스가 살아 있어야 한다면 별도의 격리된 작업 프로세스가 필요하다.

| 탐지기 | 허용 타입(skops, 코드에 고정) |
|---|---|
| `iforest` | `pyod.models.iforest.IForest`, `sklearn.tree._tree.Tree` |
| `hbos` | `pyod.models.hbos.HBOS` |
| `ocsvm` | `pyod.models.ocsvm.OCSVM` (kernel `rbf`/`linear`/`poly`에서 동일함을 확인) |
| `pca` | `pyod.models.pca.PCA` |
| `copod` | `pyod.models.copod.COPOD` |
| `ecod` | `pyod.models.ecod.ECOD` |
| `gmm` | `pyod.models.gmm.GMM` (covariance_type full/tied/diag/spherical, n_components=2에서 동일함을 확인) |
| `inne` | `pyod.models.inne.INNE` |
| `kpca` | `pyod.models.kpca.KPCA`, `pyod.models.kpca.PyODKernelPCA` (kernel 기본/linear/poly/rbf/cosine에서 동일함을 확인; sigmoid는 200×4 데이터에서 fit 자체가 `ValueError`(negative eigenvalues)로 실패해 지원 대상으로 보지 않음) |
| `loda` | `pyod.models.loda.LODA` |
| `mcd` | `pyod.models.mcd.MCD` |
| `qmcd` | `pyod.models.qmcd.QMCD` |
| `rgraph` | `pyod.models.rgraph.RGraph` |
| `cblof` | `pyod.models.cblof.CBLOF` (**기본 파라미터만** 확인: 운영 기본 번들 24×4, 60×3 픽스처, 무작위 10/24/40/200×4, 시드 6개에서 fit 성공·타입 1개·한 행 점수 유한·`cluster_centers_.shape == (8, 특성 수)`. 학습에는 n≥10 필요(n=5·8은 `ValueError`). `n_clusters=4` 등 기본값이 아닌 설정은 무작위 60×4 한 건에서 fit 실패가 있어 지원한다고 말하지 않는다) |

각 허용 목록은 해당 탐지기를 새로 학습해 `skops.io.get_untrusted_types`로 확인한 값이다. 확인 범위: pyod 3.6.8 / scikit-learn 1.9.1 / skops 0.16.0, 24×4(운영 기본 번들)·60×3(테스트 픽스처)·200×4 데이터, 표에 적은 파라미터 조합. 이 범위 밖의 버전·파라미터에서는 타입 구성이 달라질 수 있고, 그 경우 번들은 거부된다(허용 목록은 넓히지 않는다). 특성 수는 `ml_bundle._TRUE_FEATURE_COUNT`가 모델의 실제 학습 폭에서 읽어 `features`와 대조한다.

**LOF·KNN을 검토했으나 제외한 이유.** (LOF: 같은 이유로 제외. 데이터가 아주 작으면(24×4) sklearn이 brute 탐색으로 바꿔 `pyod.models.lof.LOF`만 나오지만, 60×3 데이터에서는 `EuclideanDistance64`와 `KDTree`가 추가되고, `algorithm`/`metric`에 따라 `BallTree`/`ManhattanDistance64`로 바뀐다. 즉 데이터 크기·설정에 따라 달라진다.) PyOD `KNN`의 skops 미신뢰 타입 집합은 하이퍼파라미터에 따라 달라진다. `metric='euclidean'`(기본)은 `sklearn.metrics._dist_metrics.EuclideanDistance64`를, `metric='manhattan'`은 대신 `ManhattanDistance64`를 포함하고, `algorithm='auto'`/`'kd_tree'`(기본)는 `sklearn.neighbors._kd_tree.KDTree`를, `'ball_tree'`는 대신 `sklearn.neighbors._ball_tree.BallTree`를 포함한다. 고정된 허용 목록 하나로는 관리자가 올바르게 학습한 KNN 모델(기본값이 아닌 metric/algorithm)을 거부하거나, 함께 검증하지 않은 타입의 합집합으로 넓혀야 한다. 그래서 타입 구성이 하이퍼파라미터와 무관한 위 탐지기만 지원한다. 나중에 다시 검토한다면 설정 조합별 허용 목록 설계가 필요하다(`test_ml_bundle_security.KnnExclusionTest` 참고).

**PyOD 전체 모듈 검토에서 추가로 제외한 탐지기와 이유** (재현 테스트: `test_ml_bundle_security.PyodExclusionTest`). torch/tensorflow/pytorch-geometric/xgboost/hdbscan이 필요한 모듈, 시계열 전용(`ts_*`), 다른 탐지기를 감싸는 메타·유틸 모듈은 범위 밖이다.

| 탐지기 | 제외 이유 (pyod 3.6.8 / sklearn 1.9.1 / skops 0.16.0에서 재현) |
|---|---|
| `abod`, `kde`, `sampling` | KNN/LOF와 같은 타입 불안정. abod는 4특성 n=10이면 PyOD 클래스뿐이지만 n=24·30·60에서는 `EuclideanDistance64`와 `KDTree`가 추가된다. kde는 `algorithm='ball_tree'`면 `KDTree` 대신 `BallTree`, sampling은 `metric='manhattan'`이면 `EuclideanDistance64` 대신 `ManhattanDistance64`가 나온다. |
| `loci`, `rod`, `sos` | 타입 구성은 안정적이지만 학습된 특성 수를 알려주는 속성이 없다(폭 차원을 가진 배열 속성 없음). loci·sos는 폭이 다른 입력에도 `decision_function`이 예외 없이 점수를 낸다(HBOS에서 고친 것과 같은 조용한 오점수 위험). rod는 4특성 학습 모델에서는 예외를 내지만 3특성 학습 모델에 2열 입력은 조용히 점수를 내므로 안전하다고 볼 수 없다. 신뢰할 수 있는 추출 방법이 없어 `_TRUE_FEATURE_COUNT`에 등록할 수 없다. |
| `cof` | 운영 점수 계약(`decision_function([관측 행])[0]`, 한 행) 위반. 타입은 `pyod.models.cof.COF` 하나이고 fit도 성공하지만, 한 행 호출이 `IndexError`로 실패한다(24×4·40×4에서 재현). fit/타입이 유효하다는 사실과 서빙 호환성은 별개다. |
| `lmdd` | 학습된 모델이 살아있는 generator를 가져 skops가 직렬화 자체를 못 한다(`TypeError: cannot pickle 'generator' object`, 24×4 데이터). |
| `mad` | 단변량 전용: 4특성 데이터는 `ValueError('MAD algorithm is just for univariate data...')`. 이 프로젝트의 윈도 계약(4특성)과 맞지 않는다. |
| `sod` | 운영 점수 계약(한 행) 위반. 타입은 `pyod.models.sod.SOD` 하나이고 n>20이면 fit도 성공하지만, 한 행 호출은 `ValueError`(기본 `n_neighbors=20`이 `n_samples_fit=1`보다 작아야 함)로 실패한다(24×4·40×4에서 재현). |

| 상황 | 결과 `status` |
|---|---|
| PyOD 미설치 | `unavailable` |
| 모델 파일 없음·읽기 불가·손상(잘림 포함) | `unavailable` |
| 번들 `schema_version` 불일치·필수 키 누락·`threshold` 불일치 | `unavailable` |
| 번들의 `api_id`가 요청과 다름 | `unavailable` |
| 번들의 특징 이름·**순서**가 요청과 다름 | `unavailable` |
| 설정한 `detector_name`이 번들에 저장된 이름과 다름 | `unavailable` |
| `observed_window`에 숫자가 아닌 값·bool·NaN·inf | `error` (호출자 오류) |
| 탐지기 내부의 실제 버그(예외) | `error` |

점수가 임계값과 정확히 같으면 `anomalous`는 `false`다(`score > threshold`). 테스트는 `ap_eye/tests/test_ml_screening.py`와 합성 자료 `ap_eye/tests/data/ml_screening.json`이다. 이 합성 자료의 통과는 실환경 탐지율·오경보율이 아니다.

### 운영 대시보드 기본 ML 신호 (합성 자리표시자)

`ops/live_analysis.py`의 `evaluate_import()`는 규칙 엔진 결과(`payload['result']`)는 그대로 두고, 같은 5분 창에 대해 `iforest` ML 결과 전체(분석기 계약 딕셔너리)를 `payload['ml_result']`로 **추가** 저장한다. 규칙 판정·알림 의미는 바뀌지 않는다.

**규칙 신호와 별개로 활성인 신호다.** 출고 `rules.json`에는 미보정 규칙 `denied_multi_object_403`이 활성이므로 규칙 엔진도 값을 낸다. 이 ML 신호는 그와 별개로 이 가져오기 경로에서 값(score/anomalous)을 내는 자리표시자 screening 계산이다. 그렇다고 이 신호가 "검증된 기본 탐지"라는 뜻은 아니다.

- `ml_window_adapter.window_to_vector(window)`: 특징 순서는 `requests, distinct_ratio, median_gap_seconds, error_ratio`. 이 프로젝트의 `error_ratio`는 일반적인 오류율이 아니라 `aggregate_window`의 **403+404 비율**이다. `distinct_ratio`·`median_gap_seconds`·`error_ratio` 중 하나라도 `None`이면 0으로 대체하지 않고 벡터를 만들지 않아 `ml_result`는 `{"status": "insufficient_data"}`가 된다.
- `ml_default_bundle.py`: 모델 파일이 **없을 때만** 합성 기준 창으로 자리표시자 번들을 만든다(`AP_EYE_ML_DEFAULT_MODEL_PATH` 환경변수, 없으면 임시 디렉터리의 `ap-eye/ml/ops-default-iforest.joblib`; 이름은 그대로지만 새로 만드는 내용은 skops 바이트다). 이미 있는 파일은 내용과 상관없이 그대로 둔다.
- **이 번들은 합성 자리표시자 데이터로 파이프라인 연결 검증용일 뿐 실측 정상 트래픽이 아니다.** #174/#175의 실제 데이터 출처 결정은 보류 중이며 ATRDF 등 다운로드 데이터는 쓰지 않는다. 점수·임계값은 탐지 품질을 뜻하지 않는다.
- **자리표시자 `api_id` 동작:** 공용 번들은 `api_id="ops-default-window-screening"`으로 학습되었다. 분석기는 번들 `api_id`와 다른 입력을 `unavailable`로 거부하므로, `build_ml_result`는 점수 계산 직전에 입력의 `api_id`를 이 값으로 바꾼다. 저장되는 `ml_result.api_id`도 실제 API가 아닌 `ops-default-window-screening`으로 남아, 특정 API 전용 모델이 아니라 공용 자리표시자 모델로 채점되었음을 보여 준다. API별로 학습한 모델을 쓰게 되면 이 치환은 필요 없다.
- ML 경로의 어떤 실패(PyOD 미설치 등)도 `{"status": "error", ...}`로 기록될 뿐 가져오기 평가를 중단시키지 않는다. `pyod` 등 ML 의존성은 `ml_result` 계산 시점에만 지연 import 된다.
- **누락값 경계 (`None` ≠ `-1`):** 실제 집계기 `behavior_rules.aggregate_window`는 계산할 수 없는 값(빈 구간, 요청 1건의 `median_gap_seconds` 등)을 `None`으로 내며 `-1`은 내지 않는다. `ml_window_adapter.window_to_vector`는 `distinct_ratio`·`median_gap_seconds`·`error_ratio` 중 하나라도 `None`이면 `None`을 돌려주고, `build_ml_result`는 모델·DB에 접근하기 전에 `{"status": "insufficient_data"}`로 끝낸다. 공통 선별 모듈 `ap_eye/screening/features.py`(#172/#174)의 `MISSING = -1`·`present()`·`validate_window()`는 **별개 파이프라인**의 규약이며 이 어댑터에는 적용되지 않는다. PyOD 탐지기는 `present()`를 인식하지 못하므로 `-1`이 들어오면 실제 음수 측정값으로 점수가 매겨진다. **주의:** 어댑터는 `None`만 걸러내고 외부에서 직접 넘긴 `-1`을 방어적으로 거부하지는 **않는다**(현재 그런 호출자는 없음). 실제 집계기 출력이 `-1`을 내지 않음은 `test_ml_window_adapter.py`의 회귀 테스트가 확인한다.
- **특징 이름 차이:** 이 어댑터는 `requests`/`distinct_ratio`/`median_gap_seconds`/`error_ratio`(`error_ratio`는 403+404 비율)를 쓰며 #172/#174 공통 선별 특징 집합과 다르다. 이번 PR에서는 이름·차원을 바꾸지 않는다. #174 특징 계약이 확정된 뒤(현재 문서상으로는 AI 제안 권고일 뿐 확정된 구현 계약이 아니다) 통합 여부를 다시 검토한다.
- 테스트: `ap_eye/tests/test_ml_window_adapter.py`, `test_ml_default_bundle.py`, `test_live_analysis_ml.py`.

### 관리자 지정 이름 ML 모델 (업로드·활성화)

관리자는 웹 화면 **트래픽 규칙 → ML 모델 관리**(`/analyzers/ml-models`)에서 위 CLI로 만든 skops 파일을 이름과 함께 올려 여러 개 보관하고, 그중 하나를 활성화할 수 있다. API는 모두 관리자 전용이다(`GET/POST /api/analyzers/ml-models`, `POST .../{id}/activate`, `POST .../default`, `DELETE .../{id}`).

- **저장:** 새 테이블 없이 `ops_records`(`kind='ml_model'`)에 불변 행으로 보관한다. 이름은 표시용 원문(1~100자, 중복 허용)이며 파일명·경로로 쓰지 않는다. 메타데이터(탐지기·API 범위·특징 순서·학습 창 수·임계값)는 요청이 아니라 **검증된 번들에서** 읽는다. 목록·감사 이력에는 모델 바이트를 싣지 않는다. 다만 모델 바이트는 DB에 들어 있으므로 **DB 백업에는 모델 파일이 포함된다.**
- **크기 제한:** 원본 6,000,000바이트(base64 전송은 약 8MB; 이 경로만 HTTP 본문 한도가 9MB이고 다른 POST는 기존 3MB). ZIP 항목 4096개·압축 해제 합계 64MB·schema 항목 8MB. 초과·잘못된 base64·허용 목록 밖 타입·스키마 불일치는 저장 전에 400, ML 의존성(skops/pyod) 미설치는 503이다.
- **활성화:** 환경(관측/시험 출처)마다 활성 모델 포인터가 하나 있다. 활성화 때 저장된 바이트를 다시 검증하고 특징 목록이 실시간 창 특징(`requests, distinct_ratio, median_gap_seconds, error_ratio`)과 같아야 한다(다르면 400). 활성 모델은 삭제할 수 없고(409), 활성화·기본값 전환·삭제는 한 트랜잭션에서 감사 이력과 함께 기록된다. 다른 관리자가 먼저 바꿨다면 `active_revision` 불일치로 409다.
- **적용 시점:** **다음** 평가(가져오기·자동 수집)부터만 쓰인다. 과거 `ml_result`와 규칙 결과·규칙 revision은 바뀌지 않는다. 활성 모델이 가리키는 모델이 사라졌거나 손상됐다면 합성 모델로 몰래 바꾸지 않고 `ml_result.status=error`로 남긴다.
- **API 범위:** 번들 `api_id`가 `ops-default-window-screening`이면 공용 모델로 모든 창에 적용된다(기존 치환 동작). 실제 API ID로 학습한 모델은 그 API의 창에서만 점수를 내고 다른 API 창은 `unavailable`이다.
- **출처 표시:** 업로드 모델의 결과 `detail`에 `model_id`, `model_name`, `model_source='uploaded'`, `bundle_sha256`이 추가된다. 임계값은 여전히 미검증이며 BOLA 판정이 아니다. 업로드 모델의 학습 데이터 출처는 시스템이 보증하지 않는다.
- **기본 경로 보존:** 활성 모델이 한 번도 없거나 `기본 모델로 되돌리기`를 한 상태에서는 위 ‘합성 자리표시자’ 경로(`AP_EYE_ML_DEFAULT_MODEL_PATH`·없을 때만 생성·기존 파일 비변경)가 이전과 똑같이 동작한다. 업로드·활성화가 이 파일을 만들거나 바꾸지 않는다. 직접 `model_path`를 넘기는 호출은 DB 활성 모델보다 우선한다.

#### 기존 pickle/joblib 파일의 이전 (중요 · 의도된 보안 변경)

파일 형식이 pickle/joblib에서 skops로 바뀌었다. **기존 pickle 번들은 더 이상 읽히지 않는다**(pickle 역직렬화를 완전히 없앤 대가이며, 두 가지를 동시에 만족할 수는 없다). 그래서 ‘무중단 아티팩트 호환’을 주장하지 않는다.

1. 새 설치: 파일이 없으면 기존 `ensure_default_bundle`이 같은 경로에 skops 바이트를 만든다. 환경변수 경로에 이미 skops 파일이 있으면 그대로 쓴다.
2. 기존 설치: 배포 전에 원본의 신뢰된 학습 데이터로 새 CLI를 실행해 **별도 경로**에 새 skops 파일을 만들고 확인한 뒤, 운영자가 기존 경로를 교체하거나 `AP_EYE_ML_DEFAULT_MODEL_PATH`를 새 경로로 바꾼다. 서비스는 기존 파일을 자동으로 삭제·덮어쓰지 않는다(`--output`/`--force` 정책 동일). 읽을 수 없는 구형 파일은 `unavailable`/`error`로 기록되며 평가는 계속된다.
3. 합성 기본 번들의 구형 pickle은 백업 후 삭제해 다시 만들게 하거나, 미리 만든 새 파일로 교체한다.
4. 학습 데이터가 없는 신뢰된 pickle은 배포 밖의 격리된 신뢰 환경에서 운영자가 승인한 경우에만 변환한다. 웹 API나 일반 `load_bundle`에는 구형 pickle 지원을 추가하지 않는다.

테스트: `ap_eye/tests/test_ml_bundle_security.py`(코덱·허용 목록·제한), `test_ops_ml_models.py`(저장·API·권한·범위·감사), `test_live_analysis_ml.py`(활성 모델 연결과 기본 경로 회귀).

## 후보 규칙: 경로·쿼리 객체 ID 충돌 `path_query_object_conflict` (기본 꺼짐, 출고 기본값에 없음)

[Cloudflare API Shield의 BOLA 취약점 탐지](https://developers.cloudflare.com/api-shield/security/bola-vulnerability-detection/)에서 착안했다. 같은 객체 식별자가 경로 변수(예상 위치)와 **같은 이름의 쿼리 파라미터**(예상 밖 위치)에 **서로 다른 값**으로 나타나고 응답이 400 미만인 요청을 센다. 일부 앱은 같은 이름의 쿼리가 경로 ID를 정상적으로 덮어쓰므로 **자동으로 켜지 않는다**. 이 신호는 트래픽 근거일 뿐 BOLA 판정이 아니다. 403·404 규칙(`denied_multi_object_403`)은 바뀌지 않았고 이 후보는 403·404를 독립 규칙으로 다루지 않는다(응답 400 이상은 집계하지 않는다).

켜는 방법(둘 다 필요하다)
1. **적용 경로 지정** — `analyzers/path_query_routes.json`(또는 환경변수 `AP_EYE_PATH_QUERY_ROUTES`가 가리키는 파일)에 경로를 명시한다. 기본값은 빈 목록이다.
   `{"version": 1, "routes": [{"api_id": "GET /users/{userId}", "param": "userId"}]}`
   `api_id`는 명세(OpenAPI) 템플릿 `METHOD /경로`와 정확히 같아야 하고, `param`은 그 템플릿의 변수 이름 **하나**와 대소문자까지 같아야 한다. 일반 이름 `id`, 같은 이름의 변수가 둘 이상, 조각 일부만 변수인 경우(`{name}.json`), 중복·알 수 없는 키는 거부한다. 파일이 잘못되면 경고 로그만 남기고 후보 전체를 끈다(수집은 멈추지 않는다). 파일을 바꾸면 이후 반영하는 로그부터 적용된다.
2. **규칙 켜기** — `analyzers/candidates/path_query_object_conflict.rules.json`은 출고 기본값에 변수 `path_query_conflict_requests`와 꺼진 규칙 하나만 더한 전체 설정이다. `/analyzers/backups`의 "내 파일에서 불러오기"로 불러온 뒤 규칙을 켜고 "규칙 적용"을 확인한다(규칙 편집 화면은 이벤트 변수를 새로 만들지 않으므로 이 파일을 쓴다). 임계값 1은 보정되지 않은 값이다.

저장·판정 방식
- 원문 경로·쿼리 값은 저장하지 않는다. 수집 단계(`collector_events`, `normalize_events`)가 원문을 잠깐 비교한 뒤 버리고, 지정한 경로의 이벤트에만 파생 플래그 `path_query_conflict`를 붙인다: **1** 충돌, **0** 충돌 없음(응답 400 이상 포함), **−1** 판단 불가. 지정하지 않은 경로에는 키 자체가 없다(해당 없음). 분석기 입력·결과에는 개수만 남는다.
- −1: 쿼리가 수집되지 않음(`query` 키 없음 — 빈 문자열은 "쿼리 없음"), 상태 코드 없음·범위 밖, 같은 키 반복(값이 일부만 다르거나 읽을 수 없음; 전부 다르면 충돌), 값이 비어 있거나 `userId`만 있음, 잘못된 퍼센트 인코딩·UTF-8, 이름이 디코딩되지 않는 쌍, `;` 구분자로 이름이 가려질 수 있음, 게이트웨이가 가린 값(`***`, `hmac:…`), 숫자 표기가 달라 같은 값인지 알 수 없음(`007`/`7`, `7e0`, `0x7`, 부호·소수점·공백·전각 숫자·이중 인코딩), 대소문자만 다른 토큰(UUID), 경로 조각을 맞출 수 없음.
- 켠 규칙이 −1을 하나라도 보고 충돌을 하나도 못 찾으면 그 구간은 `insufficient_data`(정상 확정 아님)이고, 충돌이 하나라도 있으면 −1이 가리지 못한다. 규칙을 켜지 않았거나 변수가 없으면 구간을 보류시키지 않는다.
- **현재 지정 경로가 기준이다(재평가·재생 포함).** 평가는 그 시점의 지정 경로 표(검증된 `{api_id: param}`)를 한 번 읽어 구간 전체에 쓴다(`aggregate_window`/`evaluate_events`/`run_replay`의 `path_query_routes`로 직접 넘길 수도 있다). 지정된 경로의 이벤트에 플래그 키가 없으면(지정 전에 저장된 배치) **−1(판단 불가)** 로 본다 — 켠 규칙은 충돌이 없으면 `insufficient_data`이며 "정상"이 아니다. 지정되지 않은(또는 지정이 해제된) 경로는 저장된 플래그(1·0·−1)를 **무시**하고 해당 없음으로 본다. 경로를 새로 지정한 뒤 옛 배치를 정상 확정하려면 그 로그를 다시 반영(재수집)해야 한다.
- 경로 끝 `/`는 정규화하지 않는다. `api_id`와 요청 경로의 조각 수가 다르면(예: 끝 슬래시) −1이다(거짓 충돌·거짓 정상 대신 판단 불가).
- 게이트웨이 로그에 `query` 키가 없으면 `has_query`(보안 특징)도 이제 `false`가 아니라 `null`(미수집)이다. 빈 문자열은 `false`(쿼리 없음)다. 이전 저장분은 `false`일 수 있어 두 값을 같은 뜻으로 비교하지 않는다.
- 후속 로그 재반영 시 경로 지정 여부만 바뀐 같은 요청은 손실 증거로 보지 않는다(지정·해제 모두).
