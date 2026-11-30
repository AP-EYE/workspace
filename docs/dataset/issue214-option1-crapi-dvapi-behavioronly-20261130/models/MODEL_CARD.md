# MODEL CARD — `*-iforest-pilotA.joblib` (crAPI / DVAPI, behavior-only)

**상태: 연구용 오프라인 산출물. 어떤 대시보드/서빙 경로에도 활성화되지 않았다. `threshold_validated=false`.** 운영 모델로 업로드하지 말 것.

**이 모델은 owner-aware가 아니다.** crAPI/DVAPI 모두 owner-aware 게이트에서 FAIL(로그인 응답에 토큰+user id가 함께 없거나 응답에 owner 필드가 없음)해 `owner_other_ratio`/`sequential_owner_count`는 계산 자체가 불가능했고 입력에서 하드 제외했다. **BOLA 탐지 모델이 아니다**: 실제 BOLA 요청은 crAPI 0/1, DVAPI fp5 0/8 · fp10 2/8만 탐지되었고, 그 탐지도 "window당 요청 수가 적다"는 행동 신호뿐이다(README §4.3).

| 항목 | 값 |
|---|---|
| 파일 | `crapi-iforest-pilotA.joblib`, `dvapi-iforest-pilotA.joblib` (sha256: `SHA256SUMS`, 값은 README §5) |
| 알고리즘 | `sklearn.ensemble.IsolationForest(n_estimators=100, contamination="auto", random_state=172, n_jobs=1)` (비지도, 정상-only 학습; vuln-bank/vulnshop 파일럿 #272와 동일) |
| 학습 데이터 | 앱별 fixture 합성 **정상** window 211개(crAPI run `c7a1f20e9b31`, DVAPI run `d4e8836a5c02`), 60초 window. #214 `unknown`·공격 요청은 학습에 미사용 |
| feature_version | `screening-features/6` (window = `(api_id, 토큰 actor, 60초 슬롯)`) |
| 입력 | float 벡터, 컬럼 **순서 고정** 9개: `request_count, requests_per_second, auth_failure_ratio, not_found_ratio, other_error_ratio, request_bytes_mean, duration_ms_mean, ua_distinct_count, ua_automation_ratio` (번들의 `columns`). owner 피처 2개는 제외(계산 불가). |
| 출력 | `score = -model.score_samples(X)` (클수록 이상). `anomalous iff score > threshold` |
| 임계값 | held-out 정상 calibration(44 window) 점수의 분위수: `fp5`=95%, `fp10`=90%, `max_cal`=최대. 값은 번들 `thresholds`와 `results.json`에 있음 |
| 검증 | `threshold_validated=false`. 운영/실트래픽 검증 없음 |
| 버전 | scikit-learn 1.8.0, numpy 2.5.5, joblib 1.6.0 (다른 sklearn 버전에서는 로드 경고/비호환 가능) |
| 번들 구조 | dict: `model, app, variant, experiment, columns, feature_version, algorithm, hyperparameters, score_convention, thresholds, threshold_method, threshold_validated, n_train_windows, n_cal_windows, trained_on, status, versions` |

## 로드 예제

```python
import hashlib, json, joblib, numpy as np
name = "crapi-iforest-pilotA.joblib"
path = f"models/{name}"
expected = dict(l.split("  ")[::-1] for l in open("models/SHA256SUMS").read().split("\n") if l)[name]
assert hashlib.sha256(open(path, "rb").read()).hexdigest() == expected      # pickle: 검증 후에만 로드
bundle = joblib.load(path)
windows = json.load(open("data/crapi/windows.json"))
X = np.array([[w["values"][c] for c in bundle["columns"]] for w in windows], dtype=float)
score = -bundle["model"].score_samples(X)
flag = score > bundle["thresholds"]["fp5"]
```

## 재생성/재현

```
C:/Python314/python.exe -W ignore scripts/train_and_package.py                  # data/*/windows.json train split -> models/*.joblib, SHA256SUMS
C:/Python314/python.exe -W ignore scripts/test_model_reproduces_results.py      # load + rescore == results.json / bola_detail.json
```

joblib 직렬화 바이트는 라이브러리 버전에 따라 달라질 수 있으므로, 재생성 후 sha256이 달라도 테스트(점수·임계값 일치)가 기준이다.

## 한계와 용도

- 용도: 파일럿 결과 재현·감사. 탐지 성능 주장 아님. 결과는 `request_count` 단독 베이스라인보다 낫지 않다(fp5/fp10에서 같거나 더 낮은 recall; README §4.2).
- 정상 코퍼스가 앱당 단일 엔드포인트라 다른 엔드포인트 요청은 분포 밖(OOD)으로 쉽게 이상 판정된다.
- 컬럼 선정이 공격 window의 presence를 본 test-aware exploratory protocol(블라인드 아님), 표본 극소(BOLA 요청 1건/8건), 임계값 미검증.
- BOLA/소유자 기반 탐지 아님(owner 피처 미포함, 계산 불가).
