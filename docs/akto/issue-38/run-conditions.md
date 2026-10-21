# 실행 조건 비교 — Burp 뭉치기 vs HAR 케이스별 (memos · wger)

> **왜 이 문서:** memos를 HAR로 다시 돌렸더니 예전 Burp 때와 오탐이 달라졌다. **템플릿 수(5)와 케이스(36, 전부 GET)를 고정하고 수집 방식만 Burp→HAR로 바꿨을 때** 무엇이 바뀌고 무엇이 안 바뀌는지를 조건별로 정리한다. (원인분석: [`skip.md`](skip.md), 구분: [`template.md`](template.md))

## 1. 실행 조건

| 조건 | memos (Burp, 구) | memos (HAR, 신) | wger 2.4 (HAR) |
| --- | --- | --- | --- |
| 수집 방식 | **Burp 프록시 뭉치기** (전 트래픽 1 컬렉션) | **HAR 케이스별** (요청 1건 = 컬렉션 1개) | HAR 케이스별 |
| 템플릿 수 | **5종** | **5종** | 5종 |
| 케이스 | 36 (+ fixture 생성 POST가 곁다리로 섞임) | 36 (**전부 GET** 조회) | 30 (**전부 GET** 조회) |
| 단건 / 목록 | 단건 18 / 목록 18 | 단건 18 / 목록 18 | (경로 id형 단건 / id 없는 목록) |
| Akto 엔진 | 1.85.6 (self-hosted) | 1.85.6 (self-hosted) | 1.85.6 (self-hosted) |

> **HAR 파일에 담긴 요청은 전부 GET(조회)다** — memos 36/36, wger 30/30 실측 확인(각 `traffic.har`의 `request.method`가 전부 `GET`). POST/PUT/DELETE 없음. (팀 정답셋이 read-only BOLA 범위라 애초에 조회만 있음 → 예전 Burp의 POST 오탐은 정답 케이스가 아니라 fixture 생성 트래픽이었음.)

→ memos Burp vs memos HAR은 **템플릿(5)·케이스(36 GET)·엔진이 동일**하고 **수집 방식만 다름** → 수집 방식 하나만 변수로 분리됨.

## 2. 결과 비교

| | memos Burp (구) | memos HAR (신) | wger HAR |
| --- | --- | --- | --- |
| 목록형 BOLA | 전부 Skip (놓침) | 전부 Skip (**놓침 8**) | 전부 Skip (**놓침 6**) |
| 단건 BOLA 탐지 | — (gold 단건 BOLA 없음) | — (gold 단건 BOLA 없음) | **8 탐지(TP)** |
| 오탐(FP) | **`POST /api/memo` ParamPollution 1건** (곁다리 생성 트래픽) | **단건조회 `REPLACE_AUTH_TOKEN` 6건** | 단건 자기조회 `REPLACE_AUTH_TOKEN` 4건 |
| 혼동행렬 | Vulnerable 1 / 나머지 Skip·무탐 | TP0 FP6 FN8 TN6 NA16 | TP8 FP4 FN6 TN12 |

## 3. 수집 방식만 바꿨을 때 — 무엇이 바뀌고 무엇이 그대로인가

**바뀐 것 (오탐의 종류·개수)**
- **곁다리 POST 오탐이 사라짐.** Burp는 fixture 만들 때 쏜 `POST /api/memo`(생성)까지 한 컬렉션에 섞어 Akto에 넘김 → 그 POST에 ParamPollution 오탐. HAR 케이스별은 공식 36 GET만 쏘므로 그 POST가 없어 오탐도 소멸.
- **단건조회 오탐이 새로 생겨 wger와 같은 패턴으로 수렴.** HAR 케이스별은 각 단건 요청이 단독 컬렉션이라 경로 `{id}`가 private 변수로 인식 + 보호/비공개 단건이 "인증됨"으로 분류됨 → `REPLACE_AUTH_TOKEN` 실행 → 정당한 조회를 오탐(6건). **메커니즘이 wger 자기조회 오탐(4건)과 동일.**

**그대로인 것 (놓침)**
- **목록형 BOLA는 두 방식 모두 전부 Skip = 놓침.** 요청에 식별자(private 변수)가 없어 선정 단계에서 걸러지는 건 수집 방식과 무관. → 목록형 못 잡는 건 수집 방식이 아니라 **엔진의 선정 로직** 문제.

## 4. 한 줄 정리

**수집 방식(Burp↔HAR)은 "어떤 오탐이 나느냐"만 바꾼다** — Burp는 곁다리 생성 트래픽에서 POST 오탐, HAR 케이스별은 단건조회에서 REPLACE 오탐(wger와 동일). **진짜 취약점(목록형 BOLA)의 놓침은 두 방식 다 동일**하고, 이는 코드(선정/판정)를 고쳐야 풀린다.

---
*근거(repo 내): memos HAR = [`../baseline/runs/20261021-memos090-har/`](../baseline/runs/20261021-memos090-har/), wger HAR = [`../baseline/runs/20261020-wger24-har/`](../baseline/runs/20261020-wger24-har/). memos Burp 수치(Total APIs 6 · Vulnerable 1 = POST 오탐)는 이전 Burp 실험 결과.*
