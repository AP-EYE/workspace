# wger 2.4 케이스별 Akto 재현 — 실행 코드 (provenance)

팀의 **케이스별 컬렉션(HAR 1건 = 컬렉션 1개)** 방식으로 wger 2.4 30케이스를 돌려 TP/FP/FN/TN + 정밀도/재현율을 재현하는 코드.

## 기대값 (2.4만 30케이스)

| | 값 |
|---|---|
| TP / FP / FN / TN / NA | 8 / 4 / 6 / 12 / 0 |
| 정밀도 / 재현율 | **66.7% / 57.1%** |

- 단건조회 BOLA 8건 = 탐지(TP) / 자기조회 4건 = 오탐(FP) / 목록조회 BOLA 6건 = 놓침(FN)
- 팀 pr22 집계는 목록 정상케이스를 "미검사(NA)"로 봐 TN 8 / NA 4 로 나오나, 이 러너는 "정상(TN)"으로 집계해 **TN 12 / NA 0**. 정밀도·재현율은 동일.
- 팀 전체 60케이스(2.4+2.5)는 2.5 자기조회 FP가 더해져 정밀도 50%, 2.4만이라 66.7%.

## 구성

| 파일 | 역할 |
|---|---|
| `prepare.py` | 1단계: wger 2.4 기동 + fixture + 30케이스 HAR/role 생성 |
| `run.py` | 2단계: 케이스별 컬렉션 → HAR 업로드 → role 세팅 → 테스트 → 결과수집 (Akto REST API) |
| `score.py` | 3단계: 채점(팀 pr22 규칙) → 정밀도/재현율 + results.csv |
| `akto-config.json` | Akto 접속 설정 (토큰 비운 버전 — 아래 '인증' 참고) |
| `cases.jsonl` | 팀 데이터 60케이스 정의 (이 중 2.4 30개만 사용) |
| `wger_bootstrap.py` · `wger_*_probe.py` | fixture 빌더 (팀 검증 코드) |
| `private/` | 실행 중 생성 (토큰·HAR·판정) — 아래 '공유' 참고 |

> 결과물(`results-json/`, `results.csv`, `results.md`)은 이 폴더 **상위**(run 폴더 최상위)에 있음.

## 사전 준비

1. Docker Desktop 실행
2. Akto 1.85.6 실행 중 (`http://localhost:9091`)
3. Akto에 Test Role `ATTACKER_TOKEN_ALL` 존재 (값은 run.py가 케이스마다 자동 교체 → 아무 값이나 OK)
4. **인증값 채우기 → `akto-config.json`** (★ API 키가 아니라 **대시보드 로그인 토큰**을 씀)
   - Akto 로그인된 브라우저에서 `F12 → Network → 아무 /api/ 요청 → 우클릭 Copy as cURL (bash)`
   - cURL에서 추출:
     - `-H 'access-token: eyJ...'` 값 → `"access_token"`
     - `-b '...'` 전체 → `"cookie"` (JSESSIONID, `__refresh_*` 포함)
     - `-H 'account: 1000000'` 값 → `"account"` (보통 1000000)
   - `"api_key"`는 비워둠. (Settings → Integrations의 Burp 토큰 등 API key는 관리 API에 **403** 나서 못 씀)
   - 로그인 토큰은 **~2시간 후 만료**. run.py 도중 403 뜨면 위 과정으로 다시 떠서 갱신 후 `python run.py` 재실행(끝난 케이스는 건너뜀).
5. `akto-config.json`의 `"base"`가 Akto 주소와 맞는지 확인

## 템플릿 (`akto-config.json` `"templates"`) — 5종

```
ADD_USER_ID                                       ┐
FUZZ_USER_ID                                      ├ Akto 내장 3종
REPLACE_AUTH_TOKEN                                ┘
PARAMETER_POLLUTION_CUSTOM_1792114462             ┐ 커스텀 2종 (Akto에 import돼 있어야 함)
REPLACE_AUTH_TOKEN_OLD_VERSION_CUSTOM_1792114320  ┘  * id 뒤 숫자는 인스턴스마다 다름
```

- 커스텀 2종은 wger에서 ALERT를 안 내므로 수치는 내장 3종만 돌린 것과 **동일**(확인됨).
- 커스텀 id 확인: Akto Test library에서 해당 커스텀 템플릿을 열면 보임.

## 실행 (PowerShell)

```powershell
cd <이 폴더>
python prepare.py        # wger 2.4 기동 + private/ 에 30케이스 HAR/role 생성 (Akto/토큰 불필요)
# akto-config.json 에 access_token / cookie 채웠는지 확인
python run.py            # 30개 케이스 순차 실행 (약 8~10분)
python score.py          # 채점 -> 정밀도/재현율 + results.csv

# 특정 케이스만 다시
python run.py wger-004 wger-005
```

정리: `docker stop apeye-wger60-24`

## 공유 (repo 올릴 때)

**[공유 가능]** 토큰 없음 — 발표/제출/깃 OK
- `../results-json/` — 케이스별 Akto 판정 (`<case>.json`, = `private/completed.json` 사본)
- `../results.csv` · `../results.md`
- `private/*/completed.json` — 원본 판정 (비밀값 없음)

**[공유 금지]** 토큰/인증이 든 파일 (절대 올리지 말 것)
- `private/*/traffic.har` — 요청 헤더에 `Authorization: Token`
- `private/*/role-private.json` — 공격자 토큰
- `private/fixture-2.4-private.json` — 유저 토큰
- `akto-config.json`(채운 뒤) — 로그인 access-token / cookie

## 참고

- 포트: wger 2.4 = `18762`
- 결과를 Akto REST API로 읽어 Mongo 접속 불필요 (팀 원본은 Mongo 직접 조회 — **읽는 통로만 다르고 판정 규칙은 pr22로 동일**).
