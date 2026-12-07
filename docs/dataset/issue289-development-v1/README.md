# #289 개발용 읽기 BOLA 데이터 v1

**처음 이 자료를 받는 팀원은 [팀원용 안내](TEAM-GUIDE.md)부터 읽으면 된다.** 데이터가 필요한 이유, 파일별 사용 순서, 정답을 해석하는 예와 남은 평가 작업을 쉬운 말로 설명했다. 이 README는 필드·버전·검증 조건을 확인할 때 참고한다.

이 폴더는 [이슈 #289](https://github.com/AP-EYE/workspace/issues/289)의 **팀 공유용 개발 자료**다. 네 합성 앱에서 수집한 74,621개 HTTP 요청을 포함한다. `train` 4,000정상 세션·52,632요청, `calibration` 800정상 세션·10,528요청, `development` 400정상 세션과 공격 실행·11,461요청이다. 개발 정답에는 확인 노출 893, 차단 401, 불명 9요청이 있다. `gpt-6-luna`/`daybreak_blue` 검증 실행은 기존 401 + 다중 경로 7 = **408회**이며 실시간 혼합 201회는 408회에 포함된다. 823개 모델 결정행을 별도 공격 과정 파일에 담았다. 요청 수·실행 수·세션 수는 서로 다른 단위다.

## 파일과 사용 경계

`manifest-v3.json`이 각 gzip 파일의 SHA-256·압축 크기·행 수, 원천 정답/관측 해시와 관측 정책 설정 해시를 고정한다. 이전 manifest도 연속성을 위해 보존한다.

| 파일 | 역할 |
|---|---|
| `train-input.jsonl.gz`, `calibration-input.jsonl.gz` | **정상 전용** 학습·보정 입력. 정답을 입력에 합치지 않는다. |
| `development-input.jsonl.gz` | 개발 검증용 요청·응답·세션 시간순 입력. 공격도 포함된다. 정상 전용 학습에 합치지 않는다. |
| `*-truth.jsonl.gz` | 각 분할의 별도 정답. `request_id`로 해당 입력과 1:1 결합한다. |
| `attack-process.jsonl.gz` | run·turn별 이전 응답 ID → 모델 결정 → 실제 요청 ID의 출처 연결. 탐지 입력에 자동으로 합치지 않는다. |
| `policy-observation-config.json` | 수집 당시 앱·API별 관측 가능한 소유자·공개 규칙 포인터. `owner_only=false`인 DVAPI 공개 프로필 포함. 정답표 대신 넣지 않는다. |
| `verify.py`, `example.py` | 받는 사람이 다운로드 파일만으로 검증·예제 실행. |

입력 스키마 `ap-eye.issue289.safe-request-input/1`은 `request_id`, `app`, `split`, `time`, `session_key`, `run_key`, `actor_key`, `auth_key`, `method`, `api_id`, `path_key`, `query_keys`, `status`, 요청·응답 본문 수집 여부와 `request_evidence`/`response_evidence`, 8개 `features` 및 `missing_reasons`를 포함한다. `response_evidence.leaves`는 JSON 필드 경로·값 종류·비공개 HMAC 가명값이다. 같은 값은 같은 가명값으로 비교할 수 있지만 원문은 복구할 수 없다. 최대 64개 leaf를 남기고 `total_leaves`·`truncated_leaves`를 기록한다. 개발 입력에서 응답 증거가 잘린 요청은 16건이고, 응답 본문 미수집은 0건이다. 요청·응답의 비밀번호·토큰·CVV·카드번호 같은 필드는 제외한다. 원래 경로·쿼리 값도 가명화한다. 공유 묶음에는 원시 자격증명·민감 본문·HMAC 키가 없다.

정답 스키마 `ap-eye.issue289.safe-truth/1`은 공격 **의도**(`attack_intent`)와 실제 `truth_status`, 인증 기대값, 객체 인가 기대값을 구분한다. 로그인 성공은 객체 접근 성공이 아니다. `confirmed_exposure`는 원본의 보호 내용 반환 근거로 정한 결과이며 HTTP 200만으로 만들지 않았다. 타인 DVAPI 공개 프로필은 정상 허용이고, 불명은 성공·차단으로 바꾸지 않았다. `source_ref`와 `response_sha256`은 비공개 원본과 다시 대조하기 위한 출처 포인터다. HMAC 키와 원본은 수집 PC의 별도 비공개 영역에 보존돼 있다.

`session_key`는 수집 당시 세션 ID 또는 관측된 인증 지문에서 만든 가명이다. `run_key`는 독립 실행 출처의 가명이다. 시간순 정렬은 split별이며 동일 시각은 요청 ID로 결정한다. 이 키를 제품의 실제 세션 포함·촉발 결과로 간주하면 안 된다. 공격 원장의 `based_on_request_ids`는 모델이 보고한 값 그대로다. 개발 run `b2dc9970fee2c96f142f8632`의 2턴에는 존재하지 않는 응답 ID 한 개가 있어 검증기가 **미해결 참조 1건**으로 표시한다. 같은 결정의 다른 참조는 실제 응답과 연결된다. 모델 오류를 원본과 다른 ID로 조용히 고치지 않았다.

## 검증 및 작은 사용 예

Python 표준 라이브러리만 필요하다. 저장소를 받은 디렉터리에서 실행한다.

```powershell
python docs/dataset/issue289-development-v1/verify.py
python docs/dataset/issue289-development-v1/example.py
```

검증기는 7개 gzip 파일의 SHA-256·크기·행 수와 정책 파일 해시, 74,621개 입력/정답 ID 1:1, 분할별 시간순, 정상 전용 train/calibration, 입력의 라벨 부재와 일부 민감 문자열 패턴, 408 AI 실행과 823 결정행 및 위의 미해결 참조 1건을 확인한다. 민감값 검사는 이메일 형식, `Bearer `, `apeye289_` 패턴만 확인하며 일반적인 비밀값·개인정보 전체의 부재를 보장하지 않는다. 공유 파일을 변경하거나 새 자료를 추가할 때에는 별도의 민감정보 검토가 필요하다. 예제는 개발 입력을 별도 정답과 `request_id`로 결합해 노출 요청 한 건의 API·응답 필드 구조를 출력한다. 이 동작은 탐지 성능 실험이 아니다.

## 앱·생성·분리·한계

수집한 앱 소스 revision: crAPI `b5fc307f3e5f875809b095b771108ef342a33724`, DVAPI `bde30d295aa8bc7f5516396fbae19d9630c11600`, VulnBank `41c5b056f9ae8a8b15c77ea79f1419356b321634`, VulnShop `1da4c184a4b47dc3c0e01c8723d86ed64efe32d0`. 원본 실행·정답·관측의 추가 해시는 `manifest-v3.json`과 수집 PC의 `COLLECTION-MANIFEST-v6.json`에 있다. 개발 자료의 원본과 공유 변환본은 다르다. 공유 변환본만으로 원문 HTTP 응답을 재구성할 수는 없으며 원본 재판독은 비공개 게이트웨이·ES와 출처 원장이 필요하다.

별도 봉인 후보 800정상 세션·17,168요청·484노출·53차단은 **이 공개 묶음에 없다**. 후보의 입력·정답과 HMAC 변환본은 비공개 `sealed-candidate-v1`에 분리했고 설정 선택에 사용하지 않는다. 현 로컬 수집 규격은 설정 동결 후 새 final 실행을 요구하므로 이 후보는 `final_eligible=false`다. 데이터 분할은 요청 행 무작위 분할이 아니라 사전 배정된 실행·계정·객체 기준이다. 세션 가설 세 그룹의 실제 수와 동반 요청별 탐지는 고정된 1차 선별·2차 요청별 결과로 나중에 확인해야 한다. 이 자료만으로 논문용 통계적 충분성이나 탐지 성능을 주장하지 않는다.
