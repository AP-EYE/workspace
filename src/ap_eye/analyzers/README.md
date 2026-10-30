# 행동 규칙 시제품 (#76)

정규화된 HTTP 이벤트가 들어오면 `pipeline.analyze_behavior`의 기본 분석기 `baseline-rules`가 같은 `api_id`·`actor`·시간 구간을 묶어 **트래픽 이상 징후**를 표시한다. **BOLA 인가 판정이 아니다.** 기존 합성 데모의 벡터 입력과 `baseline-1nn`은 호환을 위해 그대로 유지한다. 실트래픽 수집·운영 대시보드·정확도 평가는 후속 작업이다.

## 입력·구간

- 이벤트 필수 키: `timestamp`(시간대 있는 ISO 8601), `api_id`(메서드 + 템플릿 경로), `actor`(안정적인 가명 사용자 식별자), `status`(HTTP 코드), `record_id`(조회 객체 식별자; 없으면 `null`). 쿠키·토큰·응답 전문은 넣지 않는다.
- `aggregate_window(events, api_id, actor, start, duration_seconds=300)`는 `[start, start + duration)`에 속한 이벤트만 집계한다. 요청 수, 서로 다른 객체 수, 서로 다른 객체 수/요청 수, 요청 간격의 중앙값(초), 403·404 비율을 계산한다. ID 자체는 결과에 남기지 않는다. `actor`가 없으면 무작위로 전체 사용자를 합치지 않고 오류로 처리한다.
- 기본 예시는 5분짜리 겹치지 않는 구간 8개로 정상 기준을 만들고 **이후 구간**을 판단한다. 실제 운영에서 구간 크기·최소 정상량은 환경별 검증이 필요하다. 정상 기준의 구간이 겹치거나 관측 구간 이후에 오면 거부한다.

## 규칙과 상태

`rules.json`에서 구간 길이, 최소 정상 구간 수, **요청 이벤트 필드의 집계 변수**, 파생 지표 계산식, 지표별 분위수, 규칙 조건을 정의한다. `rule_config.py`가 허용된 필드·연산·식 크기를 검증하며 임의 Python/`eval`은 실행하지 않는다. `calibrate`는 **이전 정상 구간에서만** 설정된 분위수의 경험적 경계를 최근접 순위로 구하고, 같은 설정의 스냅샷으로 관측 구간을 평가한다. 기본값 8개로 구한 95백분위는 사실상 최댓값이므로 운영 임계치로 신뢰할 수 없다.

새 이름의 규칙도 JSON의 `rules`에 추가할 수 있다. 예를 들어 기존 지표로 요청 급증과 거부 응답 증가를 묶으려면 다음 항목을 추가한다. 별도 Python 규칙 작성은 필요 없다. 새 기준 이름/분위수는 `limits`에 같은 형식으로 추가할 수 있다.

```json
"fast_denied": {
  "enabled": true, "alert": true,
  "all": [
    {"metric": "requests", "op": "gt", "limit": "requests_high"},
    {"metric": "error_ratio", "op": "gt", "limit": "error_ratio_high"}
  ]
}
```

기본 재료는 `requests`, `distinct_ids`, `distinct_ratio`, `median_gap_seconds`, `error_ratio`다. 정규화 이벤트의 **현재 허용 필드 전체**(`timestamp`, `api_id`, `actor`, `record_id`, `status`)도 `event_variables`에서 숫자형 구간 변수로 집계할 수 있다. 허용 집계는 `count`, `distinct`, `count_if`(필드 값 비교), 숫자 필드의 `sum`/`avg`/`min`/`max`, 시간 필드의 `span_seconds`다. 예를 들면:

```json
"event_variables": {
  "not_found_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404},
  "elapsed_seconds": {"aggregate": "span_seconds", "field": "timestamp"}
}
```

집계 변수와 기존 지표를 `derived_metrics`에서 사칙연산으로 조합하고 `limits`·`rules`에서 참조하면 **Python 코드 수정 없이** 새 계산 지표를 규칙에 쓸 수 있다.

```json
"derived_metrics": {
  "requests_per_object": {
    "op": "div",
    "args": [{"metric": "requests"}, {"metric": "distinct_ids"}]
  }
},
"limits": {
  "requests_per_object_high": {"metric": "requests_per_object", "quantile": 0.95}
},
"rules": {
  "repeat_load": {
    "enabled": true, "alert": true,
    "all": [{"metric": "requests_per_object", "op": "gt", "limit": "requests_per_object_high"}]
  }
}
```

위 코드는 **각 섹션에 추가할 항목을 보인 예시**다. 전체 `rules.json`의 기존 설정을 지우지 말고 해당 항목만 합친다. 식은 `add`/`sub`/`mul`/`div`의 두 피연산자, `{"metric": "..."}`, `{"const": 2}`를 중첩해서 쓰며 파생 지표를 다른 식에서 참조할 수도 있다. 순환 참조·미등록 지표·과도한 중첩은 거부한다. 실제로 평가한 식이 0으로 나누거나 유한하지 않은 값을 내면 정상 판정으로 바꾸지 않고 `insufficient_data`/`insufficient_baseline`으로 유보한다. **로그에서 새로운 원시 값을 추출하는 집계 방식**이나 새로운 연산자는 Python 코드가 필요하다. 설정을 매 평가 때 다시 읽으므로 변경 권한·검증·배포/되돌리기는 운영 관리 계층에서 제공해야 한다.

새 룰은 예전의 `all` 조건 대신 `when`에 수식끼리의 비교(`gt`/`gte`/`lt`/`lte`/`eq`/`ne`)와 `and`/`or`/`not`을 중첩할 수 있다. 다음은 404 비율 20% 이상이고 요청이 30초 안에 몰린 구간에 알리는 규칙 예시다.

```json
"many_404_fast": {
  "enabled": true, "alert": true,
  "when": {"op": "and", "args": [
    {"op": "gte", "args": [
      {"op": "div", "args": [{"metric": "not_found_count"}, {"metric": "requests"}]},
      {"const": 0.2}]},
    {"op": "lt", "args": [{"metric": "elapsed_seconds"}, {"const": 30}]}
  ]}
}
```

요청 한 건의 문자열 필드를 수식에 직접 넣지 않고 같은 API·사용자·구간에서 **집계한 숫자**만 계산한다. 그래서 해당 구간에서 `actor`·`api_id`의 서로 다른 값 수는 대개 1이다. 원시 객체 ID·토큰·헤더·본문은 알림 근거에 넣지 않고, 정규화된 5개 필드 이외의 입력은 거부한다. 나중에 수집기가 새 필드를 안전하게 정규화한다면 코드의 필드 허용 목록과 형식 검증도 함께 확장해야 한다. `record_id`의 `distinct`·특정 ID 또는 `null`이 **아닌 값**을 세는 `count_if`를 쓰는 룰은 파생 지표를 거쳐 참조하더라도 ID가 빠진 구간을 정상으로 판정하지 않는다. 단, `record_id == null`의 `count_if`는 누락 자체를 세므로 허용한다. `when`의 `and`/`or`는 결과가 정해진 뒤의 분기를 계산하지 않으며, 앞선 분기가 자료 부족이어도 나중 분기에서 결론이 정해지면 그 결론을 사용한다. 어떤 분기도 결론을 정하지 못하면 유보한다. 정상 기준 보정은 참조할 가능성이 있는 ID 지표의 완전성을 먼저 요구하므로 관측 구간의 단락 평가보다 보수적이다. 기존 `all` 룰은 모든 조건의 지표를 요구해 기본 규칙의 보수적 유보 동작을 유지한다.

| 신호 | 조건 | 용도 |
|---|---|---|
| `many_objects` | `distinct_ids`와 `distinct_ratio` 모두 정상 95백분위 초과 | 기본 **주 알림** (`alert=true`) |
| `burst` | 요청 수가 정상 95백분위 초과 **및** 요청 간격 중앙값이 정상 5백분위 미만 | 기본 보조 근거, 단독 알림 아님 |
| `denials` | 서로 다른 객체 수와 403·404 비율이 각각 정상 95백분위 초과 | 기본 보조 근거, 단독 알림 아님 |

`signals`는 각 신호의 관측값·정상 한계·발동 여부를 반환한다. 정상 구간이 설정된 최소값보다 적으면 `insufficient_baseline`, 활성 규칙이 요구하는 지표를 계산할 수 없으면 `insufficient_data`, 주 알림 규칙이 모두 꺼졌으면 `disabled`를 반환하며 모두 `alert=null`이다. 이는 정상 판정(`alert=false`)과 다르다. 응답이 200인 취약 조회는 403·404 신호 없이도 일어날 수 있다. 한 계정이 적은 수의 남의 객체를 조용히 조회하면 이 규칙은 놓칠 수 있으며, 정상 일괄 조회는 알림을 일으킬 수 있다. **객체 접근 권한은 `ap_eye/verdict/`의 별도 진단 경로에서 확인한다.**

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

기본 합성 재생(서로 다른 사용자 혼재): 정상 기준 8구간(각 5요청) → 다수 객체 조회 1구간(20요청·20개 ID, 403/404 5건)은 `many_objects=true`, `burst=true`, `denials=true`, `alert=true`; 별도 정상 대조 1구간(5요청·2개 ID)은 `alert=false`였다. **이 두 사례에 한정하면** 이상 사례 미탐 0/1·정상 사례 오경보 0/1이다. 사례를 규칙 검증용으로 구성한 것이므로 통계적 성능 추정이나 운영 성능이 아니다. 정상 대량 조회의 오경보, 저속·소수 객체 권한 위반의 미탐은 아직 측정되지 않았다.

## 플랫폼 연결

수집·마스킹된 이벤트를 `build_event_input(events, api_id=..., actor=..., normal_starts=..., observed_start=...)`로 묶어 `pipeline.analyze_behavior(input)`에 넘기면 `DEFAULT_ANALYZER`가 `rules.json`을 읽고 결과 계약의 `status`·`score`·`anomalous`·`detail.signals`를 반환한다. `score`는 주 알림 여부를 뜻하는 0/1이지 1-NN 거리 점수가 아니다. 정상 구간 부족·객체 ID 누락은 `unavailable`/`anomalous=null`로 남겨 정상으로 오해하지 않는다. 원시 객체 ID는 근거 결과에 포함하지 않는다.

`normal_starts`는 수집/저장 경로에서 이미 정상으로 분류되고 관측 시점보다 이전인 구간이어야 한다. 이 코드는 정상 구간의 신뢰성을 자동 확인하거나 수집기를 구현하지 않는다. `pipeline.run()`의 로컬 능동 검사·보고서는 여전히 데모 경로이므로 이벤트 입력으로 자동 실행하지 않는다. 기존 1-NN 및 벡터 기반 조직 ML 분석기는 `http-events-v1` 입력을 바로 소비할 수 없으며, 조직 ML 연결 시 공통 특징 변환 어댑터가 필요하다. 관리자 웹 설정·이력/권한도 아직 없다.
