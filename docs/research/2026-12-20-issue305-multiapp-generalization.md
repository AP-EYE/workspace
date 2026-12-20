# #305 멀티앱 일반화 결과 정리

[#305](https://github.com/AP-EYE/workspace/issues/305) 코멘트에 흩어진 결과를 한 곳에 모았다. 이 문서는 코멘트에 보고된 수치와, 공개된 피처, 점수, 정답 파일로 독립적으로 다시 계산한 수치를 구분해서 표시한다. 이슈는 아직 열려 있고 완료 체크박스 5개 모두 안 됐으며, 이 문서로 이슈를 닫지 않는다.

모든 결과는 합성 벤치마크 트래픽에 한정된다. 656건 분석은 소급 재투영이고, 라이브 앱별 owner 신호 확인은 벤치마크 앱에 대한 실제 요청으로 수행했다. 어느 쪽도 실서비스 정확도나 인가 판정으로 쓸 수 없고, 설정 없이 모든 앱에 통하는 모델이 있다는 뜻도 아니다.

## 참조 코멘트

- 2026-12-05, 라이브 앱별 owner 신호 확인: https://github.com/AP-EYE/workspace/issues/305#issuecomment-7435498104
- 2026-12-14, 공개 656건 피처/신원 감사: https://github.com/AP-EYE/workspace/issues/305#issuecomment-7688329998
- 2026-12-14, 그룹 분할 재학습과 피처 민감도: https://github.com/AP-EYE/workspace/issues/305#issuecomment-7688373224
- 2026-12-15, 버전 정정: https://github.com/AP-EYE/workspace/issues/305#issuecomment-7729048203

커밋 `2b65549cd7ca40f0802caa127c0f71cc9f45a2f0` 기준 공개 파일:
- [features.jsonl](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-13-artex-ml-features/features.jsonl), [scores.jsonl](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-13-artex-ml-features/scores.jsonl), [evaluation.json](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-13-artex-ml-features/evaluation.json), [extraction.json](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-13-artex-ml-features/extraction.json), [verification.json](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-13-artex-ml-features/verification.json), [README.md](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-13-artex-ml-features/README.md)
- [ground-truth-656.jsonl](https://github.com/AP-EYE/workspace/blob/2b65549cd7ca40f0802caa127c0f71cc9f45a2f0/docs/research/2026-12-04-artex-ground-truth/ground-truth-656.jsonl)

## 라이브 앱별 owner 신호 확인 (2026-12-05)

요청자 신원과 응답의 오너십 정보를 조합했을 때 owner_is_other 값(self=0, cross=1, unknown=-1)이 어떻게 나오는지를 각 앱에서 실제 요청으로 한 번씩 확인한 결과다. 이는 입력 신호 확인이며, 요청 차단 테스트나 BOLA 인가 판정이 아니다. 이 문서는 이 실험을 다시 실행하지 않았고, 코멘트에 보고된 수치만 그대로 기록한다.

| 앱 | 결과 | 증거 (self/cross/unknown) | 비고 |
|---|---|---|---|
| VulnShop | PASS | self=0, cross=1, unknown=-1 | |
| vuln-bank | PASS | self=0, cross=1, unknown=-1 | 게이트웨이를 우회하는 시드와 윈도우별 신원 리셋 버그를 고친 뒤에야 PASS가 나왔음 |
| DVAPI | 구조적 FAIL | | 응답에 오너 필드 자체가 없음. 오너 필드를 뺀 7개 피처만으로 계산한 self/cross 점수가 동일하게 나와, 응답 형태 피처만으로는 두 경우를 구분하지 못했다고 코멘트에 적혀 있음(코멘트 보고 값, 별도로 재현하지 않음) |
| crAPI | 그 실행에서 평가 불가 | 로그인 응답에 `user_id`가 없었고 시드 사용자에게도 차량이 없어서 self/cross 쌍을 만들 근거가 없었음. 프로비저닝을 바꾸면 결과가 달라질 수 있다고 코멘트에 적혀 있어, 여기서는 이 실행에서 평가 불가였던 것과 구조적으로 불가능한 것을 구분하고 "구조적으로 불가능"이라고 단정하지 않는다. |

## 공개 656건 피처/정답 확인

`features.jsonl` 656행, `scores.jsonl` 1,312행(모델 2개 × 656), 정답 656행 모두 공개 파일을 직접 세어 확인했다. 세 파일의 요청 ID 집합은 정확히 일치한다.

라벨 분포는 정상 611, BOLA 35, 보류 10이다. 보류 10건은 재현율과 오탐률 분모에서 뺀다.

오너 비교 피처는 65건만 계산됐다. 나머지 591건의 결측 사유는 규칙 미설정 467, 성공 응답 아님 48, 오너 필드 없음 41, 그 시점에 요청자 신원 미연결 35건이다. 규칙 미설정 467건 중 BOLA는 0건이다. 신원 미연결 35건 중 BOLA는 23건이고, 전부 VulnShop이다: `GET /api/users/{id}` 21건, `GET /api/orders/{id}` 2건. 이 23건이 모델 설정을 바꿔도 항상 놓치는지는 공개된 행 단위 그룹 분할 예측이 없어서 확인하지 못했고, 아래 리브-원-아웃 집계 수치만 결과로 남긴다.

## #344 고정 번들 전이 (offline_transfer / scoped_decision)

고정된 #344 번들(`offline_transfer`)을 전체 656건에 그대로 적용한 결과다.

| 모델 | BOLA 경고 | 정상 경고 |
|---|---|---|
| CBLOF | 35/35 | 590/611 |
| OCSVM | 35/35 | 611/611 |

학습 범위를 지키는 `scoped_decision`으로 전체 656건을 나누면 다르다. 전체 모수 기준 경고 수는 다음과 같다.

| 모델 | 전체 모수 BOLA 경고 | 전체 모수 정상 경고 |
|---|---|---|
| CBLOF | 21/35 | 4/611 |
| OCSVM | 21/35 | 6/611 |

이 4/611, 6/611은 전체 모수 대비 경고 수일 뿐 학습 범위 안의 오탐률이 아니다. 학습 범위(`within_training_app_api`)에 드는 행은 27건뿐이다(BOLA 21, 정상 6). 이 27건만 보면 CBLOF는 BOLA 21/21, 정상 4/6 경고고, OCSVM은 BOLA 21/21, 정상 6/6 경고다. 나머지 629건은 `held`로, BOLA 14, 정상 605, 보류 10이다. `held`로 분류된 행은 하나도 "확인된 결백"이 아니다.

## 같은 코호트의 규칙 기반선

같은 656건에서 오너 비교 규칙만 썼을 때의 결과다.

| 규칙 | BOLA 경고 | 정상 경고 |
|---|---|---|
| `owner_is_other==1` | 12/35 | 23/611 |
| 오너 전용 정책까지 적용 | 12/35 | 4/611 |
| `owner_is_other==1` 또는 `record_sequential==1` | 19/35 | 33/611 |

## 그룹 분할 재학습과 리브-원-아웃

각 학습 분할에서 정상 데이터로만 적합하고, 학습 점수의 99번째 백분위수를 임계값으로 잡았다. 테스트 라벨은 적합이나 임계값 선택에 쓰지 않았다. 사용 버전은 scikit-learn 1.8.0, pyod 3.6.8이다. 2026-12-15 코멘트에서 바로잡은 점인데, #344 번들도 scikit-learn 1.8.0으로 만들어졌고 1.9.1은 앱 런타임 버전일 뿐이다.

리브-원-앱-아웃(모델, 제외한 앱, BOLA, 정상):

| 모델 | 제외 앱 | BOLA 경고 | 정상 경고 |
|---|---|---|---|
| CBLOF | crAPI | 0/1 | 32/162 |
| CBLOF | DVAPI | 11/11 | 32/113 |
| CBLOF | vuln-bank | BOLA 없음 | 0/193 |
| CBLOF | VulnShop | 0/23 | 0/143 |
| OCSVM | DVAPI | 11/11 | 36/113 |
| OCSVM | VulnShop | 0/23 | 0/143 |

코멘트에 보고된 모델/앱 조합만 위 표에 실었다. OCSVM의 crAPI, vuln-bank 결과는 코멘트에 없어 비워둔다.

리브-원-런-아웃을 모아보면 CBLOF는 앱별 모델 3/35, 56/611, 혼합 모델 0/35, 10/611이다. OCSVM은 앱별 모델 3/35, 58/611, 혼합 모델 0/35, 18/611이다.

혼합 리브-원-런-아웃에서 피처를 바꿔가며 본 민감도는 모든 조합에서 BOLA 재현율이 0/35다. CBLOF 정상 경고는 피처 8개 전부 10/611, 지속시간 제외 7/611, 오너 제외 11/611, 행동 피처만 15/611, 오너 전용 탐지기 0/611이다. OCSVM은 각각 18/611, 19/611, 15/611, 16/611, 오너 전용 탐지기 0/611이다. 여기서 "오너 전용 탐지기"는 오너 피처만으로 학습한 모델이고, 위의 직접 규칙 기반선과는 다른 것이다. 원본 코멘트는 이 값들을 소수점 한 자리 반올림 퍼센트(정상 경고 비율)로만 보고했고, 위 정수 건수는 확인된 정상 611건을 분모로 삼아 변환한 값이다: 1.6%→10, 1.1%→7, 1.8%→11, 2.5%→15, 2.9%→18, 3.1%→19, 2.6%→16, 0.0%→0. 분모 611에서 이 반올림 값과 맞는 정수는 각각 하나뿐이라 변환이 유일하게 정해진다.

## 앱 분류 진단과 남은 한계

8개 피처로 앱을 구분하는 진단에서는 정확도 43.3%, 다수결 기준선 29.4%였다. 지속시간만 쓰면 29.7%다. 이건 4개 앱 합성 벤치마크에서의 분류 진단이지 실서비스 성능이 아니다.

지속시간 민감도와 이 앱 분류 진단은 앱별 레이턴시 교란이나 임계값 여유를 보는 견고성 테스트가 아니다. 이 문서는 결과를 정리할 뿐, 앱별 레이턴시와 임계값 여유 검증을 끝낸 것은 아니다.

확인한 저장소와 워크트리 범위에서 원본 스크립트를 확보하지 못했고, 로컬 `Temp/v305`에서는 마크다운/표준출력 리포트만 확인했다.

## 확인한 방법

공개 파일로 직접 다시 계산해 코멘트 수치와 대조했다.

- `features.jsonl` 656행 고유 요청 ID, `scores.jsonl` 1,312행이 모델별 656행 고유 요청, 정답 656행 고유 ID: 모두 일치. 세 파일의 ID 집합은 완전히 같다.
- 라벨 분포 정상 611, BOLA 35, 보류 10: 일치.
- 오너 피처 계산 65건, 결측 사유 `not_configured` 467, `no_success` 48, `no_owner` 41, `requester_not_linked_yet` 35: 일치. `not_configured` 중 BOLA 0건, `requester_not_linked_yet` 중 BOLA 23건(VulnShop `GET /api/users/{id}` 21, `GET /api/orders/{id}` 2): 일치.
- `offline_transfer` 전체 적용: CBLOF BOLA 35/35, 정상 590/611, OCSVM 35/35, 611/611: 일치.
- `scoped_decision` 전체 모수: CBLOF BOLA 21/35, 정상 4/611, OCSVM 21/35, 6/611: 일치. 학습 범위 27건(BOLA 21, 정상 6) 안에서는 CBLOF BOLA 21/21, 정상 4/6, OCSVM BOLA 21/21, 정상 6/6: 일치. `held` 629건(BOLA 14, 정상 605, 보류 10): 일치.
- 규칙 기반선: `owner_is_other==1` 12/35, 23/611, 오너 전용 정책 12/35, 4/611, OR 규칙 19/35, 33/611: 모두 일치.

`git diff --check`를 돌렸고 공백 오류는 없었다. 변경분은 이 새 파일 하나뿐이고 다른 파일은 건드리지 않았다.

리브-원-앱-아웃, 리브-원-런-아웃, 피처 민감도, 앱 분류 진단 수치는 코멘트에 보고된 값이며 독립적으로 재현한 것이 아니다. 그중 피처 민감도의 정수 건수는 코멘트가 보고한 퍼센트 값을 분모 611로 변환해 얻은 값이다. 행 단위 그룹 분할 예측 원본이 공개돼 있지 않아 위 23건의 사례별 일치 여부는 검증하지 못한 채로 남겨둔다.
