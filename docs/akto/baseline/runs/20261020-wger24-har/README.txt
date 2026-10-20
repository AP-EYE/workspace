[레포 커밋본 안내 — 2026-10-20]
이 폴더는 로컬 러너(CCIT/wger-akto (har))를 docs로 옮긴 사본이다.
- private/ (토큰·HAR·케이스별 결과)는 "깃에 올리지 말 것" 규칙에 따라 제외했다. prepare.py 실행 시 다시 생성된다.
- akto-config.json 의 access_token·cookie·api_key 는 실제 로그인 인증정보라 빈 값으로 비워 두었다. 재실행 전 본인 값으로 채운다.

wger 케이스별 Akto 재현 (팀 prepare/run 포팅, 2.4 전용)
====================================================
목적: 팀의 "케이스별 컬렉션" 방식으로 2.4 30케이스를 직접 돌려
      TP/FP/FN/TN + 정밀도/재현율을 네 손으로 재현.
기대값(2.4만): TP 8 / FP 4 / FN 6 / TN 8 / NA 4 -> 정밀도 66.7% / 재현율 57.1%
  (팀 전체 60케이스는 2.5 자기조회 FP가 더해져 정밀도 50%. 2.4만이라 66.7%.)
  단건조회(상세) BOLA 8건=탐지(TP), 목록조회 BOLA 6건=미탐(FN).

구성
----
  prepare.py              1단계: wger 2.4 기동 + fixture + 30케이스 HAR/role 생성
  run.py                  2단계: 케이스별 컬렉션→HAR업로드→role세팅→테스트→결과수집 (Akto API)
  score.py                3단계: 채점 (TP/FP/FN/TN + 정밀도/재현율) -> results.csv
  akto-config.json        Akto 접속 설정 (너가 API 키 채워야 함)
  cases.jsonl             팀 데이터 60케이스 정의 (이 중 2.4 30개만 사용)
  wger_nutrition_probe.py ┐
  wger_list_probe.py      ├ fixture 빌더 (팀 검증 코드)
  wger_bootstrap.py       ┘
  private/                실행 중 생성 (토큰·HAR·결과) — 공유 금지, 깃에 올리지 말 것

사전 준비
--------
1) Docker Desktop 실행
2) Akto 1.85.6 실행 중 (http://localhost:9091)
3) Akto에 Test Role "ATTACKER_TOKEN_ALL" 이 존재해야 함 (이미 만들어둔 거 재사용. 값은 run.py가 케이스마다 자동 교체)
4) Akto API 키 생성 → akto-config.json 의 "api_key" 에 붙여넣기
   - Akto 웹 → Settings(톱니) 메뉴에서 API key / token 발급
   - 메뉴 못 찾으면 알려줘 (버전별로 위치가 다를 수 있음)
5) akto-config.json 의 "base" 가 네 Akto 주소랑 맞는지 확인 (기본 http://localhost:9091)

실행 (PowerShell)
----------------
  cd <이 폴더>
  python prepare.py        # wger 2.4 뜨고, private/ 에 30케이스 HAR/role 생성 (Burp/Akto 불필요)
  # akto-config.json 에 API 키 채웠는지 확인
  python run.py            # 30개 케이스 순차 실행 (케이스당 ~15~20초, 전체 약 8~10분)
  python score.py          # 채점 -> results.csv + 정밀도/재현율 출력

  특정 케이스만 다시: python run.py wger-004 wger-005

정리
----
  docker stop apeye-wger60-24

참고 / 주의
----------
- 포트: wger 2.4=18762 (memos 18753 / 간이 wger 18752 와 안 겹침)
- 템플릿 기본 3개(ADD_USER_ID / FUZZ_USER_ID / REPLACE_AUTH_TOKEN) = 팀 기준 그대로.
  * 5개로 돌리고 싶으면 akto-config.json "templates" 에 커스텀 2개 ID 추가:
      Test library에서 Parameter Pollution / OldApiVersion 커스텀 열면 id 보임
      (예: "PARAMETER_POLLUTION_CUSTOM_1792059232", "OLD_API_VERSION_CUSTOM_...").
    단, 그 2개는 wger에서 ALERT를 안 내므로 수치는 3개와 동일하게 나올 것(이미 엔드포인트 단위로 확인됨).
- 토큰/HAR은 private/ 안에만 저장되고 화면·결과CSV엔 안 나옴. private/ 폴더는 공유/커밋 금지.
- 이 러너는 결과를 Akto API로만 읽어 mongo 접속이 필요 없음(팀 원본과 차이). 판정 규칙은 동일.
- 에러 나면 그 출력 그대로 복사해줘 — 바로 잡아줄게. (특히 API 키/주소, startTest 응답)
