# 평가: 비교 결과와 정답 부재 처리

평가 코드는 `src/ap_eye/research/api_corpus/evaluate.py`의 `evaluate_request_rule()`이며, `rules.frozen.json`의 `path_dotdot_segment` 조건을 각 자료의 `events.jsonl`에 적용해 `labels.jsonl`의 `original_label`/`Attack_Tag` 비교 가능 여부에 따라 결과를 분류한다. 외부 보안 스캐너나 실제 트래픽 재생으로 측정한 탐지 성능이 아니라 **이미 저장된 요청별 정답과의 오프라인 일치 비교**다.

## ATRDF-1 train (같은 생성기, 발견용 자료)

```
tp=270 fn=0 fp_normal=0 fp_other_attack=0 tn=4012 unevaluable=0
precision=1.0 recall=1.0  rows=4282
assessment: request_label_comparison_not_external_detection
```

Directory Traversal으로 태깅된 270건 전부와 `..` 세그먼트 존재가 정확히 일치했다. 이는 **발견 자료 안에서의 완전 일치**이며, 같은 생성기가 태깅 규칙과 유사한 패턴으로 트래픽을 만들었을 가능성을 배제하지 못한다.

## ATRDF-1 val (독립 평가 시도, 실패)

```
tp=0 fn=0 fp_normal=0 fp_other_attack=0 tn=0 unevaluable=0
unlabelled_alerts=48 unlabelled_no_alerts=707  rows=755
precision=None recall=None
assessment: unlabelled_only_alert_counts_not_detection_performance
```

val 파일에 `Attack_Tag` 키 자체가 없다. 48건의 `..` 후보 발화는 TP도 FP도 아닌 **"정답을 모른다"**로만 기록한다. precision/recall을 계산하지 않았고 보고서에서도 숫자를 만들지 않는다.

## FUR-API (정상/이상만 있음, 공격 유형 없음)

FUR의 `type`은 normal/anomaly 2값뿐이라 traversal 같은 세부 유형과 매칭할 수 없다. 이번 `path_dotdot_segment` 규칙은 FUR에 적용하지 않았다 — 적용해도 "이상이면 맞다"는 식의 느슨한 매칭이 되어 근거 있는 평가가 아니기 때문이다. FUR은 요청량/상태코드 급증 계열 신호의 후보 탐색 자료로만 남겨두고 이번 라운드에서 규칙을 만들지 않았다.

## RESTCov Petstore (정답 없음, 명세 적합성만)

공격 라벨이 전혀 없어 TP/FP 계산 대상이 아니다. 명세-미매핑 1건(404)은 "명세에 없는 요청"일 수도 "클라이언트 오류"일 수도 있어 BOLA나 API9 확정 사례로 쓰지 않는다. 관찰: Swagger 20개 연산 중 139개 요청이 138개는 매핑, 1개는 미매핑. 표본이 1건이라 비율 주장도 하지 않는다.

## 상태코드 무관 신호: research_url_signature_candidate_v1 (`evaluate_binary_feature`)

#168 리뷰 "200인데 잡을 수 있는 규칙 없을까"에 답하려고 만든 두 번째 후보다. 경로+쿼리의 공격 토큰 매칭이며 §05에 전체 평가·공격유형별 catch rate가 있다. 요약:

```
FUR 전체(21,171행):      tp=64  fp=0  fn=146  tn=20961  precision=1.0  recall=0.305
ATRDF-1 train(4,282행):  tp=358 fp=0  fn=1906 tn=2018   precision=1.0  recall=0.158
  (Directory Traversal 100%, RCE 33%, SQLi/Cookie Injection/LOG4J/Log Forging 0%)
ATRDF-1 val:             unlabelled_alerts=66  unlabelled_no_alerts=689  (정답 없음)
```

두 서로 다른 생성기(FUR·ATRDF) train에서 **오탐 0건**은 고무적이지만, 둘 다 발견용 자료이고 블라인드 독립 평가는 여전히 없다. 또한 이 신호가 못 잡는 공격(쿠키·헤더·본문에 페이로드가 있는 유형)이 많아 "상태코드 200 공격을 다 잡는다"는 뜻은 아니다. 상세는 §05 `research_url_signature_candidate_v1`.

## 기존 3개 운영 규칙과의 비교

기존 API9(명세 미등록 경로)/API4(요청 급증)/API2(401/403 급증)는 이 보고서의 어떤 신규 신호도 대체하거나 강화하지 않는다. 비교하자면:
- RESTCov의 "미매핑 1건"은 API9과 같은 **종류**의 신호(명세 대조)이지만 표본 1건으로 임계값 조정 근거가 못 된다.
- ATRDF의 `path_dotdot_segment`/`url_signature_candidate`는 기존 3규칙에 없는 **새 신호 종류**(요청 내용 패턴)이지만 독립 정답이 없어 채택하지 않는다. 특히 API2(401/403)가 놓치는 상태코드 200 공격의 일부(트래버설류)를 보완할 잠재력이 있으나 아직 증명되지 않았다.
- FUR의 요청량/상태코드는 API4/API2와 같은 종류지만 세부 공격 유형이 없어 임계값 조정에 쓰지 않는다.

## 결론

이번 라운드에서 운영 배포 가능한 새 규칙은 없다. `path_dotdot_segment`와 `url_signature_candidate` 모두 각 frozen 파일에 **NOT ADOPTED**로 동결해 재탐색 때 같은 실패를 반복하지 않도록 기록한다.
