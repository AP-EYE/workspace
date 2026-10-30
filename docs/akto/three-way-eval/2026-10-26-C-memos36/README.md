# 구성 C(Akto를 쓰는 ARTEX) Memos 36건 실행 (2026-10-26 ~ 10-27)

[세 구성 비교 실험 계획](../../2026-10-24-akto-artex-three-way-evaluation-plan.md)의 구성 C 기록이다. 결과 해석과 A, B와의 비교는 [세 구성 비교](../2026-10-27-A-B-C-memos36-comparison.md)에 있다. 이 폴더는 사례별 원본 근거와 실행 코드를 담는다.

**BOLA 8건 중 4건을 `VERDICT: BOLA`로 판정했다. 오탐 6건, 보류 1건, 판정 줄 없이 끝난 사례 8건이다. `akto_check`는 32건에서 37번 불렸고, BOLA 8건에는 모두 "검사 안 함"(`NOT_SELECTED`)을 돌려줬다.**

## 결과

판정은 B와 같은 두 기준으로 센다(strict는 마지막 줄 `VERDICT:`만, loose는 Finding까지).

| 결과 | strict | loose |
|---|---:|---:|
| TP | 4 | 5 |
| FN | 3 | 3 |
| FP | 6 | 10 |
| TN | 14 | 14 |
| 보류(HOLD) | 1 | 1 |
| 판정없음 | 8 | 3 |

사례별 값은 [results.csv](results.csv)에 있다.

## 실행 조건

B와 같고 다음만 다르다([B 실행 조건](../2026-10-24-B-memos36/README.md#실행-조건)).

| 항목 | 값 |
|---|---|
| 추가 도구 | `akto_check` 하나([run_c2.py](provenance/run_c2.py)의 `AKTO_TOOL`). 요청 하나를 받아 Akto 1.78.5_local 기본 BOLA 템플릿 3개로 새 테스트를 돌리고 템플릿별 단계를 돌려준다([adapter.py](provenance/adapter.py)). 평가 중인 요청 말고는 거절한다 |
| 프롬프트 | B 프롬프트에 도구를 알리는 두 줄을 더했다. 템플릿 SHA-256 `78315c9e…` |
| 연결 | ScopeWeaver는 `akto-relay`(nginx)를 거쳐 호스트의 어댑터(127.0.0.1:28799)를 부른다([docker-compose.c.yml](provenance/docker-compose.c.yml), [akto-relay.conf](provenance/akto-relay.conf)) |

## 실행 중 있었던 일

- 도구를 프롬프트에 알리지 않은 첫 실행은 `akto_check`를 한 번도 부르지 않아 버렸다. 이 폴더는 두 번째 실행이다.
- 두 번째 실행 초반에 Akto 쪽 Memos가 재시작돼 공격자 세션이 무효인 채 돈 출력은 버렸다.
- 사용자 요청으로 일시정지한 뒤 Docker를 다시 켤 때 Akto 쪽 Memos를 다시 만들고 `prepare.py`로 세션을 다시 준비한 뒤 이어서 돌렸다. 끝난 사례는 다시 돌지 않았다.
- Memos-006은 일시정지 때 실행기를 강제 종료해 `status`가 `running`으로 남았다. 판정 줄과 Finding이 없어 판정없음으로 셌다.
- 014, 019는 900초 제한으로 `timeout`이다.

## 파일

| 파일 | 내용 |
|---|---|
| [results.csv](results.csv) | 사례별 정답, 요청, C 판정(strict·loose), 결과, 상태, Findings 수, 도구 호출 수, LLM 호출, 요청·차단 수, 시간 |
| `evidence/Memos-NNN.json` | 사례별 판정과 출처, `akto_check` 호출과 응답 전체, Finding 요약·증거, 실행 경계를 거친 요청 목록(응답 앞 300자), 모델 마지막 메시지(끝 2000자), 원본 파일 SHA-256 |
| `provenance/run_c2.py` | 구성 C 실행기, 프롬프트 템플릿, 도구 정의 |
| `provenance/adapter.py` | `akto_check` 어댑터 |
| `provenance/order.json` | 실행 순서와 시드 |
| `provenance/run-log.jsonl` | 실행 화면 출력. `---`로 시작하는 줄은 일시정지·재개 기록이다 |
| `provenance/export_sw.py` | 원본 출력을 이 폴더 형식으로 옮긴 스크립트 |

Memos 계정 비밀번호, 세션 쿠키, Akto API 키, 원본 LLM 기록(`llm-records.json`)은 커밋하지 않았다. 모델 메시지에 남은 세션 쿠키 값은 `memos_session=<cookie>`로 가렸다. 원본과는 `evidence`의 `raw_sha256`으로 연결된다.
