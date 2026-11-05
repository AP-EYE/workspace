# 구성 E(조건을 완화한 Akto와 주인 확인 판정 단계) Memos 36건 실행 (2026-10-27)

Akto가 Memos BOLA 8건을 놓친 것이 템플릿의 인증 사전 검사·선택 조건 때문인지 보고, 그 조건을 완화해 늘어난 경보를 판정 단계로 거를 수 있는지 실제로 돌려 본 기록이다. 완화한 조건이 여러 개라서 어느 하나의 효과로 나누지 않는다. LLM은 판정에 쓰지 않는다. 앱별 설정을 LLM이 초안으로 쓸 수 있는지는 따로 시험했다.

**인증 사전 검사와 선택 조건을 완화하고 `creatorId` 후보 추출을 보완한 Akto(E1, 바뀐 조건은 아래 1단계)는 BOLA 8건을 모두 잡았지만 정상 28건 중 20건에도 경보를 냈다. 경보가 난 요청을 요청자 세션으로 다시 보내 응답 속 메모의 주인과 공개 범위를 확인하자 오탐이 20건에서 0건이 됐고 BOLA 8건은 그대로 남았다. 보류는 0건이다.**

## 결과

| | BOLA 탐지 (8건 중) | 오탐 (정상 28건 중) | 보류 |
|---|---:|---:|---:|
| A: 기본 템플릿 | 0 | 6 | - |
| E1: 인증 사전 검사·선택 조건 완화, `creatorId` 후보 추출 보완 | 8 | 20 | - |
| E: E1 + 판정 단계 | 8 | 0 | 0 |

- BOLA 8건의 경보는 모두 `E1_REPLACE_AUTH_TOKEN`에서 났고, 실제로 보낸 요청은 공식 사례와 같다(쿠키, 경로, 쿼리, 상태, 본문).
- E1 오탐 20건 중 12건(001~006, 019~024)은 요청자가 자기 메모를 본 경우이고, 8건(007, 008, 010, 013, 014, 016, 025, 031)은 공개나 PROTECTED 메모를 본 경우다. "남의 토큰으로 열리고 응답이 비슷하면 BOLA"라는 기준이 이 둘을 구분하지 못한다.
- 판정 단계는 경보 28건마다 요청을 한 번 더 보낸다. 건당 판정 시간은 최대 49ms다. E1 36건 실행은 4건씩 병렬로 약 11분 걸렸다.
- 같은 판정을 저장된 응답으로 먼저 오프라인 계산했을 때와 결과가 같다.

사례별 값은 [results.csv](results.csv), 사례별 근거는 `evidence/`에 있다.

## 단계

1. **E1 템플릿:** 기본 BOLA 템플릿 3개를 복사해 아래 조건을 바꿨다. 기본 템플릿은 건드리지 않았다([e1_templates.py](provenance/e1_templates.py), [e1-templates.json](provenance/e1-templates.json)).
   - 3개 모두: 인증 사전 검사(`auth: authenticated: true`)를 제거했다. 이 검사는 인증 헤더가 없어도 2xx로 답하는 API를 실행 전에 건너뛰게 한다.
   - `REPLACE_AUTH_TOKEN`: 선택 조건 `private_variable_context: gt 0`을 제거했다.
   - `FUZZ_USER_ID`: 사용자 ID 키 정규식에 `^creatorId$`를 추가했다. 선택 조건(`api_selection_filters`)과 후보 추출(`wordLists.random_ids`)에 모두 들어가므로 요청에 쓰는 후보 값이 달라진다.
   - `ADD_USER_ID`: `param_context`는 그대로 두었다. 인증 사전 검사만 제거했다.
   - 실행(`execute`)·검증(`validate`) 블록은 기본과 바이트 단위로 같다. 다만 실행에 쓰는 입력 조건까지 같다는 뜻은 아니다. 후보 추출이 바뀌어 요청 생성에 영향을 줄 수 있다.
2. **E1 실행:** A와 같은 방식으로 사례마다 컬렉션을 만들고 공식 요청자 세션을 공격자 역할에 넣어 돌렸다([run_e1.py](provenance/run_e1.py), [run-manifest.json](provenance/run-manifest.json)). 템플릿 하나라도 경보면 BOLA다.
3. **판정 단계:** 경보가 난 사례만 요청을 요청자 세션으로 Akto가 시험한 Memos에 다시 보내고, 응답 속 객체마다 앱 설정([memos-authz.json](provenance/memos-authz.json))과 비교한다([e_live.py](provenance/e_live.py)).
   - 요청자가 읽으면 안 되는 객체가 하나라도 있으면 BOLA
   - 주인이나 공개 범위 칸이 없어 판단할 수 없으면 보류
   - 모두 읽을 수 있거나 403·404면 정상
   - 경보가 없으면 정상(판정 단계는 경보만 다시 본다)

앱 설정은 다음 한 줄이다. 판정 코드는 앱마다 같고 이 설정만 바뀐다.

```json
{"owner_field": "creatorId", "visibility_field": "visibility", "rules": {"PUBLIC": "anyone", "PROTECTED": "signed_in", "PRIVATE": "owner"}}
```

## LLM 설정 초안 시험

`qwen3.5:4b-q4_K_M`에 앱 이름과 실제 응답 두 개(alice 본인의 메모 목록 앞 3개, 메모 1건)만 주고 위 설정을 JSON으로 쓰게 했다. 필드 이름, 규칙, 손으로 쓴 설정, 사례, 정답은 주지 않았다([llm_draft.py](provenance/llm_draft.py), 프롬프트는 [llm-draft/prompt.txt](llm-draft/prompt.txt)).

- 5번 모두 손으로 쓴 설정과 같았다([llm-draft/drafts.json](llm-draft/drafts.json)). 설정이 같으므로 판정 결과도 위 표와 같다.
- 첫 호출은 모델을 올리느라 10초, 이후 1.5초 걸렸다.

## 한계

1. **순환:** Memos 정답도 같은 공개 규칙(PUBLIC 누구나, PROTECTED 로그인 사용자, PRIVATE 주인만)으로 만들었다. 오탐 0은 판정 규칙과 정답이 같은 출처라서 유리하게 나온 숫자다. 정답과 다른 출처로 확인한 결과는 wger 두 계정 대조([2026-10-27-wger-L2](../2026-10-27-wger-L2/))에 있다.
2. **LLM 설정 초안:** 예시 응답에 세 공개 값이 모두 들어 있었고, Memos는 널리 알려진 앱이라 모델이 이미 알고 있었을 수 있다. 덜 알려진 앱이나 공개 값이 일부만 보이는 응답으로 다시 시험해야 한다.
3. **응답에 주인 칸이 있어야 한다:** wger처럼 응답에 주인 필드가 없는 앱은 이 방법을 쓸 수 없다.
4. **앱 하나, 사례당 1회:** Memos 36건만 돌렸다. Akto는 같은 입력에 같은 판정을 낸다.

## 실행 환경

- Akto 1.78.5_local, Memos 0.9.0. 시작 전에 Akto 쪽 Memos를 다시 만들고 `prepare.py`로 세션 60개를 다시 준비했다.
- 이전 E1 오프라인 실행과 컬렉션 이름이 겹치지 않도록 실행기가 출력 이름을 `E1_LABEL` 환경 변수로 받게 했고, 이번 실행 이름은 `e1live`다.

## 파일

| 파일 | 내용 |
|---|---|
| [results.csv](results.csv) | 사례별 정답, 요청, E1 템플릿별 단계, E1 판정·결과, 판정 단계 후 판정·결과, 판정 근거, 재요청 상태, 판정 시간 |
| `evidence/Memos-NNN.json` | 사례별 Akto E1 결과(템플릿별 단계, 실제로 보낸 요청과 공식 사례 대조)와 판정 단계 결과 |
| `provenance/` | E1 템플릿 생성·실행 코드, 고정 기록, 판정 단계 코드와 앱 설정, LLM 설정 초안 코드 |
| `llm-draft/` | LLM에 준 프롬프트와 5번의 초안 |

세션 쿠키, Akto API 키, Akto가 저장한 원본 요청·응답은 커밋하지 않았다. 원본과는 `evidence`의 `raw_sha256`으로 연결된다.
