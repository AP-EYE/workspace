# #289 데이터셋: 처음 사용하는 팀원을 위한 안내

이 문서는 [#289](https://github.com/AP-EYE/workspace/issues/289)를 처음 맡은 팀원이 **무엇을 받았고, 어떤 파일을 어디에 써야 하는지** 이해할 수 있도록 썼다. 수집·정답 보정·공유용 변환은 지금까지 한 사람이 진행했으므로, 다른 팀원이 같은 자료를 독립적으로 확인할 수 있도록 파일과 검증 방법을 함께 제공한다. 기술적인 필드 설명과 앱 버전은 [README.md](README.md), 수집 범위와 남은 한계는 [보강 현황](../issue289-coverage-extension-20261206.md)에 있다.

## 1. 이 자료는 무엇인가

crAPI, DVAPI, VulnBank, VulnShop 네 **합성 앱**에서 기록한 읽기 요청 중심 BOLA 연구 자료다. BOLA는 로그인한 사용자가 다른 사람의 **접근 권한이 없는 객체**를 요청할 때 생기는 객체 인가 문제다. 정상 사용, 공격 시도, 공격이 차단된 결과와 실제 노출을 구분해 기록했다. 요청·응답의 시간순 관계도 남겨, 나중에 1차 선별에서 놓친 공격을 세션 문맥으로 찾을 수 있는지 검증할 수 있게 했다.

이 자료의 “노출”은 **원본 응답에서 보호 내용 반환을 확인한 정답**이다. AP-EYE가 그 요청을 탐지했다는 실험 결과가 아니다. 이 자료를 만들었다는 사실만으로 세션 가설이나 탐지 성능이 입증된 것도 아니다.

### 한 사례로 보는 정답의 차이

아래는 라벨을 이해하기 위한 **예시**이며 특정 수집 행의 재현이 아니다.

| 상황 | 이 자료에서 구분하는 결과 |
|---|---|
사용자 A가 자기 비공개 메모를 읽음 | 정상적인 소유자 읽기 |
사용자 A가 사용자 B의 비공개 메모를 요청했고, 보호 내용이 반환됨 | 확인된 BOLA 노출 |
같은 타인 메모 요청이 권한 검사로 거부됨 | 공격 시도는 있었지만 접근 차단 |
사용자 A가 누구나 볼 수 있는 B의 **공개 프로필**을 읽음 | 허용된 타인 읽기. 타인 소유라는 이유만으로 BOLA가 아님 |
응답만으로 소유자·권한·노출을 확정할 수 없음 | 불명. 성공이나 차단으로 바꾸지 않음 |

로그인 성공은 객체 접근 허용과 다르다. HTTP 200도 그 자체로 BOLA 노출의 근거가 아니다. 정답 파일은 공격 **의도**(`attack_intent`)와 실제 **결과**(`truth_status`)를 따로 담는다.

## 2. 왜 새로 정리했고 어떻게 만들었나

기존 자료는 그대로 합치기 어려웠다. [#289](https://github.com/AP-EYE/workspace/issues/289)에서 기존 통제 자료의 로그인 정답 오류, 여러 사용자가 함께 활동하는 흐름의 부족, 요청·세션·응답 기반 행동 연결의 필요성을 기록했다. [#306](https://github.com/AP-EYE/workspace/issues/306)의 **예전 ARTEX 656건 원장**에는 요청별 모델에 필요한 계측값이 부족했다. 이번에 공유하는 v1은 그 ARTEX 656건을 이름만 바꿔 재배포한 파일이 아니다.

이번 작업은 다음 순서로 진행했다.

1. 네 앱의 기존 원본에서 재사용 가능한 요청을 확인하고, 원본은 보존한 채 로그인과 객체 인가 정답을 분리·보정했다.
2. 정상 이용 흐름과 공격 흐름을 추가 수집했다. 공격에는 `gpt-6-luna`가 응답을 보고 다음 요청을 정한 실행과 스크립트로 만든 대조 사례가 있다. 여러 정상 사용자 요청 사이에 공격이 들어간 **실시간 혼합 실행**도 포함했다. AI 검증 실행 408회 중 혼합 201회는 중복 포함 수량이다.
3. 요청 ID를 원시 게이트웨이 관측과 연결하고, 실제 응답과 앱의 소유자·공개 허용 규칙을 근거로 노출·차단·불명을 판정했다. 결과를 모르면 불명으로 남겼다.
4. 정상 학습·보정, 개발 검증, 별도 평가 후보를 실행·계정·객체 기준으로 나눴다. 요청 행을 무작위로 나눠 같은 실행의 앞뒤가 여러 분할에 섞이게 하지 않았다.
5. 팀 공유용 개발 파일에서는 민감 필드를 빼고 값을 가명화했다. 원본·이전 정답 버전·봉인 평가 후보는 별도 보존했다. 이 폴더의 `manifest-v3.json`이 팀 공유 파일의 버전과 해시를 고정한다.

여기서 “수집했다”는 것은 트래픽·정답·출처를 확보했다는 뜻이다. **AP-EYE의 탐지 성능을 측정했다는 뜻은 아니다.**

## 3. 어느 파일을 어디에 쓰나

모든 팀 공유 파일은 [이 폴더](https://github.com/AP-EYE/workspace/tree/develop/docs/dataset/issue289-development-v1)에 있다. `*.jsonl.gz`는 gzip으로 압축한 JSON Lines로, 압축을 풀어 보면 한 줄이 요청 또는 모델 결정 한 건이다.

| 구분 | 규모 | 용도 |
|---|---:|---|
[`train-input.jsonl.gz`](train-input.jsonl.gz) + [`train-truth.jsonl.gz`](train-truth.jsonl.gz) | 정상 4,000세션 · 52,632요청 | 정상 동작 학습. 로그인·설정·예상된 인증 거부 같은 정상 흐름도 포함 |
[`calibration-input.jsonl.gz`](calibration-input.jsonl.gz) + [`calibration-truth.jsonl.gz`](calibration-truth.jsonl.gz) | 정상 800세션 · 10,528요청 | 학습 결과 보정. 학습에 쓴 세션과 분리 |
[`development-input.jsonl.gz`](development-input.jsonl.gz) + [`development-truth.jsonl.gz`](development-truth.jsonl.gz) | 정상 400세션과 공격 실행 · 11,461요청 | 개발 중 검증. 공격 요청도 있으므로 **정상 전용 학습에 합치지 않음** |
[`attack-process.jsonl.gz`](attack-process.jsonl.gz) | 모델 결정 823행 · AI 검증 실행 408회 | 이전 응답 ID → 모델의 다음 결정 → 실제 요청 ID 추적. 혼합 실행 201회는 408회에 포함 |
[`policy-observation-config.json`](policy-observation-config.json) | 앱별 설정 | 수집 당시 소유자·공개 허용 규칙의 관측 포인터. 정답 파일을 대신하지 않음 |
[`manifest-v3.json`](manifest-v3.json) | 7개 gzip의 크기·행 수·SHA-256 | 받은 파일의 버전과 무결성 확인 |

위의 요청 합계는 **74,621건**이다. 요청·세션·AI 실행은 다른 단위이며, 확인된 노출 요청 수를 독립 취약점 수로 세면 안 된다. 개발 정답에는 확인 노출 893건, 차단 401건, 불명 9건이 있다. 이 수량은 학습·보정의 정상 요청을 포함한 전체 74,621건과 서로 다른 분모다.

### 입력과 정답을 분리한 이유

`*-input`에는 모델이 관측할 수 있는 요청·응답 정보가 있다. `*-truth`에는 사람이 결과를 판정한 라벨이 있다. **같은 `request_id`로 1:1 연결**하되, 학습 또는 탐지 입력에 정답 라벨을 미리 넣으면 평가가 무의미해진다. `attack-process`는 공격 생성 과정을 설명하는 출처 자료이므로 탐지 입력에 자동으로 섞지 않는다.

세션을 다룰 때는 `session_key`로 같은 관측 세션을 묶고 `time`으로 순서를 본다. `run_key`는 독립 실행의 출처를 구분한다. `session_key`는 수집 세션·인증 지문에서 만든 가명이며 AP-EYE가 실제로 세션을 어떻게 포함하거나 2차 판정을 촉발했는지에 대한 결과는 아니다.

## 4. 처음 받았을 때 확인하는 순서

1. 저장소의 `develop`에서 [데이터 폴더](https://github.com/AP-EYE/workspace/tree/develop/docs/dataset/issue289-development-v1)를 받는다. gzip 파일 7개와 `manifest-v3.json`, `verify.py`, `example.py`가 같은 폴더에 있어야 한다.
2. 저장소 루트에서 아래 두 명령을 실행한다. Python 표준 라이브러리만 사용한다.

   ```powershell
   python docs/dataset/issue289-development-v1/verify.py
   python docs/dataset/issue289-development-v1/example.py
   ```

3. `verify.py`가 `verified_requests: 74621`, `ai_runs: 408`, `decision_rows: 823`을 출력하는지 확인한다. 파일 해시·크기·행 수, 입력/정답 ID 연결, 시간순과 정상 전용 분할도 검사한다. `example.py`는 개발 입력과 별도 정답을 `request_id`로 합쳐 노출 요청 한 건의 API와 응답 필드 이름을 출력한다.

Python에서 직접 읽을 때는 다음처럼 한 줄씩 처리한다.

```python
import gzip
import json

path = "docs/dataset/issue289-development-v1/train-input.jsonl.gz"
with gzip.open(path, "rt", encoding="utf-8") as stream:
    first_request = json.loads(next(stream))
print(first_request["request_id"], first_request["session_key"], first_request["api_id"])
```

## 5. 주요 필드와 해석

| 위치 | 필드 | 뜻 |
|---|---|---|
입력 | `request_id`, `time`, `session_key`, `run_key` | 한 요청과 그 시간순 세션·실행 연결 |
입력 | `app`, `method`, `api_id`, `status` | 대상 앱, API, HTTP 상태 |
입력 | `request_evidence`, `response_evidence` | 본문 필드 구조와 같은 값인지 비교할 수 있는 가명값. 원문 본문은 아님 |
입력 | `features`, `missing_reasons` | 계산된 8개 관측 피처와 계산할 수 없었던 이유 |
정답 | `attack_intent`, `truth_status` | 공격 의도와 확인된 결과를 각각 표시 |
정답 | `expected_authentication`, `expected_object_access` | 인증과 객체 인가의 기대 결과를 구분 |
공격 과정 | `based_on_request_ids`, `actual_request_ids`, `turn` | 모델이 참고했다고 기록한 이전 응답과 후속 실제 요청 |

공유 파일은 원본의 경로·쿼리·본문 값을 가명화하고 비밀번호·토큰·CVV 등 민감 필드를 제외했다. 같은 가명값의 일치 여부는 비교할 수 있지만 원문 HTTP를 복구할 수는 없다. 응답 필드는 최대 64개 leaf만 남겨 개발 요청 중 16건의 구조가 일부 잘렸다. 더 깊은 원문 판독은 비공개 원본과 출처 원장을 가진 수집 담당자에게 확인해야 한다.

## 6. 지금 사용할 수 없는 자료와 남은 일

평가 후보 **800정상 세션·17,168요청·484노출·53차단**은 위 공개 폴더에 **포함되지 않는다**. 별도로 봉인했으며 `final_eligible=false`다. 모델·피처·프롬프트·임계값 선택에 사용하지 않는다. [#289](https://github.com/AP-EYE/workspace/issues/289)의 설정 선택 후 최종 자료 사용 조건과, 로컬 수집 규격의 **동결 후 새 최종 실행** 조건을 구분해야 한다. 현 규격에 따르면 동결 후 새 실행과 적격성 판단이 남아 있다.

세션 문맥의 효과, 1차 미선별 공격의 추가 발견, 동반 요청별 2차 판정은 **이 파일을 이용해 앞으로 평가할 항목**이다. 현재 수량이 논문용 통계적 충분성을 보증하지 않는다. 모델이 보고한 이전 응답 ID에는 원본 오타로 연결되지 않는 참조 1건이 있으며 README와 검증기 결과에 그대로 표시된다.

자료를 수정하거나 추가하면 `manifest-v3.json`에 고정된 기존 파일과 혼동하지 않도록 새 버전과 해시를 만들어야 한다. `verify.py`의 민감값 패턴 검사는 전체 개인정보 검사가 아니므로 공유 파일을 바꾸면 별도의 민감정보 검토도 필요하다. 판단 근거와 변경 요청은 [#289](https://github.com/AP-EYE/workspace/issues/289)에 남긴다.
