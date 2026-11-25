# #214 AI 자율 공격 요청 데이터: 로컬 Elasticsearch 인계

## 용도와 범위

외부 ARTEX Planner가 공개 GET 목록과 합성 계정 A/B1/B2를 받아 읽기 전용 보안 가설과 실행 순서를 직접 정했다. Worker의 실제 요청은 AP-EYE `log.js` 게이트웨이를 통과했고 Filebeat가 이 PC의 Elasticsearch `filebeat-*`에 적재했다. 호스트는 로컬 대상, 합성 계정, GET, 실행 시간과 요청 수를 제한했다. 이는 전체 인터넷이나 모든 공격 종류에 대한 자유 공격 기록이 아니다.

이 폴더는 **AI가 보낸 요청**과 **독립적으로 확인된 결과**를 구분한다. `200`이나 AI의 최종 설명만으로 취약점이라고 표시하지 않는다. 전체 건수와 앱별 실행·모델·프롬프트 해시는 `manifest.json`이 기준이다.

| 앱 | AI 모델 | 게이트웨이·ES 1:1 요청 | 독립 확인된 비인가 조회 |
| --- | --- | ---: | ---: |
| VulnShop | GLM 4.7 Flash | 6 | 2 |
| crAPI | GLM 4.7 Flash | 2 | 1 |
| DVAPI | GLM 4.7 | 4 | 1 |
| Vuln-bank | GLM 4.7 | 4 | 1 |
| 합계 | | **16** | **5** |

각 가설은 ARTEX Planner가 생성했다. 네 가설 모두 결과적으로 객체 단위 인가를 다뤘지만, 실행 목표에 BOLA 경로나 객체 ID를 지정하지 않았다. VulnShop과 crAPI 실행에는 게이트웨이로 나가지 않은 도구 결과가 각각 2건, 6건 있어 전체 도구 호출 감사의 `worker_activity_join`은 `false`다. 실제 전송된 요청 8건은 개별 request ID, 게이트웨이 줄, ES 문서가 모두 1:1로 맞았고, DVAPI와 Vuln-bank는 전체 도구 호출 감사도 통과했다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `manifest.json` | 앱별 실행 ID, AI가 작성한 가설, 요청 수, Planner·게이트웨이·ES 감사 해시 |
| `es-request-index.jsonl` | 실제 게이트웨이 요청과 ES 문서를 조인할 `X-Request-ID`, 상태, AI intent ID, 검토 상태 |
| `request-evidence.jsonl` | 요청별 합성 계정·객체 소유자 별칭, 게이트웨이/ES 문서 수, 비공개 표식 확인, 독립 판정 근거 |
| `confirmed-attack-requests.jsonl` | 합성 객체의 소유권과 실제 응답을 독립 대조해 확정된 비인가 조회 요청만 추출 |
| `es-bulk.ndjson` | 본문·쿠키·토큰 원문을 제외한 ES Bulk 적재용 투영본. 반복 적재해도 같은 문서 ID를 갱신한다. |

`request_role=unreviewed`와 `outcome_label=unreviewed`는 정상/공격 정답이 아니다. AI가 보안 작업 중 보낸 정찰·자기 객체 조회·공개 API 조회도 포함된다. `confirmed_unauthorized_read`만 현재 독립 확인된 양성 예시다. AI의 가설이 반증된 실행과 도구에서 차단된 호출을 성공 공격으로 세지 않는다.

수집 중 제외한 실행도 있다. DVAPI의 공개 프로필 경로를 비공개로 오해한 가설은 앱 문서·구현에서 반증됐다. 다른 초기 실행은 식별자 탐색만 하거나 모델 전송 오류로 끝났다. 해당 실행은 이 인계 파일의 공격 양성 건수에 포함하지 않았다.

## 로컬 ES 조회

원본은 이 PC의 `http://127.0.0.1:19200/filebeat-*`에 있고, `ap_eye.request.headers.x-request-id`로 `es-request-index.jsonl`과 조인한다. 인계용 투영본은 같은 로컬 ES의 `ap-eye-issue214-ai-attack-v1` 인덱스에 적재한다. 이 주소는 외부 팀원이 직접 접속할 수 있는 공용 ES 주소가 아니다.

다른 로컬 ES에 투영본을 재적재할 때는 `curl.exe`가 비밀번호를 프롬프트로 받게 한다. 응답의 `errors`가 `false`인지 확인한다.

```powershell
curl.exe -u elastic -H 'Content-Type: application/x-ndjson' --data-binary '@es-bulk.ndjson' 'http://127.0.0.1:19200/_bulk?refresh=wait_for'
```

투영본에는 `@timestamp`, `url.path/query`, 요청·응답 상태와 바이트 수, 지연 시간, 가명화된 인증 지문, 실행·가설 ID, 검토 라벨만 있다. 원본 HTTP 본문과 비밀값은 Git 산출물에 없다. 원본과의 1:1 관계는 각 실행의 감사 해시 및 로컬 증거 파일로 검증했다.

## ML 사용 구분

현재 `train_ml_screening.py`의 PyOD 모델은 **정상 요청만** 담은 `baseline_windows`로 학습한다. 이 AI 캠페인을 그 기준선에 섞으면 학습 의미가 바뀐다. 공격 양성 예시가 필요한 별도 학습·평가 실험은 `confirmed-attack-requests.jsonl`부터 사용하고, 나머지 요청은 독립 검토 후 라벨을 확정한다. 적은 확정 건수만으로 모델 성능을 주장하지 않는다.

## 재생성

`src/ap_eye/research/issue214_es_handoff.py`는 로컬 실행 디렉터리의 요청 원장, Planner 증거, 게이트웨이/ES 감사를 확인한 뒤 이 파일들을 만든다. 원본 실행 디렉터리에는 합성 계정 자격증명과 응답 본문이 있어 Git에 올리지 않는다. 공개 manifest의 SHA-256 값은 같은 로컬 증거를 대조할 때 사용한다.
