# 규칙 카드

## research_path_dotdot_candidate_v1 — NOT ADOPTED (research pipeline에서)

- **조건:** 요청 경로를 최대 4회 percent-decoding 후 독립된 `..` 세그먼트가 하나라도 있으면 발화. 단일 요청 단위, 인증 요청자 불필요.
- **발견 근거:** ATRDF-1 train에서 `Attack_Tag=Directory Traversal` 270건과 100% 일치(§06).
- **평가 결과:** 독립 자료(ATRDF-1 val, RESTCov)에 공격 정답이 없어 FP/FN을 계산할 반례가 없다. train 내부 완전 일치만으로는 생성기의 태깅 규칙 자체를 재현했을 뿐일 수 있어 외부 신뢰도를 주장할 수 없다.
- **정상 반례 검토:** train의 정상(label=None) 2,018건 중 `..` 발화 0건. 즉 train 안에서는 FP가 없었으나, 이는 같은 생성기 내부 결과이므로 운영 트래픽의 오탐률 추정치로 쓰지 않는다.
- **판단:** 독립 외부 평가 통과 전까지 **이 research pipeline의 `rules.frozen.json`에는** 보류. 재탐색 시 이 조건을 다시 발견하면 이 카드를 갱신하고 새 독립 자료를 찾는다.
- **기존 운영 코드와의 관계(중요):** 같은 종류의 경로 탐색 신호(`path_traversal_attempt`)가 이미 PR #161(`feature/157-filtered-security-signals`, merged)로 `security_features.py`에 들어가 `/traffic` 화면에 노출되고 있다. 운영 쪽 문서(`docs/research/2026-11-13-filtered-api-security-signal.md`)도 **같은 ATRDF train 숫자(270/270, 1270/1270)만 인용**하고 "실서비스 탐지율·오경보율이 아니다"라고 이미 명시해 뒀다. 즉 운영에 **이미 떠 있는 신호**와 이 연구 코퍼스가 **새로 채택하지 않은 후보**는 **같은 근거 수준(같은 생성기 train 일치, 독립 검증 없음)**이다. 이 PR은 운영 코드를 빼거나 끄지 않았고, 두 문서가 서로 다른 신뢰도를 주장하지 않도록 문구를 맞췄다. 독립 검증 자료가 나오면 두 문서를 함께 갱신한다.

## 탐색했지만 규칙화하지 않은 후보

| 후보 | 자료 | 이유 |
|---|---|---|
| 요청량 급증 (FUR anomaly) | FUR train/test | 공격 세부 유형 없음, 기존 API4와 구분되는 새 임계값 근거 부족 |
| 명세 미매핑 요청 | RESTCov | 표본 1건, 공격 정답 없음, 클라이언트 오류와 구분 불가 |
| 상태코드 401/403 급증 | ATRDF train(일부 4xx) | 기존 API2 재발명 수준이라 신규성 없음, 정답 미확인 |

이 표의 후보들은 "조사했으나 근거 부족"으로 기록하며, 추가 독립 자료가 확보되면 재검토한다.
