# 다중 탐지기 request-level BOLA 벤치마크 (#289 데이터)

이 문서는 ops 대시보드의 다중 모델 업로드/활성화 기능에 올릴 수 있는 request-level BOLA 탐지 모델들을, 양유상이 올린 합성 데이터(`docs/dataset/issue289-development-v1`)로 학습·평가한 결과다. 학습/평가 코드와 번들은 `src/ap_eye/analyzers/ml_assets/request_bola_multimodel_v1/`에 있고, `metrics.json`에 모든 탐지기의 수치가 그대로 들어 있다.

핵심 결론부터: **이 합성 데이터에서는 `owner_is_other`(응답 소유자 ≠ 로그인한 요청자) 규칙 한 줄이 recall 100% · 오탐 0건으로 모든 ML 모델을 이긴다.** 이 PR은 "ML이 더 낫다"를 주장하는 게 아니라, 다중 모델을 올리고 고를 수 있는 인프라와 정직한 비교 기록을 남기는 것이다. ML의 실제 가치 검증은 소유자 미상 공격이 섞인 ARTEX 실데이터로 넘어가야 한다.

## 데이터

| split | 요청 수 | 공격 | 용도 |
|---|---|---|---|
| train | 5,329\* | 0 | 비지도 학습(정상 트래픽) |
| calibration | 1,066\* | 0 | 임계값 분위수 계산(정상 전용) |
| development | 1,792\* (라벨·채점가능 206 공격 / 1,517 정상) | 206 | 평가 |

\* `GET /api/users/{id}`(app `vulnshop`) 한 API 기준. 데이터셋 전체는 네 앱에 걸쳐 명명된 API 10개(+앱별 `OTHER_CONFIG_UNMAPPED` 버킷 4개)·74,621 요청이고 이미 리포에 커밋돼 있어, 이 PR은 데이터를 다시 넣지 않고 참조만 한다.

**중요: 공격은 development에만 있다.** train/calibration은 전부 정상이다. 그래서 "공격 100% 탐지"가 되도록 임계값을 맞출 때, 그 operating point를 development(평가셋) 자체에서 고를 수밖에 없다. 이건 held-out 운영 검증이 아니라 평가셋에 대한 operating-point 누수다. 그래서 모든 번들은 `threshold_validated = False`로 표시한다.

## 방법

- 피처: 프로덕션과 동일한 16차원(`ml_request_adapter.ESTIMATOR_FEATURES` — 수치 8 + 결측 플래그 8). API 하나(`GET /api/users/{id}`)에 대해 학습.
- 임계값: 프로덕션 경로(`train_request_bundle_with_report(..., split_manifest=..., calibration_fp_budget=b)`)로만 설정한다. 임계값 = 정상 calibration 점수의 `(1 − b)` 분위수 → `threshold_source="calibration-quantile/fp=<b>/n=1066"`. 손으로 쓴 숫자가 아니라 실제 분위수다. 다만 어느 `b`가 development 공격을 전부 잡는지는 development 라벨을 보고 골랐으므로, 임계값 "값"은 정직하지만 operating point 선택은 누수다(위 참고).
- 평가: 대시보드는 요청을 **1건씩** 서빙한다. 그래서 development의 각 요청을 **단독(batch-of-1)으로 채점**해 임계값과 비교한 recall/FPR이 진짜 서빙 수치다. 배치로 한 번에 채점한 값은 진단용으로만 둔다.

## 결과 (development, 요청 1건씩 채점)

| 탐지기 | recall | 서빙 FPR | batch-불변 | 신뢰성 | 100% 도달 | 선택가능(배포) |
|---|---|---|---|---|---|---|
| **cblof** | 1.00 | **20.7%** | ✅ | ✅ | ✅ | **✅ 배포** |
| **ocsvm** | 1.00 | **41.7%** | ✅ | ✅ | ✅ | **✅ 배포** |
| ecod | 1.00 | 22.0% | ❌ | ✅ | ✅ | ❌ |
| copod | 1.00 | 22.1% | ❌ | ✅ | ✅ | ❌ |
| gmm | 1.00 | 6.1% | ✅ | ❌ | ✅ | ❌ |
| iforest | 3.9% | 11.3% | ✅ | ✅ | ❌ | ❌ |
| hbos | 0% | 0% | ✅ | ✅ | ❌ | ❌ |
| mcd | 0% | 0% | ✅ | ❌ | ❌ | ❌ |
| pca | — fit 실패 — | | | | | ❌ |
| **`owner_is_other==1` 규칙** | **1.00** | **0.0%** | — | — | — | (기준선) |

**배포되는 번들은 cblof, ocsvm 두 개뿐이다.** 네 조건(로드 가능 + 요청 단건 recall 100% + batch-불변 + 수치 신뢰)을 전부 만족하는 탐지기가 이 둘뿐이기 때문이다. 나머지는 아래 사유로 제외했고, 번들도 디스크에 남기지 않는다(관리자가 실수로 활성화하지 못하게). 모든 탐지기의 수치는 `metrics.json`에 남아 있다.

### 제외 사유

- **ecod / copod (batch 의존)**: pyod의 ECOD/COPOD는 `decision_function`이 입력 배치의 ECDF를 기준으로 점수를 매기는 transductive 방식이다. 요청을 1건씩 서빙하면 점수가 배치로 채점할 때와 달라져, 배치로 보정한 임계값이 단건 서빙에 전이되지 않는다. 실제로 배치에선 FPR이 8~12%로 좋아 보이지만 단건 서빙에선 22%로 튄다. 그래서 운영 서빙에 부적합.
- **gmm / mcd (수치 불안정)**: 학습 split에서 `owner_is_other` 값 열이 상수(정상·미상 모두 0으로 임퓨트)라 공분산이 정규화 바닥값에 붙어 near-singular가 된다. 점수가 수치 아티팩트라 신뢰할 수 없다. gmm이 FPR 6.1%로 가장 좋아 보여도 이 이유로 뺀다.
- **iforest / hbos**: 유효한 fp 예산(b<1)으로는 공격 100%에 도달하지 못한다. IForest는 학습 시 관측된 값 범위 안에서만 분할하는데, `owner_is_other` 값 열이 상수라 그 피처에 트리를 아예 치지 않는다(범위 밖 값 무시). 그래서 가장 변별력 있는 신호를 못 쓴다.
- **pca**: 16개 열 중 다수가 이 단일 API 구간에서 상수(분산 0)라, PCA 내부 표준화에서 비유한 점수가 나와 학습 자체가 실패한다.

## 한계와 주의 (과장 금지)

1. **규칙이 모든 ML을 이긴다.** `owner_is_other`는 "응답 소유자 ≠ 로그인 요청자"라는 BOLA 인가 규칙을 피처로 바꾼 것과 사실상 동형이다. 이 데이터의 공격 206건은 전부 `owner_is_other=1`이고 소유자 미상(-1) 공격은 0건이라, 규칙 한 줄이 recall 100% · 오탐 0건이다. 배포하는 cblof(20.7%)·ocsvm(41.7%)은 같은 100% recall을 훨씬 많은 오탐으로 달성하는, 규칙보다 나쁜 모델이다.
2. **operating-point 누수.** 위 수치는 임계값을 development에서 100% recall이 되도록 고른 결과다. held-out 운영 검증이 아니므로 실트래픽 FPR은 이와 다를 수 있다. 번들은 `threshold_validated=False`.
3. **합성 데이터.** vulnshop `GET /api/users/{id}` 단일 API에서만 측정됐다. 다른 앱/API·실트래픽 일반화는 보장되지 않는다. 공격 표본이 206건이라 FPR 신뢰구간도 넓다.
4. **모델이 규칙보다 나을 수 있는 유일한 자리**는 소유자 확인이 안 되는(`owner_is_other=-1`) 공격인데, 이 held-out엔 그런 사례가 0건이라 그 가치를 **측정할 수 없다**("거기선 모델이 낫다"가 아니라 "확인 불가").
5. **활성화는 항상 수동.** 번들을 올려도 자동으로 켜지지 않는다. 관리자가 UI에서 직접 선택·활성화해야 서비스에 쓰인다(자동 폴백 없음). 아래 "미리 올려두기"로 올려도 이 규칙은 그대로다.

## 미리 올려두기 (선택, 기본 꺼짐)

기본값은 그대로 빈 목록이다 — 기존 테스트·배포 동작을 하나도 안 바꾸려고 일부러 꺼 뒀다. `AP_EYE_SEED_SHIPPED_ML_MODELS=1`을 켜고 서버를 띄우면, 서버가 시작할 때 이 PR이 배포하는 번들(cblof·ocsvm)을 자동으로 업로드해 둔다. 그래도 **활성화는 여전히 관리자가 직접** 해야 한다 — 파일을 찾아 올리는 수고만 없어지는 거다.

- 멱등적이다: 이미 같은 바이트의 번들이 올라가 있으면 다시 안 올린다(재시작해도 중복 안 생김). 심은 번들을 관리자가 지우면, 별도 `ml_model_seed_history` 기록으로 그 사실을 남겨 둬서 다음 재시작에도 다시 안 올라온다 — 지운 건 지운 대로 유지된다.
- `observed`(실제 운영) 스코프에서만 동작한다. `test_source`로 만든 테스트용 앱에는 절대 안 번진다 — 안 그러면 기존 테스트 대부분이 "빈 목록"을 가정하고 있어서 깨진다.
- 수동 업로드와 똑같이 `ml_model.upload` 감사 로그를 남긴다(사용자명 `system`).
- 모델 이름의 FPR은 development split에서 100% recall이 되도록 고른 operating point 값이라 **미검증**이다 — 이름에 "FPR 미검증 20.7%"처럼 명시해 둔다.
- 구현: `ops/ml_models.py::seed_shipped_bundles`, 호출 지점은 `ops/server.py`의 앱 시작(`lifespan`). 테스트는 `test_ops_ml_models.py::SeedShippedBundlesTests`(정확히 두 개만 심는지, 중복 안 생기는지, 감사 로그에 남는지, 지운 모델이 안 돌아오는지, 환경변수 안 켜면 안 건드리는지, test 스코프엔 절대 안 샌다는 것까지 확인).

## 재현

```bash
cd src
python -m ap_eye.analyzers.ml_assets.request_bola_multimodel_v1.train_bundles
python -m unittest ap_eye.tests.test_request_bola_multimodel_asset
```

`train_bundles.py`는 9개 탐지기를 전부 학습·평가해 `metrics.json`을 쓰고, 선택가능(serving-valid)한 번들만 `model/`에 남긴다. 테스트는 커밋된 번들이 로드되고 요청 단건 기준 recall 100% + FPR이 `metrics.json`과 일치하는지 확인한다.

## 결론

이 PR은 다중 모델을 올리고 고를 수 있는 인프라와, 그 위에서 정직하게 측정한 벤치마크를 남긴다. 결과 자체는 "이 합성 데이터에선 owner 규칙이 전 모델을 이기고, request-level ML은 독립적인 가치가 입증되지 않았다"는 음성 결과다. 배포하는 cblof·ocsvm은 참고용 선택지이고, 실제 ML 가치 판단은 소유자 미상 공격이 있는 ARTEX 실데이터로 넘어가야 한다.
