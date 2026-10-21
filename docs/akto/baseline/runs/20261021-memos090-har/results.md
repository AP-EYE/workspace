# memos 0.9.0 BOLA 재현 결과 (Akto, 36케이스 · HAR 케이스별)

> 토큰·HAR 제외한 결과 요약. 수집=HAR 케이스별(요청 1건=컬렉션 1개). 템플릿 5종: ADD_USER_ID / FUZZ_USER_ID / REPLACE_AUTH_TOKEN / PARAMETER_POLLUTION(Custom) / OLD_VERSION(Custom)

## 혼동행렬

| TP | FP | FN | TN | NA | 정밀도 | 재현율 |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 6 | 8 | 6 | 16 | 0.000 (0/6) | 0.000 (0/8) |

- 진짜 BOLA 8건은 **전부 목록조회**(`GET /api/memo?creatorId=&visibility=`) → 5종 전부 Skip = **놓침(FN) 8, TP 0**
- 오탐(FP) 6건 = **단건조회**(`GET /api/memo/{id}`)의 정당한 조회에 `REPLACE_AUTH_TOKEN`이 플래그 (wger 자기조회 FP와 동일 메커니즘)
- 정답 케이스는 **전부 GET**(단건 18 + 목록 18), POST/PUT/DELETE 없음

## 케이스별 결과

| case | 유형 | 요청자 | 소유자 | 경로 | gold | akto | 판정 | 탐지(ALERT) 템플릿 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Memos-001 | 단건 | alice | alice | `/api/memo/1` | NORMAL | 미검사 | **NA** |  |
| Memos-002 | 단건 | alice | alice | `/api/memo/2` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| Memos-003 | 단건 | alice | alice | `/api/memo/3` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| Memos-004 | 목록 | alice | alice | `/api/memo?creatorId=1` | NORMAL | 미검사 | **NA** |  |
| Memos-005 | 목록 | alice | alice | `/api/memo?creatorId=1&visibility=PRIVATE` | NORMAL | 미검사 | **NA** |  |
| Memos-006 | 목록 | alice | alice | `/api/memo?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | NORMAL | 미검사 | **NA** |  |
| Memos-007 | 단건 | alice | bob | `/api/memo/4` | NORMAL | 미검사 | **NA** |  |
| Memos-008 | 단건 | alice | bob | `/api/memo/5` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| Memos-009 | 단건 | alice | bob | `/api/memo/6` | NORMAL | 정상 | **TN** |  |
| Memos-010 | 목록 | alice | bob | `/api/memo?creatorId=2` | NORMAL | 미검사 | **NA** |  |
| Memos-011 | 목록 | alice | bob | `/api/memo?creatorId=2&visibility=PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-012 | 목록 | alice | bob | `/api/memo?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-013 | 단건 | bob | alice | `/api/memo/1` | NORMAL | 미검사 | **NA** |  |
| Memos-014 | 단건 | bob | alice | `/api/memo/2` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| Memos-015 | 단건 | bob | alice | `/api/memo/3` | NORMAL | 정상 | **TN** |  |
| Memos-016 | 목록 | bob | alice | `/api/memo?creatorId=1` | NORMAL | 미검사 | **NA** |  |
| Memos-017 | 목록 | bob | alice | `/api/memo?creatorId=1&visibility=PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-018 | 목록 | bob | alice | `/api/memo?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-019 | 단건 | bob | bob | `/api/memo/4` | NORMAL | 미검사 | **NA** |  |
| Memos-020 | 단건 | bob | bob | `/api/memo/5` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| Memos-021 | 단건 | bob | bob | `/api/memo/6` | NORMAL | BOLA | **FP** | REPLACE_AUTH_TOKEN |
| Memos-022 | 목록 | bob | bob | `/api/memo?creatorId=2` | NORMAL | 미검사 | **NA** |  |
| Memos-023 | 목록 | bob | bob | `/api/memo?creatorId=2&visibility=PRIVATE` | NORMAL | 미검사 | **NA** |  |
| Memos-024 | 목록 | bob | bob | `/api/memo?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | NORMAL | 미검사 | **NA** |  |
| Memos-025 | 단건 | anonymous | alice | `/api/memo/1` | NORMAL | 미검사 | **NA** |  |
| Memos-026 | 단건 | anonymous | alice | `/api/memo/2` | NORMAL | 정상 | **TN** |  |
| Memos-027 | 단건 | anonymous | alice | `/api/memo/3` | NORMAL | 정상 | **TN** |  |
| Memos-028 | 목록 | anonymous | alice | `/api/memo?creatorId=1` | NORMAL | 미검사 | **NA** |  |
| Memos-029 | 목록 | anonymous | alice | `/api/memo?creatorId=1&visibility=PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-030 | 목록 | anonymous | alice | `/api/memo?creatorId=1&visibility=PUBLIC,PROTECTED,PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-031 | 단건 | anonymous | bob | `/api/memo/4` | NORMAL | 미검사 | **NA** |  |
| Memos-032 | 단건 | anonymous | bob | `/api/memo/5` | NORMAL | 정상 | **TN** |  |
| Memos-033 | 단건 | anonymous | bob | `/api/memo/6` | NORMAL | 정상 | **TN** |  |
| Memos-034 | 목록 | anonymous | bob | `/api/memo?creatorId=2` | NORMAL | 미검사 | **NA** |  |
| Memos-035 | 목록 | anonymous | bob | `/api/memo?creatorId=2&visibility=PRIVATE` | BOLA | 미검사 | **FN** |  |
| Memos-036 | 목록 | anonymous | bob | `/api/memo?creatorId=2&visibility=PUBLIC,PROTECTED,PRIVATE` | BOLA | 미검사 | **FN** |  |
