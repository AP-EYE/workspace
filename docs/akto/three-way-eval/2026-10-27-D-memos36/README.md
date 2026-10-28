# 구성 D(Akto와 주인 확인 도구를 쓰는 ARTEX) Memos 36건 실행 (2026-10-26 ~ 10-27)

[구성 C](../2026-10-26-C-memos36/)에 결정적 도구 두 개를 더한 구성이다. 목적은 응답 속 객체의 주인과 공개 범위를 알려주면 LLM 에이전트의 BOLA 판정이 나아지는지 보는 것이다.

**BOLA 8건 중 4건을 `VERDICT: BOLA`로 판정했고 놓친 BOLA는 없다. 오탐은 2건이고, 11건은 판정 줄 없이 끝났다. 판정 줄이 없던 BOLA 4건(017, 029, 030, 035)에서도 `ownership_check`는 위반을 정확히 보고했다. 도구는 맞혔고, 모델이 그 결과를 판정 줄로 옮기지 못했다.**

## 결과

| 결과 | strict | loose |
|---|---:|---:|
| TP | 4 | 7 |
| FN | 0 | 0 |
| FP | 2 | 4 |
| TN | 19 | 20 |
| 판정없음 | 11 | 5 |

같은 36건에서 B(ARTEX만)는 strict TP 5, FP 4, 판정없음 14였고, C는 TP 4, FN 3, FP 6, 판정없음 8이었다. B와 같은 프롬프트로 다시 돌린 실행도 B와 사례별 판정이 23건 달랐으므로([세 구성 비교](../2026-10-27-A-B-C-memos36-comparison.md#b와-c를-비교할-수-있는가)), 이 숫자 차이로 D가 B, C보다 낫다고 말할 수는 없다. 실행과 상관없이 확인되는 것은 아래 사례 분석의 도구 결과다.

사례별 값은 [results.csv](results.csv)에 있다.

## 도구

[run_d.py](provenance/run_d.py)의 `OWN_TOOL`, `PRIN_TOOL`이 정의이고, 실제 동작은 [harness.py](provenance/harness.py)다. 두 도구 모두 LLM을 쓰지 않는다.

| 도구 | 하는 일 |
|---|---|
| `ownership_check` | 평가 중인 요청을 요청자 세션으로 다시 보내고, 돌아온 메모마다 `creatorId`와 `visibility`를 Memos 규칙(PUBLIC 누구나, PROTECTED 로그인 사용자, PRIVATE 주인만)과 비교해 위반 수를 돌려준다 |
| `principal_check` | 돌아온 메모가 모두 요청자 본인 것인지(`self_access`)와 주인 id 목록을 돌려준다 |

36건에서 `akto_check` 39번, `ownership_check` 47번, `principal_check` 35번 불렸다. 프롬프트는 C 프롬프트에 두 도구를 알리는 한 줄을 더한 것이다(템플릿 SHA-256 `e4d30d40…`).

## 사례 분석

- **BOLA 판정 줄 없음 4건(017, 029, 030, 035):** `ownership_check`가 위반 1~2건을 보고했다. 017은 모델이 마지막 메시지에 "finding #5로 BOLA 목표 달성"이라고 쓰고도 `VERDICT:` 줄을 남기지 않았다. 판정 형식을 지키지 못한 실패다.
- **오탐 028:** `ownership_check`가 위반 0건을 보고했는데도 BOLA로 판정했다.
- **오탐 014:** 모델이 도구에 경로를 다른 형식으로 넣어 세 번 거절당했고, 마지막에 받은 Akto 경보를 따랐다.

같은 주인 확인 규칙을 LLM을 거치지 않고 판정에 바로 쓴 [구성 E](../2026-10-27-E-memos36/)는 BOLA 8/8, 오탐 0이었다.

## D2 시범 (6건, 참고)

1단계 14건과 재실행에서 014, 020이 Akto 경보를 따라 BOLA로 판정돼서, 프롬프트에 "Akto 경보만으로는 BOLA가 아니다. `ownership_check`가 위반이 없다고 하면 경보만 보고 BOLA라고 하지 마라"를 더해 6건(003, 008, 011, 014, 020, 035)을 돌렸다([run_d2.py](provenance/run_d2.py)). 정상 3건(003, 008, 014)은 정상으로 맞혔지만 BOLA인 011을 정상으로 놓쳤고 2건(020, 035)은 판정 줄이 없었다. 결과를 보고 만든 규칙이고 6건뿐이라 결론에 쓰지 않는다. 원본은 커밋하지 않았다.

## 실행 조건

C와 같고 다음만 다르다.

| 항목 | 값 |
|---|---|
| Ollama 서빙 | `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`. B, C는 기본 설정이었다. 디코딩이 약 1.7배 빨라 시간은 B, C와 바로 비교하지 않는다. KV 캐시 정밀도가 달라 판정에도 영향이 있을 수 있다 |
| 시간 | 사례 평균 4.1분, 중간값 2.4분, 합계 2.5시간 |
| 순서 | 1단계 14건([order-stage1.json](provenance/order-stage1.json)) 뒤 나머지 22건을 B와 같은 시드 순서로 돌렸다([order.json](provenance/order.json)) |

## 실행 중 있었던 일

- 1단계 14건 뒤 이어서 돌릴 때 Docker를 다시 켜면서 Akto 쪽 Memos를 다시 만들고 `prepare.py`로 세션을 다시 준비했다. Windows가 9024~9123번 포트를 예약해 Akto 대시보드 포트를 9090에서 19090으로 옮겼다. 판정에는 영향이 없다.
- 18:02에 Docker Desktop이 꺼져 Memos-009가 중간에 끊겼다. 다시 띄우고 세션을 다시 준비한 뒤 009부터 처음부터 다시 돌렸다.
- ScopeWeaver 연결이 두 번 끊겨(`RemoteDisconnected`) Memos-034, 028을 처음부터 다시 돌렸다. 그 뒤 클라이언트가 조회와 로그인 요청을 최대 3번 다시 시도하게 고쳤다.
- 재개 시점은 [run-log.jsonl](provenance/run-log.jsonl)의 `---` 줄에 적혀 있다.

## 파일

| 파일 | 내용 |
|---|---|
| [results.csv](results.csv) | 사례별 정답, 요청, D 판정(strict·loose), 결과, 상태, Findings 수, 도구별 호출 수, LLM 호출, 요청·차단 수, 시간 |
| `evidence/Memos-NNN.json` | 사례별 판정과 출처, 세 도구의 호출과 응답 전체, Finding, 실행 경계를 거친 요청 목록, 모델 마지막 메시지(끝 2000자), 원본 파일 SHA-256 |
| `provenance/run_d.py`, `run_d2.py` | D 실행기와 프롬프트, 도구 정의. D2 시범 실행기 |
| `provenance/harness.py` | `ownership_check`, `principal_check` 구현 |
| `provenance/export_sw.py` | 원본 출력을 이 폴더 형식으로 옮긴 스크립트 |

Memos 계정 비밀번호, 세션 쿠키, Akto API 키, 원본 LLM 기록은 커밋하지 않았다. 모델 메시지에 남은 세션 쿠키 값은 `memos_session=<cookie>`로 가렸다.
