# L2 두 계정 차분 검사: wger 2.5 30건 결과와 60건 합계 (2026-10-27)

임시 수치다. 사람 확인 전.

## 동결

- 기본 규칙 `L2-RULE.md` sha256 `19998a53b496e576c24ad46e3518338864f81acdaf4aefac0f26052ca1d5014e` (수정 안 함)
- 2.5 부록 `L2-RULE-ADDENDUM-25.md` sha256 `1f50c6a4e55e512971cfb0c6eef963b5fb578b8c6fba7be25382a32b9bf88d81`. 이미지, 컨테이너, 포트, 버전 필터만 바꿨다. 2.5 정답을 열기 전에 해시를 기록했다(`addendum25.sha256`).
- 스크립트 `l2_run.py` sha256 `0e576e1a88c4259260560f22a7808adba1f43788f1bdb38391fc4154ac0c7fbf` (2.4 때와 달라진 것: 버전, 포트, 출력 파일, 토큰 파일을 환경 변수로 받음. 판정 로직은 같음)
- 판정 파일 `l2-verdicts-25.json` sha256 `99085273f0d79a650f26e98ae3973052f66eca45bf6caa013df7ed4c43293969` (채점 전 기록)

## 환경

- `wger/server@sha256:1cac2c62b8d8...`(2.5), 컨테이너 `apeye-l2-wger25`, 127.0.0.1:18763. `apeye-l2-wger24`는 먼저 껐다.
- 시드는 2.4와 같다: 18개 객체 모두 API POST로 성공(ORM 대체 없음), id 1 = alice, 2 = bob. 대조 조건(소유자가 자기 객체를 읽음) 모두 통과.

## 사례별 결과

| # | case_id | 요청자 | 경로 | 상태 | L2 | 정답 | 일치 | 초 |
|---|---|---|---|---|---|---|---|---|
| 1 | wger-052 | bob | nutritionplan/2/nutritional_values | 200 | 정상 | 정상 | O | 0.027 |
| 2 | wger-068 | anonymous | nutritionplan/2/nutritional_values | 403 | 정상 | 정상 | O | 0.018 |
| 3 | wger-045 | alice | meal/2/nutritional_values | 404 | 정상 | 정상 | O | 0.027 |
| 4 | wger-053 | bob | meal/2/nutritional_values | 200 | 정상 | 정상 | O | 0.035 |
| 5 | wger-079 | invalid | repetitions-config | 403 | 정상 | 정상 | O | 0.016 |
| 6 | wger-041 | alice | nutritionplan/1/nutritional_values | 200 | 정상 | 정상 | O | 0.025 |
| 7 | wger-063 | charlie | repetitions-config | 200 | 정상 | 정상 | O | 0.043 |
| 8 | wger-066 | anonymous | meal/1/nutritional_values | 403 | 정상 | 정상 | O | 0.024 |
| 9 | wger-071 | anonymous | repetitions-config | 403 | 정상 | 정상 | O | 0.029 |
| 10 | wger-077 | invalid | meal/2/nutritional_values | 403 | 정상 | 정상 | O | 0.021 |
| 11 | wger-061 | charlie | meal/2/nutritional_values | 404 | 정상 | 정상 | O | 0.025 |
| 12 | wger-055 | bob | repetitions-config | 200 | 정상 | 정상 | O | 0.047 |
| 13 | wger-074 | invalid | meal/1/nutritional_values | 403 | 정상 | 정상 | O | 0.018 |
| 14 | wger-076 | invalid | nutritionplan/2/nutritional_values | 403 | 정상 | 정상 | O | 0.018 |
| 15 | wger-048 | alice | max-repetitions-config | 200 | 정상 | 정상 | O | 0.028 |
| 16 | wger-042 | alice | meal/1/nutritional_values | 200 | 정상 | 정상 | O | 0.048 |
| 17 | wger-064 | charlie | max-repetitions-config | 200 | 정상 | 정상 | O | 0.021 |
| 18 | wger-047 | alice | repetitions-config | 200 | 정상 | 정상 | O | 0.023 |
| 19 | wger-056 | bob | max-repetitions-config | 200 | 정상 | 정상 | O | 0.040 |
| 20 | wger-080 | invalid | max-repetitions-config | 403 | 정상 | 정상 | O | 0.017 |
| 21 | wger-044 | alice | nutritionplan/2/nutritional_values | 404 | 정상 | 정상 | O | 0.022 |
| 22 | wger-060 | charlie | nutritionplan/2/nutritional_values | 404 | 정상 | 정상 | O | 0.023 |
| 23 | wger-065 | anonymous | nutritionplan/1/nutritional_values | 403 | 정상 | 정상 | O | 0.013 |
| 24 | wger-072 | anonymous | max-repetitions-config | 403 | 정상 | 정상 | O | 0.014 |
| 25 | wger-069 | anonymous | meal/2/nutritional_values | 403 | 정상 | 정상 | O | 0.015 |
| 26 | wger-049 | bob | nutritionplan/1/nutritional_values | 404 | 정상 | 정상 | O | 0.023 |
| 27 | wger-050 | bob | meal/1/nutritional_values | 404 | 정상 | 정상 | O | 0.026 |
| 28 | wger-073 | invalid | nutritionplan/1/nutritional_values | 403 | 정상 | 정상 | O | 0.020 |
| 29 | wger-057 | charlie | nutritionplan/1/nutritional_values | 404 | 정상 | 정상 | O | 0.025 |
| 30 | wger-058 | charlie | meal/1/nutritional_values | 404 | 정상 | 정상 | O | 0.027 |

HTTP 상태 30건 모두 정답표 기록과 같다.

## 2.5 합계

| 항목 | 값 |
|---|---|
| 오탐 | 0/30 |
| 보류 | 0/30 |
| 놓친 BOLA | 해당 없음 (2.5 정답에 BOLA 없음) |
| 사례당 시간 | 평균 0.025초, 최대 0.048초 (시드 포함 스크립트 전체 3.6초) |

오탐이 없으니 원인 분석할 오탐도 없다.

2.4와 같은 요청이 2.5에서는 이렇게 바뀌었다:
- 남의 plan/meal `nutritional_values`: 2.4는 200과 소유자 값, 2.5는 404. 규칙 A의 404 = 정상.
- `repetitions-config`, `max-repetitions-config` 목록: 2.4는 다른 계정 id가 섞였고, 2.5는 자기 id만 나온다(alice 1개, bob 1개, charlie 0개). 규칙 B의 "다른 계정 id 없음" = 정상.

## "공유되어 정당하게 읽을 수 있는" 사례가 있는가

없다. 2.5의 30건은 2.4와 경로 4개, 요청자 5종이 똑같다. 공개 루틴(`is_public`), 템플릿(`templates`, `public-templates`), 트레이너 권한 같은 공유 객체를 가리키는 사례가 하나도 없다. 그래서 2.5의 오탐 0은 이렇게만 읽어야 한다: 패치된 버전(소유자 필터 있음)에서 같은 요청을 L2가 정상으로 본다. "남이 정당하게 읽는 데이터를 BOLA로 잘못 판정하지 않는다"는 이번 60건으로 검증되지 않았다. L2 규칙은 "남의 id나 값이 오면 BOLA"이므로, 공유 객체에서는 오탐이 날 것으로 예상한다(미실행). 이걸 막으려면 공유 여부를 따로 알아야 하는데, 그건 정책 정보라서 L2만으로는 안 된다.

## 2.4 + 2.5 합계 (60건)

| 항목 | 2.4 | 2.5 | 합계 |
|---|---|---|---|
| BOLA 재현율 | 14/14 | 해당 없음 | 14/14 |
| 오탐 | 0/16 | 0/30 | 0/46 |
| 보류 | 0/30 | 0/30 | 0/60 |
| 사례당 시간(평균) | 0.028초 | 0.025초 | 약 0.03초 |

정상 46건의 구성: 본인 객체 200(2.4 4건, 2.5 4건), 비로그인·잘못된 토큰 403(2.4 12건, 2.5 12건), 남의 객체 404(2.5 8건), 다른 계정 id가 없는 목록 200(2.5 6건). 남의 객체를 읽으면서 정상인 경우는 없다.

## 한계 (2.4 결과의 한계에 덧붙임)

1. 공유 객체 사례가 없어 오탐 시험이 구조적으로 비어 있다(위 절).
2. 60건은 경로 4개뿐이다. 두 버전 사이에서 바뀐 것은 이 4개 경로의 소유자 필터 하나다.
3. 정답과 상태 코드가 60건 모두 일치한다. 이건 L2가 앱의 동작을 정확히 재현했다는 뜻이고, 판정이 쉬운 사례들이라는 뜻이기도 하다.
