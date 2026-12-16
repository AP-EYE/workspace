# #289 개발 입력의 요청 단위 ML 선별 신호 재실행

2026-12-16 · [공개 집계](artifacts/offline-request-ml.json) · [재현 코드](offline_request_ml.py)

AP-EYE 저장소가 제공하는 요청 단위 모델 두 개를 #289 `development-input.jsonl.gz`에 실제로 적용했다. 각 입력의 `request_id`를 해시해 `score_requests`에 한 건씩 전달하고 **모든 예측을 마친 다음** 별도 정답 파일을 열어 채점했다. 앱·Akto·모델 서버에 요청을 보내지 않은 로컬 오프라인 실행이다. 모델은 VulnShop `GET /api/users/{id}` 한 API에만 적용된다. 활성 1차 경로를 실행하거나 2차 최종 BOLA 판정을 얻은 실험은 아니다.

## 측정 범위와 결과

전체 채점 대상 GET 원본 7,929건 중 이 API는 1,758건이다. 그 안의 정답은 확인 노출 214건, 허용 소유자 조회 1,544건이다. 같은 API의 인증 거부 등 문맥용 34건은 모델에 입력했지만 BOLA 성능 분모에서 제외했다. 나머지 채점 원본 **6,171건은 모델의 API 범위 밖**이다. 두 모델의 적용 대상 1,758건은 모두 구조적으로 점수를 낼 수 있었고 요청별 예측을 얻었다.

| 선택 가능한 선별 모델 | TP | FP | TN | FN | 정밀도 | 재현율 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CBLOF | 214 | 333 | 1,211 | 0 | 39.12% | 100% |
| OCSVM | 214 | 651 | 893 | 0 | 24.74% | 100% |

이 수치는 **해당 API 1,758건의 오프라인 모델 신호**만 평가한다. 운영용 최종 판정 정확도나 네 앱 전체 재현율이 아니다. 모델을 만든 코드가 개발 양성 라벨을 사용해 임계값의 보정 예산을 골랐고 번들에도 `threshold_validated=false`가 기록돼 있다. 이 개발 자료에서의 100% 재현율은 독립 검증 결과로 해석할 수 없다. 공개 벤치마크의 더 좁은 `attack_intent` 선별 집합에서는 CBLOF의 TP 206·FP 314·TN 1,203과 OCSVM의 TP 206·FP 632·TN 885가 저장된 `metrics.json`과 일치했다. 위 표는 #335의 확정 GET 정답 기준을 적용해 각각 양성 8건·음성 27건을 더 포함한다.

| 기존 Akto 자료 범위 | 해당 API의 채점 GET | CBLOF TP/FP/TN/FN | OCSVM TP/FP/TN/FN |
| --- | ---: | --- | --- |
| 준비용 10건 중 | 1 | 0/0/1/0 | 0/1/0/0 |
| 본 실험 70건 중 | 7 | 1/3/3/0 | 1/4/2/0 |
| 묶음 밖 7,849건 중 | **1,750** | 213/330/1,207/0 | 213/646/891/0 |

이번 실행으로 기존 80건에서 8건, 그 밖의 7,849건에서 **1,750건**의 새 요청별 ML 선별 신호를 얻었다. 두 모델이 같은 1,758개 ID를 점수화한 것이므로 3,516개의 서로 다른 원본을 얻었다는 뜻은 아니다. 이 신호와 Akto 경고를 같은 원본의 최종 판정 쌍으로 간주하지 않는다. Akto 기본판·수정판 및 AP-EYE 2차 최종 판정의 새 원본별 결과는 각각 0건이며, 세 최종 판정의 공통 ID도 0건이다.

## 버전과 재현

데이터 manifest SHA-256은 `647a254d5de0da262a34014aaa74e41ca4c25a30d7c28e6378cee60a8a4304e3`이다. CBLOF 번들 SHA-256은 `911726528aa94620996f945d74389bd6f969fb61575e9f213beb1d81c5471bf3`, OCSVM은 `1a1f75e35c37510e35bf7e6c4e41f7e24dd42734b115dc77b88daa9ad35cc5f9`이다. 두 번들은 scikit-learn 1.8.0에서 저장됐다. 별도 환경에서 프로젝트 의존성에 고정된 1.9.1과 저장 버전 1.8.0으로 각각 실행했고, 1,792개 입력 모두에서 **점수와 경고 여부가 완전히 같았다**. 공개 집계는 저장 버전 1.8.0 실행 결과이며 인증값·응답 본문·원본 ID를 포함하지 않는다.

저장소 루트에서 아래 명령으로 재현할 수 있다. `--private-ledger`는 선택 사항이며 사용 시 ID와 정답이 담긴 상세 행을 저장소 밖에 둔다. 의존성 설치 뒤의 평가 스크립트는 파일만 읽는다.

```powershell
uv venv .venv-issue335-ml --python 3.13
uv pip install --python .venv-issue335-ml\Scripts\python.exe -r src/ap_eye/analyzers/requirements.txt
uv pip install --python .venv-issue335-ml\Scripts\python.exe scikit-learn==1.8.0
& .venv-issue335-ml\Scripts\python.exe -B docs/akto/rerun-2026-12/offline_request_ml.py
& .venv-issue335-ml\Scripts\python.exe -B -m unittest discover -s docs/akto/rerun-2026-12 -p test_offline_request_ml.py
```

## #335 비교에 남은 근거

저장 결과 전수 감사에서는 묶음 밖 7,849건에 대응하는 Akto 실행 ID가 없었고, AP-EYE 저장 결과에도 개발 ID가 없었다. Akto 기본판·수정판의 원본별 검증 가능한 결과와 AP-EYE의 실제 1차 선별·2차 최종 판정을 같은 설정·ID·정답에 연결해야 전체 TP·FP·FN 및 미탐·오탐 원인을 비교할 수 있다. 이 ML 실험은 해당 수량을 대체하지 않는다. 원본과 변형 요청의 정답·호출자·허용 정책을 구분하는 기준은 [저장 근거 감사](saved-evidence-inventory.md)와 [사례 인정 기준](case-alignment.md)에 있다.
