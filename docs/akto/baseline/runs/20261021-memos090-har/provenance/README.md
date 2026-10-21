# memos 0.9.0 케이스별 Akto 재현 — 실행 코드 (provenance)

팀의 **케이스별 컬렉션(HAR 1건 = 컬렉션 1개)** 방식으로 memos 0.9.0 **36케이스**를 돌려 BOLA 탐지를 재현하는 코드. (기존 memos 5템플릿 실험은 Burp 뭉치기였음 → wger에서 수집 방식이 결과를 바꾼 걸 확인했기에, 같은 **HAR 케이스별**로 다시 검증.)

## 무엇을 보나

- 36케이스 = **18 단건**(`GET /api/memo/{id}`) + **18 목록**(`GET /api/memo?creatorId=&visibility=`)
- **gold BOLA 8건은 전부 목록형**(남의 `creatorId`로 비공개 메모 유출: alice→bob, bob→alice, anonymous→둘 다)
- 질문: HAR 케이스별 + 5템플릿으로 돌리면 이 목록 BOLA가 잡히나? (팀 3템플릿·Burp에선 전부 Skip이었음)

## 구성

| 파일 | 역할 |
|---|---|
| `prepare.py` | 1단계: memos 0.9.0 기동 + fixture(쿠키 세션) + 36케이스 HAR/role 생성 |
| `run.py` | 2단계: 케이스별 컬렉션 → HAR 업로드 → role 세팅(**Cookie 헤더**) → 테스트 → 결과수집 (Akto REST API) |
| `score.py` | 3단계: 채점(팀 pr22 규칙) → 정밀도/재현율 + results.csv |
| `akto-config.json` | Akto 접속 설정 (토큰 비운 버전 — '인증' 참고) |
| `cases.jsonl` | 팀 데이터셋의 Memos 36케이스 (`docs/dataset/validation-2026-10-06/cases.jsonl`에서 추출) |
| `private/` | 실행 중 생성 (세션쿠키·HAR·판정) — '공유' 참고 |

## memos가 wger와 다른 점 (중요)

| | wger | **memos** |
|---|---|---|
| 인증 | `Authorization: Token` | **쿠키 세션** (signup/signin → Set-Cookie) |
| role 세팅 | — | role에 **`Cookie` 헤더** 넣음 |
| removeAuth 회피 | 공격자=제3자 토큰 | same-principal은 **무해한 쿠키 덧붙임**, anonymous는 seed 그대로(헤더 제거) |
| fixture | alice/bob/charlie 토큰 | **alice(HOST)/bob(USER) 세션쿠키** + 메모 6개 |

## 사전 준비 / 인증

1. Docker Desktop 실행
2. Akto 1.85.6 실행 중 (`http://localhost:9091`)
3. Akto에 Test Role `ATTACKER_TOKEN_ALL` 존재 (값은 run.py가 케이스마다 **Cookie 헤더로** 자동 교체)
4. **인증값 → `akto-config.json`** (★ API 키 아님, **대시보드 로그인 토큰**)
   - 로그인된 브라우저 F12 → Network → 아무 `/api/` 요청 → Copy as cURL (bash)
   - `-H 'access-token: eyJ...'` → `"access_token"` / `-b '...'` 전체 → `"cookie"` / `-H 'account: 1000000'` → `"account"`
   - `"api_key"`는 비움(Burp 토큰 등은 403). 로그인 토큰 ~2h 후 만료 → 403 뜨면 다시 떠서 갱신 후 `run.py` 재실행(이어서).

## 실행 (PowerShell)

```powershell
cd <이 폴더>
python prepare.py        # memos 0.9.0 기동 + private/ 에 36케이스 HAR/role 생성 (Akto/토큰 불필요)
# akto-config.json 에 access_token / cookie 채우기
python run.py            # 36케이스 순차 실행 (약 10~12분)
python score.py          # 채점 -> 정밀도/재현율 + results.csv
```

정리: `docker rm -f apeye-memos090-har`

## 템플릿 5종 (`akto-config.json` `"templates"`)

```
ADD_USER_ID / FUZZ_USER_ID / REPLACE_AUTH_TOKEN          (Akto 내장 3)
PARAMETER_POLLUTION_CUSTOM_1792114462                    (커스텀)
REPLACE_AUTH_TOKEN_OLD_VERSION_CUSTOM_1792114320         (커스텀)  * id 뒤 숫자는 인스턴스마다 다름
```
커스텀 2종은 Akto에 import돼 있어야 함(wger 실험 때 쓴 것과 동일 id).

## 공유

- [공유 가능] `../results-json/`(만들 경우), `../results.csv/.md`, `private/*/completed.json` (토큰 없음)
- [공유 금지] `private/*/traffic.har`(세션쿠키 포함), `private/*/role-private.json`, `private/fixture-private.json`, 채운 `akto-config.json`

## 참고

- 포트: memos = `15230` (wger 18762 와 안 겹침)
- 결과를 Akto REST API로 읽어 Mongo 접속 불필요(팀 원본은 Mongo 직접 조회 — 읽는 통로만 다르고 판정 규칙은 pr22로 동일).
