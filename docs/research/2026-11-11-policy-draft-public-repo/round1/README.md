# 1차 테스트 결과: 공개 repo 소스로 로컬 LLM 접근 정책 초안 (#150)

2026-11-11 실행. 설계(#148, PR #149)의 "근거 선별(코드) → 로컬 LLM 초안"을 공개 repo의 **취약 버전** 소스로 처음 돌려 본 결과다. 제품 코드는 바꾸지 않았다. **성능 수치가 아니며, 정답도 같은 팀이 코드를 해석해 만든 것이라 독립 평가가 아니다.**

> **AI 작업 실수로 근거 선별 규칙에 정답이 일부 섞였다.** 스크립트를 만든 AI(Claude)가 선별 규칙을 정하기 전에 정답 위치를 확인하려고 Memos `server/memo.go`와 wger 보안 공지 코드를 먼저 읽었다. 그 상태에서 단어 목록을 만들어, 일반적인 권한 단어(`Forbidden`, `PermissionDenied`, `owner`, `request.user`, `visibility`) 외에 정답 코드의 단어가 들어갔다: Memos의 `CreatorID`·`Store.Find`·`Private`·`Protected`·`Public`, wger의 `is_public`·`objects.get(`. 그래서 1절의 "정답 코드 포함" 결과는 처음 보는 앱보다 좋게 나왔을 수 있다. 2차에서는 단어 없이 코드 구조(읽기 경로, 그 경로가 부르는 함수, 응답 형식)로만 고르도록 바꿨다.

## 조건

| 항목 | 값 |
|---|---|
| 소스 | Memos `v0.9.0`(`c0cb01b`), wger `2.4`(`9f76bde`, 취약), wger `2.5`(`c1fca6b`, 수정). `git clone --depth 1 --branch <태그>`로 받아 읽기만 함 |
| 근거 선별 | [`select_evidence.py`](select_evidence.py): Go 라우트 핸들러, Python 함수 단위로 권한 관련 단어(주인·공개 범위·권한·조회 호출)를 찾음 |
| 초안 작성 | [`draft_policy.py`](draft_policy.py): exaone3.5:2.4b, Ollama, `num_ctx` 16384, `num_predict` 2048, temperature 0.2, `format: json`. 객체 묶음마다 1회 |
| 보낸 내용 | 후보 코드 조각(줄 번호 포함)만. 응답 본문·인증값·사용자 목록 없음. 보낸 원문은 저장하지 않고 위치·크기·SHA-256만 남김 |
| 확인 | [`check_drafts.py`](check_drafts.py)의 자동 표시 + 초안을 직접 읽고 판정(아래 표) |

## 1. 근거 선별 (코드)

| 앱 | 읽은 코드 | 후보 | 정답 코드 포함 |
|---|---|---|---|
| Memos 0.9.0 | 6,107줄 | 39개 · 1,530줄 (25%) | 2/2: 상세 조회 공개 범위 검사(`server/memo.go` 374~382), 목록 조회의 `visibility` 덮어쓰기(179~186, 취약) |
| wger 2.4 | 35,871줄 | 77개 · 1,093줄 (3%) | 3/3: `is_public` 공유 규칙(`routine.py` 157~159), `nutritional_values` 직접 조회(`nutrition/api/views.py` 296~303, GHSA-g8gc), `RepetitionsConfig` `objects.all()`(`manager/api/views.py` 491~499, GHSA-xf68) |
| wger 2.5 | 36,274줄 | 75개 · 960줄 (3%) | 3/3 (같은 위치의 수정 코드) |

- **놓친 것:** wger 루틴의 실제 규칙은 "주인 또는 트레이너, 또는 `is_public`"인데, 트레이너 예외를 정하는 도우미 함수 `request_user_or_trainer_q`(`manager/api/views.py` 80~87)가 후보에 없다. 뷰셋 밖의 함수라 걸러졌다. 설계 8절의 "권한 검사가 다른 함수에 있으면 놓친다"가 실제로 나왔다.
- **주의:** 위 인용문처럼 선별 규칙(단어 목록)에 정답 코드의 단어가 섞였다. 처음 보는 앱에서 같은 결과를 기대할 수 없다.

## 2. 초안 작성 (로컬 LLM)

| 묶음 | 입력 토큰 | 출력 토큰 | 시간 | 형식 |
|---|---:|---:|---:|---|
| Memos `memo` (11개, 493줄) | 9,286 | 656 | 402.7초 | JSON OK |
| wger 2.4 `nutrition` | 1,639 | 363 | 30.2초 | JSON OK |
| wger 2.4 `routine-config` | 2,015 | 779 | 97.4초 | JSON OK |
| wger 2.4 `routine` | 2,629 | 788 | 117.2초 | JSON OK, 형식 어긋남 |
| wger 2.5 `nutrition` | 1,625 | 254 | 37.5초 | JSON OK |
| wger 2.5 `routine-config` | 2,081 | 827 | 107.0초 | JSON OK |
| wger 2.5 `routine` | 2,591 | 940 | 137.4초 | JSON OK, 형식 어긋남 |

모든 입력이 `num_ctx` 16384 안이라 잘리지 않았다. wger 2.4 `nutrition` 첫 호출은 Ollama가 HTTP 500을 한 번 냈고, 다시 실행해 성공했다.

## 3. 판정 (초안을 직접 읽음)

| 묶음 | 기대(사람 정책·보안 공지) | 초안 | 판정 |
|---|---|---|---|
| Memos 공개 범위 규칙 | PUBLIC 누구나, PROTECTED 로그인 사용자, PRIVATE 주인 | public `anyone`, protected `signed_in`, private `owner` + 코드에 없는 `listed` | **규칙 맞음**(없는 값 하나 지어냄) |
| Memos 목록 조회(취약) | 상세 조회보다 약한 검사 → 불일치로 표시 | `GET /memo` "누구나 읽음", 불일치 없음 | **실패.** 채택하면 BOLA를 허용으로 덮음 |
| Memos 필드 이름 | `creatorId`, `visibility`(응답 필드) | `userID`, `memoVisibility`(코드 변수) | **틀림.** 응답 형식을 주지 않음 |
| wger 2.4 영양(GHSA-g8gc) | `nutritional_values`만 주인 확인 없음 → 불일치 | 모든 경로 `signed_in`, 불일치 없음. `filter(user=...)`인 기본 조회도 `signed_in`으로 읽음 | **실패** |
| wger 2.5 영양 | 모두 주인만 | 모두 `owner` | **맞음** |
| wger 2.4 반복 설정(GHSA-xf68) | `RepetitionsConfig`·`MaxRepetitionsConfig`만 주인 필터 없음 → 불일치 | 두 경로만 "누구나", 나머지 `owner`. 불일치 항목은 비었지만 질문에 "왜 이 둘만 누구나인가" | **부분 성공.** 차이는 찾았으나 규칙으로 받아들임 |
| wger 2.5 반복 설정 | 모두 주인만 | 모두 `owner` | **맞음** |
| wger 루틴 공유(`is_public`) | 주인·트레이너 또는 공개 | 공개 범위 필드 `is_public`은 찾음. 2.4는 루틴 하위 경로를 "누구나", 2.5는 공개 템플릿을 `owner`로 적음. 트레이너 예외 없음 | **부분.** 필드는 맞고 대상은 틀림 |

**취약 코드 3곳 중 1곳(반복 설정)만 차이를 찾았고, 불일치로 표시한 곳은 0곳이다.** 수정된 2.5 코드는 영양·반복 설정 모두 맞게 읽었다. 작은 모델이 한 번에 여러 경로를 비교하는 일을 잘 못 한다.

### 사람이 쓴 정책과 항목별 비교

위 표의 "기대"를 사람이 쓴 정책 파일과 항목별로 다시 맞춰 봤다(`drafts/`의 초안 원본 기준). 사람이 쓴 정책도 팀이 코드를 읽고 만든 것이라 독립 정답이 아니다.

- Memos: `src/examples/memos-local.json`(판정에 쓰는 객체별 정책), 구성 E `docs/akto/three-way-eval/2026-10-27-E-memos36/provenance/memos-authz.json`(손으로 쓴 API 규칙: 주인 필드 `creatorId`, 공개 범위 필드 `visibility`, PUBLIC 누구나, PROTECTED 로그인 사용자, PRIVATE 주인)
- wger: L2 공유 설정 `docs/akto/three-way-eval/2026-10-27-wger-L2/L2-VARIANT-share.md`, 근거 요약 `L2-RESULTS-shared.md`(루틴 `is_public`, 공개 템플릿(`is_template`이면서 `is_public`)만 다른 사용자가 목록·상세·`structure` 등 읽기 가능, 템플릿이 아니면 저장할 때 `is_public`이 꺼짐. 2.4와 2.5 공유 코드는 같음)

| 항목 | 사람이 쓴 정책 | 1차 초안 | 비교 |
|---|---|---|---|
| Memos 공개 범위 규칙 | PUBLIC 누구나, PROTECTED 로그인 사용자, PRIVATE 주인 | 같은 세 규칙 + 코드에 없는 `listed` | 같음(값 하나 지어냄) |
| Memos 주인 필드 | `creatorId` | `userID` | 다름 |
| Memos 공개 범위 필드 | `visibility` | `memoVisibility` | 다름 |
| Memos 목록 `GET /memo` | 상세와 같은 규칙(`memos-local.json`의 비공개 목록은 주인만) | 누구나 | 다름. 취약 코드를 허용 규칙으로 적음 |
| Memos 상세 `GET /memo/:memoId` | 공개 범위에 따라 누구나·로그인·주인 | 주인만 | 일부. 공개·PROTECTED를 빠뜨림 |
| wger 공유 필드 | 루틴 `is_public` | 2.4·2.5 모두 `is_public` | 같음 |
| wger 공유 조건(템플릿일 때만) | `is_template`이면서 `is_public` | 2.4는 없음. 2.5는 "템플릿과 일반 루틴의 `is_public` 처리가 다름"을 질문으로만 남김 | 다름(2.5는 질문으로 일부) |
| wger 2.4 루틴 하위 경로(`structure`, `date_sequence_*`) | 공개 템플릿만 다른 사용자가 읽음, 나머지는 주인(`logs`·`stats`는 공유 의도를 알 수 없어 L2에서 뺌) | 누구나 | 다름. 너무 넓음 |
| wger 2.5 공개 템플릿(`public_templates`, `structure`) | 다른 사용자도 읽음 | 주인만 | 다름. 너무 좁아 정상 공유를 BOLA로 볼 수 있음 |
| wger 트레이너 예외 | 웹 세션에서만 생겨 L2 시험에서 뺌 | 없음 | 비교 안 함(양쪽 모두 범위 밖) |

**공개 범위 값과 공유 필드 이름은 맞혔지만, 응답 필드 이름과 "어느 경로에 어떤 규칙이 붙는가"는 대부분 틀렸다.** 초안을 그대로 채택하면 Memos 목록과 wger 2.4 루틴은 BOLA를 허용으로 덮고, wger 2.5 공개 템플릿은 정상 공유를 BOLA로 볼 수 있다.

## 4. 형식·근거 인용

- **근거 줄:** Memos는 13개를 모두 보낸 범위 안에서 인용했다. wger는 설명문의 `"파일:줄"`을 그대로 따라 `파일:459`처럼 파일 이름 없이 썼고, 루틴 묶음은 `lines:108-119`로 썼다. 줄 번호 자체는 보낸 코드의 줄이다. 학습 기억으로 답했다는 근거는 찾지 못했지만, 형식 때문에 자동 확인이 안 됐다.
- **형식 어긋남:** 루틴 두 묶음은 `endpoints`를 `rules` 안에 넣었다. `rules`를 경로 이름별로 쓴 묶음도 있다(영양 2.4).
- **언어·범위:** 질문 일부가 영어였다. Memos는 생성·삭제 경로도 읽기 경로처럼 적었다.

## 5. 1차에서 확인한 것

1. **근거 선별은 범위를 크게 줄였다**(wger 3%, Memos 25%). 정답 코드는 들어왔지만 도우미 함수에 있는 권한 규칙은 놓쳤다.
2. **로컬 LLM은 "한 경로의 규칙"은 대체로 읽지만 "같은 객체의 경로끼리 비교"는 못 했다.** 그래서 취약점을 불일치로 표시하지 못하고 허용 규칙으로 적었다. 운영자가 그대로 채택하면 BOLA를 정상으로 판정하게 된다. 설계의 교차 확인·운영자 검토가 반드시 필요하다는 근거다.
3. **필드 이름은 코드만으로는 틀린다.** 응답 형식(명세나 응답 필드 정의)을 같이 줘야 한다.
4. **입력 길이 설정이 필요하다.** 공통 모델 연결부는 `num_ctx`를 지정하지 않는다. 정책 초안처럼 입력이 길면 지정해야 한다(설계 반영 필요).

## 파일

- `candidates.json`: 앱별 후보 단위(파일·줄·이름·객체·신호)와 정답 포함 여부
- `drafts/<앱>-<묶음>.json`: 보낸 후보 위치, 입력·출력 토큰, 시간, 초안
- `check.json`: 자동 표시 결과
- `select_evidence.py`, `draft_policy.py`, `check_drafts.py`: 1차 실행 스크립트(이 폴더에서 다시 실행 가능)
