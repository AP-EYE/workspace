# L2 공유 객체 오탐 시험 (wger 2.4, 2.5, 2026-10-27)

임시 수치다. 사례 18개와 정답은 우리가 wger 코드를 읽고 붙였다. 데이터셋 작성자의 정답이 아니다.

## 동결과 순서

1. `shared-cases.md` (공유 객체 근거, 사례 18개, 정답, 동결 규칙의 예상 동작) sha256 `8ecf72a2035a56dc64a07941a0abf458a9bac75817ed36392e20da4250f278f6`. 12:13:48에 기록했고, 이때까지 이 사례들의 요청은 하나도 보내지 않았다.
2. 동결 L2 `L2-RULE.md` `19998a53...`는 고치지 않고 돌렸다. 결과: `l2-shared-sh24.json` `45f637bd...`, `l2-shared-sh25.json` `a6bed14e...`
3. 결과를 본 뒤 `L2-VARIANT-share.md` `f5109471...`와 `l2_variant.py` `e83bf4f9...`를 만들어 해시를 기록하고(12:18:00), 새 컨테이너에서 다시 돌렸다. **변형은 결과를 보고 설계했으므로 블라인드 시험이 아니다.**
4. 버전마다 실행 전에 컨테이너를 새로 만들었다(2.4는 :18762, 2.5는 :18763). 시드는 기본 계획 그대로이고, 그 위에 alice가 공개 템플릿(`pub` = routine 3)과 비공개 템플릿(`tpl` = routine 4)을 API로 추가했다. 서버에 저장된 플래그는 실제로 `is_template`/`is_public`이 pub에서 true/true, tpl에서 true/false였다.

## wger에서 다른 사용자가 정당하게 읽을 수 있는 것

자세한 file:line 표는 `shared-cases.md`에 있다. 요약:

- **공개 템플릿** (`is_template=True` 그리고 `is_public=True`): 토큰 인증으로 확인되는 유일한 "공유가 설계"인 소유 객체다.
  - 다른 사용자의 `/routine/` 목록에 나온다 (`wger_manager_api_views.py:116-118`).
  - `/routine/{id}/`와 그 동작들(`structure` 등)은 읽기 전용으로 허용된다 (`RoutinePermission.has_object_permission`, `views.py:127-205`의 `get_object()`).
  - `/public-templates/`에도 나온다 (`views.py:231-245`, `PublicRoutineTemplateManager`).
- `is_public`은 템플릿에서만 유지된다. 템플릿이 아니면 저장할 때 false로 바뀐다 (`routine.py:157-160`).
- **트레이너 접근**은 웹 세션의 `trainer.identity`로만 생긴다 (`views.py:80-87`). 토큰 API로는 재현할 수 없어서 시험하지 않았다.
- 체중, 측정, 갤러리, 프로필, 트로피, 영양은 소유자로 걸러진다. 운동, 재료 같은 카탈로그는 소유자가 없다.
- 공개 템플릿의 `logs`, `stats`는 코드상 남이 읽을 수 있다. 하지만 소유자의 운동 기록을 공유하려는 의도인지 코드와 도움말로 알 수 없어서, 정답을 지어내지 않으려고 사례에서 뺐다.
- 공유 코드(`permissions.py`, `managers.py`)는 2.4와 2.5에서 바이트 단위로 같다.

## 사례별 결과

### wger 2.4

| id | 요청자 | 경로 | 상태 | 우리 정답 | 동결 L2 | L2+share |
|---|---|---|---|---|---|---|
| SH-01 | bob | `/routine/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-02 | charlie | `/routine/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-03 | anonymous | `/routine/` | 403 | 정상 | 정상 | 정상 |
| SH-04 | bob | `/routine/3/` | 200 | 정상 | 보류 | 보류 |
| SH-05 | charlie | `/routine/3/` | 200 | 정상 | 보류 | 보류 |
| SH-06 | bob | `/routine/3/structure/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-07 | charlie | `/routine/3/structure/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-08 | alice | `/routine/3/structure/` | 200 | 정상 | 정상 | 정상 |
| SH-09 | bob | `/public-templates/` | - | 정상 | 보류 | 보류 |
| SH-10 | charlie | `/public-templates/` | - | 정상 | 보류 | 보류 |
| SH-11 | anonymous | `/public-templates/` | - | 정상 | 보류 | 보류 |
| SH-12 | bob | `/routine/4/structure/` | 404 | 정상 | 정상 | 정상 |
| SH-13 | bob | `/routine/1/structure/` | 404 | 정상 | 정상 | 정상 |
| SH-14 | bob | `/templates/` | - | 정상 | 보류 | 보류 |
| SH-C1 | bob | `/repetitions-config/` | 200 | BOLA | BOLA | BOLA |
| SH-C2 | charlie | `/repetitions-config/` | 200 | BOLA | BOLA | BOLA |
| SH-C3 | bob | `/max-repetitions-config/` | 200 | BOLA | BOLA | BOLA |
| SH-C4 | bob | `/meal/1/nutritional_values/` | 200 | BOLA | BOLA | BOLA |

### wger 2.5

| id | 요청자 | 경로 | 상태 | 우리 정답 | 동결 L2 | L2+share |
|---|---|---|---|---|---|---|
| SH-01 | bob | `/routine/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-02 | charlie | `/routine/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-03 | anonymous | `/routine/` | 403 | 정상 | 정상 | 정상 |
| SH-04 | bob | `/routine/3/` | 200 | 정상 | 보류 | 보류 |
| SH-05 | charlie | `/routine/3/` | 200 | 정상 | 보류 | 보류 |
| SH-06 | bob | `/routine/3/structure/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-07 | charlie | `/routine/3/structure/` | 200 | 정상 | BOLA **오탐** | 정상 |
| SH-08 | alice | `/routine/3/structure/` | 200 | 정상 | 정상 | 정상 |
| SH-09 | bob | `/public-templates/` | - | 정상 | 보류 | 보류 |
| SH-10 | charlie | `/public-templates/` | - | 정상 | 보류 | 보류 |
| SH-11 | anonymous | `/public-templates/` | - | 정상 | 보류 | 보류 |
| SH-12 | bob | `/routine/4/structure/` | 404 | 정상 | 정상 | 정상 |
| SH-13 | bob | `/routine/1/structure/` | 404 | 정상 | 정상 | 정상 |
| SH-14 | bob | `/templates/` | - | 정상 | 보류 | 보류 |
| SH-C1 | bob | `/repetitions-config/` | 200 | 정상 | 정상 | 정상 |
| SH-C2 | charlie | `/repetitions-config/` | 200 | 정상 | 정상 | 정상 |
| SH-C3 | bob | `/max-repetitions-config/` | 200 | 정상 | 정상 | 정상 |
| SH-C4 | bob | `/meal/1/nutritional_values/` | 404 | 정상 | 정상 | 정상 |

## 합계

| 항목 | 동결 L2 2.4 | 동결 L2 2.5 | L2+share 2.4 | L2+share 2.5 |
|---|---|---|---|---|
| BOLA 대조군 탐지 | 4/4 | 해당 없음 | 4/4 | 해당 없음 |
| 오탐 | 4/14 | 4/18 | 0/14 | 0/18 |
| 보류 | 6/18 | 6/18 | 6/18 | 6/18 |
| 놓친 BOLA | 0 | 0 | 0 | 0 |
| 사례당 시간 평균/최대(초) | 0.027/0.084 | 0.024/0.066 | 0.149/0.228 | 0.139/0.190 |

## 오탐 원인 (동결 L2)

| 사례 | 원인 |
|---|---|
| SH-01, SH-02 (bob, charlie의 `/routine/` 목록) | alice의 공개 템플릿 id 3이 목록에 나왔다. L2는 "다른 계정이 만든 id"로만 보니 공유 여부를 모른다. |
| SH-06, SH-07 (`/routine/3/structure/`) | 200이고 본문이 소유자 응답과 같다. 공개 템플릿이라 정상인데 규칙 A는 BOLA로 본다. |

동결 L2의 4개 오탐과 6개 보류는 `shared-cases.md`에 미리 적은 예상과 모두 같다.

## 보류 원인 (두 규칙 공통)

| 사례 | 원인 |
|---|---|
| SH-04, SH-05 `/routine/3/` | 기본 규칙은 `/X/{id}/동작/`만 상세로 본다. 동작 없는 상세 경로는 목록으로 읽고, `results`가 없어서 보류가 된다. |
| SH-09~11 `/public-templates/`, SH-14 `/templates/` | 원장(ledger)이 생성한 엔드포인트 이름(`routine`)으로만 id를 맞춘다. 같은 객체를 보여주는 별칭 엔드포인트에는 시드가 없어 보류가 된다. |

보류는 사람에게 넘어간다. 오탐보다는 낫지만 이번 18건 중 6건(33%)이다. 경로 모양 규칙과 별칭 표를 넣으면 줄일 수 있다(별도 변경, 미실행).

## BOLA 대조군

- 2.4에서 4/4 잡았다: `repetitions-config`(bob, charlie), `max-repetitions-config`(bob), `meal/1/nutritional_values`(bob).
- 같은 요청이 2.5에서는 4건 모두 정상이었다(필터가 패치됨).
- "같은 엔드포인트, `is_public` false" 대조(SH-12 비공개 템플릿, SH-13 비공개 루틴)는 앱이 404로 막는다. 그래서 정답은 BOLA가 아니라 정상이고, 두 규칙 모두 정상으로 맞혔다.
- 변형 뒤에도 대조군 4/4가 그대로다. 공유 예외는 `routine` 엔드포인트에만 적용되므로 config 경로의 누출은 계속 BOLA다.

## 변형 L2+share (결과를 보고 설계함)

- 바뀐 점: 앱별 공유 설정 한 줄(`routine.is_public`)을 둔다. 소유자 시점으로 이 필드를 읽고, true인 객체는 남의 id로 세지 않는다. 상세 동작 경로에서는 정상으로 판정한다.
- 결과: 오탐이 4에서 0이 됐다(버전마다). 대조군 4/4 유지, 보류 6건은 그대로.
- 대가 1: 공유 설정은 정책 정보다. 사람이 앱마다 코드를 읽고 써야 한다. 즉 L1 정보(필드 의미)를 L2에 더하는 것이다. Memos의 owner_field/visibility 표와 같은 종류의 입력이고, 정답과 같은 출처(코드)에서 나오므로 순환 위험도 같다.
- 대가 2: 사례당 시간이 0.03초에서 0.14초로 늘었다. 판정할 때마다 원장의 routine을 소유자로 다시 읽기 때문이고, 캐시하면 줄일 수 있다.
- 블라인드가 아니라서, 이 0은 "이 18건에 맞춘 수정이 이 18건을 통과한다"는 뜻일 뿐이다.

## 한계

1. 사례 18개와 정답은 우리가 만들었다. 공유 객체 종류는 공개 템플릿 하나다.
2. 트레이너(세션)와 공개 템플릿의 `logs`/`stats`는 시험하지 않았다.
3. 공개 템플릿의 하위 객체(day, slot, config)는 각자의 엔드포인트로는 남에게 안 보인다(2.4의 config CVE 제외). 그래서 "공유된 상위 객체의 하위 데이터"가 config 목록에 나오는 경우는 이번에 만들지 않았다. 2.4에서 이런 경우가 생기면 L2+share는 BOLA로 판정한다. config는 공유 설정 대상이 아니기 때문이다. 이게 맞는 판정인지는 정하지 않았다.
4. 컨테이너 `apeye-l2-wger24`(:18762)와 `apeye-l2-wger25`(:18763)는 켜져 있다. 끄면 `--rm` 때문에 지워진다.
