# vulnshop request-level BOLA 탐지 모델 (v1)

여기는 #214 단건(request-level) BOLA ML 탐지 모델의 데이터/학습 코드다. 모델 파일 자체(`.skops`)는
런타임 데이터라 어떤 서비스에도 자동으로 적용되지 않는다 — 이 폴더는 "어떤 데이터로, 어떤 코드로
학습했는지"를 재현 가능하게 남겨두는 용도다. 자동으로 활성 모델 대신 쓰이게 하는 폴백은 **의도적으로
넣지 않았다**(아래 "왜 자동 폴백이 없나" 참고).

## 뭐가 들어있나

```
ownership.json          — 이 모델이 쓰는 소유권 추출 규칙(GET /api/users/{id} 응답 -> /user/id)
raw/
  training_access.jsonl     — 학습용 게이트웨이 로그 (ap-eye.request-evidence/1, ES 적재 가능한 형식)
  calibration_access.jsonl  — threshold 보정용 로그 (공격+정상 섞임)
  heldout_access.jsonl      — 독립 held-out 검증용 로그 (threshold 보정에 전혀 안 쓰임)
labels/
  calibration_labels.jsonl  — calibration_access.jsonl의 ground truth(confirmed_bola/confirmed_self_read)
  heldout_labels.jsonl      — heldout_access.jsonl의 ground truth
train_default_bundle.py — 위 데이터로 모델을 재학습+threshold 보정+held-out 검증까지 재현하는 스크립트
model/
  vulnshop-b1-request-v2-final.skops — 위 스크립트를 실행해서 나온 결과물(커밋돼 있음)
```

라벨(`confirmed_bola`/`confirmed_self_read`)은 `labels/`에만 있고 `raw/` 로그에는 전혀 없다. 모델
입력에는 `raw/`의 로그에서 뽑아낸 피처만 들어가고, 라벨은 평가(어느 요청이 맞았는지 세는 용도)에만 쓴다.

## 어떻게 재현하나

```bash
cd src
docker compose up -d postgres --wait   # normalize_events()가 API 경로 정규화에 DB 연결을 씀
python -m ap_eye.analyzers.ml_assets.vulnshop_request_bola_v1.train_default_bundle
```

`random_state=42`로 고정해뒀다. 실행하면 이 순서로 출력된다: 학습 projection 계산 → IsolationForest
학습 → calibration 로그로 threshold 그리드 서치 → held-out 로그로 독립 검증 → 최종 번들 저장.

## 실제로 돌려서 나온 결과 (이 폴더 데이터 그대로, random_state=42)

| | 값 |
|---|---|
| 학습 샘플 | 12,037건 (vulnshop 5개 합성 액터 자기조회 + 실제 인증 교차조회 30건 + 스모크 테스트 자기조회 일부) |
| threshold | 0.031 |
| threshold_source | `calibration-quantile/fp=0.0417/n=1320` |
| 독립 held-out recall | **100%** (1,532건 공격 전부 탐지) |
| 독립 held-out FPR | **3.33%** (1,320건 정상 중 44건 오탐) |

이 수치는 원래 실험(`random_state` 미고정, threshold=0.067, FPR 2.5%)과 똑같지는 않다 — 시드를
고정하고, 학습 로그에 섞여 있던 스모크 테스트 자기조회까지 포함했기 때문이다. 방법론은 동일하고,
**이 리포지토리의 데이터+코드로 실제로 재현해서 나온 숫자**라는 게 핵심이다. 더 자세한 배경(피처
정의, 왜 윈도우 방식을 버렸는지, 한계)은 [`docs/214-request-ml-benchmark.md`](../../../../../docs/214-request-ml-benchmark.md) 참고.

## 왜 자동 폴백이 없나

`live_analysis.py`의 `build_request_ml_result()`는 "활성 모델이 없으면 request-level ML은
`unavailable`"이라고 **의도적으로** 문서화돼 있다(window 모드처럼 placeholder로 자동 대체하지
않음). 이 폴더를 추가하면서 그 설계를 덮어쓰진 않았다 — 자동 폴백을 넣을지는 별도 결정이 필요하다.

## 중요한 한계 (과장 방지용, 전체 목록은 benchmark 문서에)

- vulnshop 데모 앱의 `GET /api/users/{id}` 단 하나의 API에서만 검증됨. 다른 앱/API에는 안 맞음
  (api_id가 안 맞으면 자동으로 `unavailable`이 돼서, 엉뚱한 API에 몰래 적용되는 일은 없음)
- `owner_is_other` 피처가 소유권 규칙과 거의 동형이라, "독립적인 행동 이상탐지"로 과장하면 안 됨
- 공격 패턴(random_pair/burst/id_enumeration/spaced)은 전부 합성 트래픽, 실제 공격자 행동과 다를 수 있음
