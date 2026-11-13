# 규칙 카드

## research_url_signature_candidate_v1 — NOT ADOPTED

- **배경:** #168 리뷰("200인데 잡을 수 있는 규칙 없을까")에 대한 응답. 상태코드와 무관하게 요청 경로+쿼리(최대 4회 percent-decoding)에서 알려진 공격 토큰(`..`, `<script`, `UNION SELECT`, `OR 1=1`류, `etc/passwd`, `javascript:`, log4j JNDI)을 찾는다. 매칭된 원문은 저장하지 않고 불리언 특징만 남긴다(`signatures.py`).
- **평가 결과(`rules.frozen.url_signature.json`):**
  - FUR-API 전체(21,171행): tp=64, fp=0, fn=146 → precision 1.0, recall 0.305
  - ATRDF-1 train(4,282행, **다른 생성기**): tp=358, fp=0, fn=1,906 → precision 1.0, recall 0.158. 공격 유형별로 극단적 차이: Directory Traversal 100%, RCE 33%, 나머지(SQL Injection/Cookie Injection/LOG4J/Log Forging) **0%** — 이 공격들의 페이로드가 쿠키·헤더·본문에 있어 URL만 보는 신호로는 원천적으로 못 잡는다.
  - ATRDF-1 val: Attack_Tag 필드가 없어 TP/FP 계산 불가. 경고 66건만 기록(`unlabelled_alerts`).
- **긍정적 신호:** 서로 다른 두 생성기(FUR, ATRDF)의 train에서 모두 **오탐 0건**. `path_dotdot_candidate`가 ATRDF 한 곳에서만 검증된 것보다 범위가 넓다.
- **판단:** 그래도 둘 다 발견용(train) 자료이고, 독립 블라인드 평가(val/제3의 출처)에서 FP=0을 확인하지 못했다. 알려진 토큰 매칭이라 실제 공격자의 우회에 뚫릴 수 있다. 독립 검증 전까지 보류.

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
