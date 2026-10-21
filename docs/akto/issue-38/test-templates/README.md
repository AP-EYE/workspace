# 실험용 테스트 템플릿 (YAML로 목록 BOLA가 되나?)

> **전제:** 권한 판정(returned ⊄ allowed 집합 비교)은 YAML 연산자에 집합연산이 없어 **템플릿만으론 불가능할 것**으로 본다(`template.md`·`improvement.md` 근거). **하지만 단정하지 않고 실제 템플릿으로 검증한다.** YAML은 생각보다 기능이 많다 — `type: multiple`(여러 요청)·`extract`(응답값 변수)·`${var}` 참조·`validate: compare_greater`(산술 비교)까지 됨(실제 템플릿 `PageDos.yaml` 확인). 그래서 "긴 YAML로 우회"가 되는지 하나씩 쳐본다.

## 실험 1 — 선정 게이트 제거 (`LIST_BOLA_PROBE_no_private_gate.yaml`)

- **가설:** 목록이 안 잡히는 게 **선정(private_variable_context)** 때문만이면, 그 게이트만 빼도 목록 BOLA가 잡힐 것이다. 아니면 **판정(percentage_match)** 이 진짜 벽임이 드러난다.
- **방법:** `REPLACE_AUTH_TOKEN`에서 `private_variable_context: gt 0` **한 줄만 제거**(나머지 공격·판정 동일). id = `LIST_BOLA_PROBE_NO_PRIVATE_GATE`.
- **타겟 (둘 다 돌려 비교):**
  - 유출 목록(정답 BOLA): wger `wger-007` `/api/v2/repetitions-config/` 또는 memos `Memos-011` `/api/memo?creatorId=...&visibility=PRIVATE`
  - 공개 목록(정답 정상): 같은 엔드포인트의 공개 조회 케이스 — **오탐 나는지 확인용**
- **예상(우리 가설):** 선정은 통과하지만, 토큰 교체 후에도 목록 응답이 비슷(≥90%)해서 **공개목록까지 BOLA로 오탐** → "선정만으론 안 되고 판정이 벽"임을 실증. (아니면 반증)

## 실행법 (사용자 Akto 필요)

1. 이 YAML을 Akto Test Library에 **import** (대시보드 → Test Editor → 새 템플릿 붙여넣기).
2. HAR 파이프라인으로 해당 케이스에 이 템플릿 id를 넣어 실행:
   `run.py`의 templates 목록에 `LIST_BOLA_PROBE_NO_PRIVATE_GATE` 추가 → 타겟 케이스 재실행.
3. 결과(VULNERABLE/SECURED/SKIPPED)를 유출목록·공개목록 각각에서 기록.

## 다음 실험 후보 (가설)

- **실험 2 — 개수 비교:** `type: multiple`로 (a)본인 필터 응답, (b)전체 목록 응답을 받아 `validate: compare_greater: [returned_count, allowed_count]`. 진짜 집합차집합은 아니어도 **개수 유출**을 YAML로 근사할 수 있는지. (관건: extract로 배열 원소 수를 뽑을 수 있는가 — 미확인)

## 결과 기록

| 실험 | 타겟 | 결과 | 해석 |
|---|---|---|---|
| 1 선정게이트 제거 | (유출목록) | (실행 후 기입) | |
| 1 선정게이트 제거 | (공개목록) | (실행 후 기입) | |
