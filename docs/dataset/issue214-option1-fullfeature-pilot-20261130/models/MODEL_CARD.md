# MODEL CARD — `*-iforest-pilotA.joblib`

**상태: 연구용 오프라인 산출물. 어떤 대시보드/서빙 경로에도 활성화되지 않았다. `threshold_validated=false`.** 운영 모델로 업로드하지 말 것.

| 항목 | 값 |
|---|---|
| 파일 | `vulnbank-iforest-pilotA.joblib`, `vulnshop-iforest-pilotA.joblib` (sha256: `SHA256SUMS`, 값은 README §5) |
| 알고리즘 | `sklearn.ensemble.IsolationForest(n_estimators=100, contamination="auto", random_state=172, n_jobs=1)` (비지도, 정상-only 학습) |
| 학습 데이터 | 앱별 fixture 합성 **정상** window 211개 (vuln-bank run `454c5dc0632f`, vulnshop run `b5e68ece8803`), 60초 window. #214 `unknown` 907건·공격 요청은 학습에 미사용 |
| feature_version | `screening-features/6` (window = `(api_id, 토큰 actor, 60초 슬롯)`) |
| 입력 | float 벡터, 컬럼 **순서 고정** 9개: `request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio` (번들의 `columns`). 결측(-1)이 있는 window는 이 모델 입력이 아님(이 9개는 파일럿의 모든 window에서 present). |
| 출력 | `score = -model.score_samples(X)` (클수록 이상). `anomalous iff score > threshold` |
| 임계값 | held-out 정상 calibration(40 window) 점수의 분위수: `fp5`=95%, `fp10`=90%, `max_cal`=최대. 값은 번들 `thresholds`와 `results.json`에 있음 |
| 검증 | `threshold_validated=false`. 운영/실트래픽 검증 없음 |
| 버전 | scikit-learn 1.8.0, numpy 2.5.5, joblib 1.6.0 (다른 sklearn 버전에서는 로드 경고/비호환 가능) |
| 번들 구조 | dict: `model, app, variant, columns, feature_version, algorithm, hyperparameters, score_convention, thresholds, threshold_method, threshold_validated, n_train_windows, n_cal_windows, trained_on, status, versions` |

## 로드 예제

```python
import hashlib, joblib, numpy as np
path = "models/vulnbank-iforest-pilotA.joblib"
expected = dict(l.split("  ")[::-1] for l in open("models/SHA256SUMS").read().split("\n") if l)["vulnbank-iforest-pilotA.joblib"]
assert hashlib.sha256(open(path, "rb").read()).hexdigest() == expected      # pickle: 검증 후에만 로드
bundle = joblib.load(path)
X = np.array([[w["values"][c] for c in bundle["columns"]] for w in windows], dtype=float)   # windows = data/vulnbank/windows.json
score = -bundle["model"].score_samples(X)
flag = score > bundle["thresholds"]["fp5"]
```

## 재생성/재현

```
C:/Python314/python.exe -W ignore scripts/train_and_package.py                  # data/*/windows.json train split -> models/*.joblib, SHA256SUMS
C:/Python314/python.exe -W ignore scripts/test_model_reproduces_results.py      # load + rescore == results.json
```

joblib 직렬화 바이트는 라이브러리 버전에 따라 달라질 수 있으므로, 재생성 후 sha256이 달라도 테스트(점수·임계값 일치)가 기준이다.

## 한계와 용도

- 용도: 파일럿 결과 재현·감사. 탐지 성능 주장 아님. 결과는 `request_count` 단독 베이스라인보다 낫지 않다(README §4).
- 정상 코퍼스가 앱당 단일 엔드포인트라 다른 엔드포인트 요청은 분포 밖(OOD)으로 쉽게 이상 판정된다.
- BOLA/소유자 기반 탐지 아님(owner 피처 미포함).
