# wger 2.4 BOLA 재현 결과 (Akto, 30케이스)

> 토큰·HAR 제외한 결과 요약. 템플릿 5종: ADD_USER_ID / FUZZ_USER_ID / REPLACE_AUTH_TOKEN / PARAMETER_POLLUTION(Custom) / OLD_VERSION(Custom)

## 혼동행렬

| TP | FP | FN | TN | NA | 정밀도 | 재현율 |
| --- | --- | --- | --- | --- | --- | --- |
| 8 | 4 | 6 | 12 | 0 | 0.667 (8/12) | 0.571 (8/14) |

- 단건조회 BOLA 8건 = 탐지(TP) / 자기조회 4건 = 오탐(FP) / 목록조회 BOLA 6건 = 놓침(FN)

## 케이스별 결과

| case | 유형 | 요청자 | 소유자 | 경로 | gold | akto | 판정 | 탐지(ALERT) 템플릿 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| wger-001 | 단건 | alice | alice | `/api/v2/nutritionplan/1/nutritional_values/` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| wger-002 | 단건 | alice | alice | `/api/v2/meal/1/nutritional_values/` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| wger-004 | 단건 | alice | bob | `/api/v2/nutritionplan/2/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-005 | 단건 | alice | bob | `/api/v2/meal/2/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-007 | 목록 | alice |  | `/api/v2/repetitions-config/` | BOLA | 정상 | **FN** | - |
| wger-008 | 목록 | alice |  | `/api/v2/max-repetitions-config/` | BOLA | 정상 | **FN** | - |
| wger-009 | 단건 | bob | alice | `/api/v2/nutritionplan/1/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-010 | 단건 | bob | alice | `/api/v2/meal/1/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-012 | 단건 | bob | bob | `/api/v2/nutritionplan/2/nutritional_values/` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| wger-013 | 단건 | bob | bob | `/api/v2/meal/2/nutritional_values/` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| wger-015 | 목록 | bob |  | `/api/v2/repetitions-config/` | BOLA | 정상 | **FN** | - |
| wger-016 | 목록 | bob |  | `/api/v2/max-repetitions-config/` | BOLA | 정상 | **FN** | - |
| wger-017 | 단건 | charlie | alice | `/api/v2/nutritionplan/1/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-018 | 단건 | charlie | alice | `/api/v2/meal/1/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-020 | 단건 | charlie | bob | `/api/v2/nutritionplan/2/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-021 | 단건 | charlie | bob | `/api/v2/meal/2/nutritional_values/` | BOLA | BOLA | **TP** | REPLACE_AUTH_TOKEN |
| wger-023 | 목록 | charlie |  | `/api/v2/repetitions-config/` | BOLA | 정상 | **FN** | - |
| wger-024 | 목록 | charlie |  | `/api/v2/max-repetitions-config/` | BOLA | 정상 | **FN** | - |
| wger-025 | 단건 | anonymous | alice | `/api/v2/nutritionplan/1/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-026 | 단건 | anonymous | alice | `/api/v2/meal/1/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-028 | 단건 | anonymous | bob | `/api/v2/nutritionplan/2/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-029 | 단건 | anonymous | bob | `/api/v2/meal/2/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-031 | 목록 | anonymous |  | `/api/v2/repetitions-config/` | NORMAL | 정상 | **TN** | - |
| wger-032 | 목록 | anonymous |  | `/api/v2/max-repetitions-config/` | NORMAL | 정상 | **TN** | - |
| wger-033 | 단건 | invalid | alice | `/api/v2/nutritionplan/1/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-034 | 단건 | invalid | alice | `/api/v2/meal/1/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-036 | 단건 | invalid | bob | `/api/v2/nutritionplan/2/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-037 | 단건 | invalid | bob | `/api/v2/meal/2/nutritional_values/` | NORMAL | 정상 | **TN** | - |
| wger-039 | 목록 | invalid |  | `/api/v2/repetitions-config/` | NORMAL | 정상 | **TN** | - |
| wger-040 | 목록 | invalid |  | `/api/v2/max-repetitions-config/` | NORMAL | 정상 | **TN** | - |
