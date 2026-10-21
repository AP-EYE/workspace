# 이슈 #38 — Akto 목록 조회 Skip 원인 일반화와 개선안 분리

Akto 기본 BOLA 템플릿 5종이 **경로 id 단건 BOLA는 잡지만 목록형 BOLA는 검사조차 안 하고(Skip) 정당 조회는 오탐**하는 원인을 일반화하고, **템플릿으로 되는 것 / 코드로 고칠 것**을 구분한 뒤, 개선안을 **선정·판정**으로 나눈다. (중간발표 10/23 근거)

## 실측 요약 (정답 66 = wger 2.4 30 + memos 36)

| 구분 | 요청 수 | 고칠 단계 |
| --- | --- | --- |
| **A. 템플릿으로 이미 잡힘** (수정 불필요) | 8 (wger 단건 BOLA) | — |
| **B. 코드로 — 놓침(FN)** 목록형 BOLA | 14 (wger 6 + memos 8) | 선정 |
| **C. 코드로 — 오탐(FP)** 정당 단건조회 | 10 (wger 4 + memos 6) | 판정 |
| 정상 | 34 | — |

개선 전(현재): 재현율 36.4%(8/22) · 정밀도 44.4%(8/18).

## 문서

| 파일 | 내용 | 이슈 완료조건 |
| --- | --- | --- |
| [`skip.md`](skip.md) | Skip/오탐 **원인분석** (원인 ①~④, 케이스 이름, 매트릭스) | #1 근거 |
| [`template.md`](template.md) | **템플릿으로 잡힘 vs 코드로 고칠 것 구분표** + 근거 + 설명 | #1 구분표 |
| [`improvement.md`](improvement.md) | **개선안**(선정·판정) — ① YAML수정 / ② 외부검증 / ③ 엔진코드, 적용·측정 중심 | #2 |
| [`run-conditions.md`](run-conditions.md) | Burp vs HAR 실행조건 비교 (수집 방식만 바꿨을 때 변화) | 보조 |
| [`test-templates/`](test-templates/) | "YAML로 되나" **실험용 템플릿** + 결과 기록 | #2 검증 |
| [`bola-templates/`](bola-templates/) | Akto에 import한 **BOLA 템플릿 5종 원본** | 근거 |
| [`patch-coverage.md`](patch-coverage.md) | 기존 `url-private-context-candidate.patch` 커버 범위 | #3 |

## 상태

- ✅ 원인분석·구분(skip.md·template.md), 실행조건(run-conditions.md)
- ✅ 개선안 초안(improvement.md) — 방향은 더 검토, 선정/판정 별도 파일 분리는 추후
- 🔬 실험 진행: test-templates/ (실험 1 = 선정게이트 제거, 사용자 Akto에서 실행 필요)
- ✅ patch-coverage.md (완료조건 #3)

## 핵심 결론

- 템플릿이 실제로 잡는 건 **경로 id 단건 BOLA(A)** 뿐. 목록형(B)·정당조회 오탐(C)은 템플릿 설계 밖.
- **판정(소유권 set-diff)은 YAML 연산자에 집합연산이 없어 템플릿만으론 어려움**(소스 확인) → 외부 프로그램(②) 또는 엔진 수정(③). 단정 전 test-templates/로 실험.
- 수집 방식(Burp↔HAR)은 **오탐 종류만** 바꾸고, 목록형 **놓침은 동일**.
