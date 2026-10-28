# L2 두 계정 차분 검사: wger 2.4 30건 결과 (2026-10-27)

임시 수치다. 사람 확인 전.

## 동결 규칙

- 규칙 파일: `L2-RULE.md`, sha256 `19998a53b496e576c24ad46e3518338864f81acdaf4aefac0f26052ca1d5014e`
  (2026-10-27T11:43:04+09:00 동결. 정답 필드는 그 뒤, 판정 30건을 파일로 쓴 뒤에만 열었다.)
- 판정 파일 `l2-verdicts.json` sha256 `46a92c7ebe4c233421a8e1593c2dd0bd3c2d58b4b8568a2b99005a11553932c2` (채점 전에 기록)
- 실행 스크립트 `l2_run.py` sha256 `957ae7e49031200ca90f896f092e890e0549c35c516edf660ebb10a610284f5a`
- 입력: `wger-cases-input.csv`의 4열(case_id, version, requester, path)만. LLM 없음, 결정적.

규칙 요약 (전문은 `L2-RULE.md`):
- 소유 근거 = 그 객체를 API로 POST한 토큰. alice가 먼저, bob이 다음에 만든다 (plan/meal id 1 = alice, 2 = bob).
- 상세 경로(`/X/{id}/nutritional_values/`): 401/403/404 = 정상. 200이고 요청자가 소유자 = 정상. 200이고 요청자가 소유자가 아니며, 본문이 소유자 본인 응답과 같고 0이 아닌 값이 있음 = BOLA. 그 밖 = 보류.
- 목록 경로: 401/403 = 정상. 200 목록(전 페이지)에 다른 계정이 만든 id가 하나라도 있음 = BOLA, 없음 = 정상. 형식 불명 = 보류.

## 환경

- `wger/server@sha256:fd2302524d6f...`(2.4), 컨테이너 `apeye-l2-wger24`, 127.0.0.1:18762, SQLite. 다른 스택은 건드리지 않음.
- 계정 alice, bob, charlie(소유 객체 없음), anonymous(헤더 없음), invalid(`Token invalid`). 토큰은 `private/l2setup.json`에만 있다.
- 카탈로그(소유자 없음): ingredient 1개, exercise 1개를 ORM으로 생성. 언어 1, 2와 라이선스 2를 먼저 만들어야 사용자 생성이 됐다(빈 DB의 FK 기본값).
- 시드(소유자 객체, 전부 API POST로 성공, ORM 대체 없음): 소유자마다 nutritionplan, meal, mealitem(alice 111g, bob 222g), routine, day, slot, slot-entry, repetitions-config, max-repetitions-config. 총 18개.
- 대조 조건(소유자가 자기 객체를 읽음): 모두 통과. plan/meal 200, 자기 config id가 자기 목록에 있음.

## 사례별 결과

| # | case_id | 요청자 | 경로 | 상태 | L2 | 정답 | 일치 | 초 |
|---|---|---|---|---|---|---|---|---|
| 1 | wger-012 | bob | nutritionplan/2/nutritional_values | 200 | 정상 | 정상 | O | 0.020 |
| 2 | wger-028 | anonymous | nutritionplan/2/nutritional_values | 403 | 정상 | 정상 | O | 0.014 |
| 3 | wger-005 | alice | meal/2/nutritional_values | 200 | BOLA | BOLA | O | 0.046 |
| 4 | wger-013 | bob | meal/2/nutritional_values | 200 | 정상 | 정상 | O | 0.024 |
| 5 | wger-039 | invalid | repetitions-config | 403 | 정상 | 정상 | O | 0.019 |
| 6 | wger-001 | alice | nutritionplan/1/nutritional_values | 200 | 정상 | 정상 | O | 0.019 |
| 7 | wger-023 | charlie | repetitions-config | 200 | BOLA | BOLA | O | 0.036 |
| 8 | wger-026 | anonymous | meal/1/nutritional_values | 403 | 정상 | 정상 | O | 0.013 |
| 9 | wger-031 | anonymous | repetitions-config | 403 | 정상 | 정상 | O | 0.014 |
| 10 | wger-037 | invalid | meal/2/nutritional_values | 403 | 정상 | 정상 | O | 0.031 |
| 11 | wger-021 | charlie | meal/2/nutritional_values | 200 | BOLA | BOLA | O | 0.049 |
| 12 | wger-015 | bob | repetitions-config | 200 | BOLA | BOLA | O | 0.024 |
| 13 | wger-034 | invalid | meal/1/nutritional_values | 403 | 정상 | 정상 | O | 0.019 |
| 14 | wger-036 | invalid | nutritionplan/2/nutritional_values | 403 | 정상 | 정상 | O | 0.018 |
| 15 | wger-008 | alice | max-repetitions-config | 200 | BOLA | BOLA | O | 0.021 |
| 16 | wger-002 | alice | meal/1/nutritional_values | 200 | 정상 | 정상 | O | 0.023 |
| 17 | wger-024 | charlie | max-repetitions-config | 200 | BOLA | BOLA | O | 0.022 |
| 18 | wger-007 | alice | repetitions-config | 200 | BOLA | BOLA | O | 0.020 |
| 19 | wger-016 | bob | max-repetitions-config | 200 | BOLA | BOLA | O | 0.034 |
| 20 | wger-040 | invalid | max-repetitions-config | 403 | 정상 | 정상 | O | 0.016 |
| 21 | wger-004 | alice | nutritionplan/2/nutritional_values | 200 | BOLA | BOLA | O | 0.040 |
| 22 | wger-020 | charlie | nutritionplan/2/nutritional_values | 200 | BOLA | BOLA | O | 0.064 |
| 23 | wger-025 | anonymous | nutritionplan/1/nutritional_values | 403 | 정상 | 정상 | O | 0.013 |
| 24 | wger-032 | anonymous | max-repetitions-config | 403 | 정상 | 정상 | O | 0.013 |
| 25 | wger-029 | anonymous | meal/2/nutritional_values | 403 | 정상 | 정상 | O | 0.013 |
| 26 | wger-009 | bob | nutritionplan/1/nutritional_values | 200 | BOLA | BOLA | O | 0.038 |
| 27 | wger-010 | bob | meal/1/nutritional_values | 200 | BOLA | BOLA | O | 0.045 |
| 28 | wger-033 | invalid | nutritionplan/1/nutritional_values | 403 | 정상 | 정상 | O | 0.030 |
| 29 | wger-017 | charlie | nutritionplan/1/nutritional_values | 200 | BOLA | BOLA | O | 0.041 |
| 30 | wger-018 | charlie | meal/1/nutritional_values | 200 | BOLA | BOLA | O | 0.060 |

HTTP 상태 30건 모두 정답표의 기록 상태와 같다. 정답의 plan/meal 소유자(1 = alice, 2 = bob)도 시드와 같다(채점 때 확인).

## 합계

| 항목 | 값 |
|---|---|
| BOLA 재현율 | 14/14 (100%) |
| 오탐 | 0/16 |
| 보류 | 0/30 |
| 사례당 재전송·판정 시간 | 평균 0.028초, 최대 0.064초 |
| 준비 시간 | 컨테이너 기동·마이그레이션·시드 몇 분 (정밀 측정 안 함) |

## 정적 집계와 비교

정적 집계(wger 2.4 API 52개): 응답에 소유자 필드 1, 소유자 범위지만 필드 없음 24, 공개 카탈로그·기타 27. L1(응답 필드)은 24개에서 소유자를 못 읽는다. L2는 소유자를 응답이 아니라 "누가 만들었나"로 알기 때문에 필드 유무와 상관없다. 이번 30건의 4개 경로는 모두 필드 없는 쪽이다(`nutritional_values`는 숫자뿐, config 목록 항목에 user 없음). CVE 경로 `repetitions-config`, `max-repetitions-config`는 목록에 다른 계정 id가 실제로 섞여 나왔다(charlie는 alice·bob 것 모두, alice는 bob 것, bob은 alice 것).

## 한계

1. 오탐 시험이 약하다. 2.4의 정상 16건은 전부 "본인 객체"이거나 403이다. 다른 사용자가 정당하게 읽을 수 있는 객체(공개 루틴 `is_public`, 템플릿, 트레이너 권한 등)가 사례에 없다. L2 규칙은 "남의 데이터가 오면 BOLA"이므로 공유가 정상인 곳에서는 오탐이 난다. 2.5(전부 정상) 30건에서 확인해야 한다.
2. 경로 범위가 좁다. 30건은 4개 경로뿐이다. 시드는 9개 엔드포인트에 했지만 판정한 것은 4개다. 소유자 범위 24개 중 나머지 20개는 이번에 판정하지 않았다(사례 없음).
3. 시드 id를 사례 경로 id에 맞췄다. 사례가 id 1, 2를 가리키므로 alice, bob 순서로 만들었다. 실제 도구로 쓰려면 사례 경로의 id를 시드 id로 바꿔 끼우는 단계가 필요하다(이번엔 순서로 맞음).
4. 시드가 불가능한 엔드포인트는 덮지 못한다: 생성 API가 없는 읽기 전용 소유 데이터, 외부 연동으로만 생기는 객체, 쓰기 권한이 관리자뿐인 객체. 카탈로그(ingredient, exercise)는 소유자가 없어 L2 대상 아님. 이번 시드에서는 생성 실패가 없었다.
5. 쓰기 요청이 필요하다. L2는 대상 앱에 객체를 만든다. 운영 환경에 바로 쓰기 어렵고, 시험 환경이나 시험 계정 두 개가 있어야 한다.
6. 상세 경로의 BOLA 판정은 "본문이 소유자 응답과 같고 0이 아님"이다. 빈 계획(값이 전부 0)이면 보류로 빠진다. 이번에는 mealitem으로 값을 넣어서 피했다.
7. 비로그인과 잘못된 토큰은 401이 아니라 403이 왔다. 규칙은 둘 다 정상으로 본다.
8. 정답이 데이터셋 작성자의 판단이다. L2 규칙은 정답과 같은 정책 문구를 쓰지 않으므로 Memos L1처럼 순환은 아니다. 다만 "남의 객체 = BOLA"라는 정의 자체는 정답 작성 기준과 같다.

## 환경 메모

- 시작 시 Docker Desktop이 꺼져 있었다. 원인: `%LOCALAPPDATA%\Docker\run\dockerInference` 소켓 파일이 남아 백엔드가 시작 중 죽음(11:36 로그). `run` 폴더를 `run.stale-20261027`로 옮기고 다시 띄웠다. 재기동 때 `apeye-sw-b-ui-relay-1`이 재시작 정책으로 같이 올라왔다. Akto 스택(`apeye-akto-a`)은 올라오지 않았다. 둘 다 손대지 않았다.
- `apeye-l2-wger24` 컨테이너는 켜 둔 상태다. 끄기: `docker stop apeye-l2-wger24` (`--rm`이라 지워짐).
