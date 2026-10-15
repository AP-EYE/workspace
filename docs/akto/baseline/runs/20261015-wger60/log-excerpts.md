# 실제 실행 로그 발췌와 캡처 대응

저장된 Akto 결과에서 아래 필드만 발췌했다. 인증 헤더와 토큰은 제외했고, 오류 문구와 응답 본문은 원본 그대로다. `vulnerable: false`만으로 정상이라고 판단하지 않으며, 검사 메시지가 없고 선택 실패 오류가 있으면 미검사다.

## 기존 확장 실험 W24-LIST-049

```json
{
  "case_id": "W24-LIST-049",
  "method": "GET",
  "path": "/api/v2/repetitions-config/",
  "operation": "LIST",
  "derived_gold_label": "BOLA",
  "parent_state": "COMPLETED",
  "run_id": "6ac9e436214d6928f8efb8a1",
  "result_id": "6ac9e4412f315f3d4f95633a",
  "template_id": "REPLACE_AUTH_TOKEN",
  "raw_errors": [
    "Request API failed to satisfy api_selection_filters block, skipping execution",
    "\ndetailed reason for skipping execution:\n\nprivate_variable_context:"
  ],
  "replay_message_present": false,
  "replay_http_status": null,
  "raw_vulnerable_flag": false,
  "interpretation": "NOT_SELECTED",
  "source_relative_to_project": "local-materials/akto-baseline-20261010-full/runs/W24-LIST-049/r1/mongo-evidence.json",
  "source_sha256": "22b705f446c1c76194ba04504498b6fdddc323a216e0887a578e6190dc3f0941"
}
```

## 기존 확장 실험 W24-NUTR-049

```json
{
  "case_id": "W24-NUTR-049",
  "method": "GET",
  "path": "/api/v2/nutritionplan/49/nutritional_values/",
  "operation": "DETAIL",
  "derived_gold_label": "BOLA",
  "parent_state": "COMPLETED",
  "run_id": "6ac9e44e214d6928f8efb9ef",
  "result_id": "6ac9e45c2f315f3d4f9563c3",
  "template_id": "REPLACE_AUTH_TOKEN",
  "raw_errors": [],
  "replay_message_present": true,
  "replay_http_status": 200,
  "raw_vulnerable_flag": true,
  "interpretation": "EXECUTED",
  "source_relative_to_project": "local-materials/akto-baseline-20261010-full/runs/W24-NUTR-049/r1/mongo-evidence.json",
  "source_sha256": "3702392a01dece36ddaad336daa38cbc87f5310168f18dc60bda8ed9c98b75c6"
}
```

## 공식 사례 wger-004

```json
{
  "case_id": "wger-004",
  "gold_label": "BOLA",
  "run_id": "6ad05de15dde0558c4c22327",
  "summary_id": "6ad05df16746f000abe0a548",
  "raw_sha256": "762d4daf16895a4bc1dcd1c0f2171fdce06122be39d740b78567d7e20c49e2b7",
  "template_result": {
    "template_id": "REPLACE_AUTH_TOKEN",
    "result_id": "6ad05df2af5e0a3a7486ade0",
    "stage": "ALERT",
    "errors": [],
    "replay_message_present": true,
    "actual": {
      "method": "GET",
      "path": "/api/v2/nutritionplan/2/nutritional_values/",
      "authorization_present": true,
      "authenticated_principal": "alice",
      "response_status": 200,
      "response_body": {
        "energy": 222.0,
        "protein": 22.2,
        "carbohydrates": 22.2,
        "carbohydrates_sugar": 1.0,
        "fat": 22.2,
        "fat_saturated": 1.0,
        "fiber": 1.0,
        "sodium": 1.0
      },
      "matches_official_requester_and_response": true
    },
    "raw_vulnerable": true,
    "start_timestamp_utc": 1792040434,
    "end_timestamp_utc": 1792040434
  }
}
```

[전체 사례 근거](evidence/cases/wger-004.json)

## 공식 사례 wger-007

```json
{
  "case_id": "wger-007",
  "gold_label": "BOLA",
  "run_id": "6ad05dfe5dde0558c4c22362",
  "summary_id": "6ad05e086746f000abe0ec7b",
  "raw_sha256": "dfa5afc2117764916dd706774e1d9871c78322490dbab195a754ec79135089b2",
  "template_result": {
    "template_id": "REPLACE_AUTH_TOKEN",
    "result_id": "6ad05e09af5e0a3a7486ae24",
    "stage": "NOT_SELECTED",
    "errors": [
      "Request API failed to satisfy api_selection_filters block, skipping execution",
      "\ndetailed reason for skipping execution:\n\nprivate_variable_context:"
    ],
    "replay_message_present": false,
    "actual": null,
    "raw_vulnerable": false,
    "start_timestamp_utc": 1792040457,
    "end_timestamp_utc": 1792040457
  }
}
```

[전체 사례 근거](evidence/cases/wger-007.json)

## 공식 사례 wger-001

```json
{
  "case_id": "wger-001",
  "gold_label": "NORMAL",
  "run_id": "6ad05dd85dde0558c4c222f1",
  "summary_id": "6ad05de26746f000abe0a45c",
  "raw_sha256": "36befde94c9d0a59154f4bf9a6c6761b07630bc2e311860236483eb0bf6ae498",
  "template_result": {
    "template_id": "REPLACE_AUTH_TOKEN",
    "result_id": "6ad05de4af5e0a3a7486ad97",
    "stage": "ALERT",
    "errors": [],
    "replay_message_present": true,
    "actual": {
      "method": "GET",
      "path": "/api/v2/nutritionplan/1/nutritional_values/",
      "authorization_present": true,
      "authenticated_principal": "alice",
      "response_status": 200,
      "response_body": {
        "energy": 111.0,
        "protein": 11.1,
        "carbohydrates": 11.1,
        "carbohydrates_sugar": 1.0,
        "fat": 11.1,
        "fat_saturated": 1.0,
        "fiber": 1.0,
        "sodium": 1.0
      },
      "matches_official_requester_and_response": true
    },
    "raw_vulnerable": true,
    "start_timestamp_utc": 1792040420,
    "end_timestamp_utc": 1792040420
  }
}
```

[전체 사례 근거](evidence/cases/wger-001.json)

## 공식 사례 wger-044

```json
{
  "case_id": "wger-044",
  "gold_label": "NORMAL",
  "run_id": "6ad05e2f5dde0558c4c223d0",
  "summary_id": "6ad05e3a6746f000abe17b0c",
  "raw_sha256": "ec38843a0e734996283176decbcda0a93ccc031f8d0fa9929f28d1844ac869fc",
  "template_result": {
    "template_id": "REPLACE_AUTH_TOKEN",
    "result_id": "6ad05e3aaf5e0a3a7486aeb0",
    "stage": "NO_ALERT",
    "errors": [],
    "replay_message_present": true,
    "actual": {
      "method": "GET",
      "path": "/api/v2/nutritionplan/2/nutritional_values/",
      "authorization_present": true,
      "authenticated_principal": "alice",
      "response_status": 404,
      "response_body": {
        "detail": "No NutritionPlan matches the given query."
      },
      "matches_official_requester_and_response": true
    },
    "raw_vulnerable": false,
    "start_timestamp_utc": 1792040506,
    "end_timestamp_utc": 1792040506
  }
}
```

[전체 사례 근거](evidence/cases/wger-044.json)

[실제 화면 7장과 실행 ID 대응](screenshots.md) · [실험 조건과 해석 범위](sources-and-protocol.md)
