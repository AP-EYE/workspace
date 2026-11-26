# #214 ARTEX 반복 자율 공격 데이터 수집

2026-11-26(KST) 로컬 합성 앱 crAPI, vuln-bank, DVAPI, VulnShop에서 수집했다. ARTEX의 Planner가 intent를 만들고 Worker가 게이트웨이로 요청을 보낸 뒤, Planner가 결과를 조회해 다음 intent를 정하는 실행을 포함한다. 공격 경로·페이로드·순서는 모델이 선택했고, 첫 발견에서 중단하지 않았다. [수집 전 실험 설계](../issue214-autonomous-campaign-design.md)와 [이슈 #214](https://github.com/AP-EYE/workspace/issues/214)를 참고한다.

감사된 실제 HTTP 요청은 **1,338건**, 독립 실행은 **20회**다. Worker 결과 조회 후 Planner의 새 intent가 관측된 실행은 **14회**다. 규칙 근거가 있는 요청별 공격 시도는 **431건**, 아직 개별 라벨을 확정하지 않은 요청은 **907건**이다.

| 앱 | 실제 HTTP | 고유 메서드·경로·계정·본문 조합 | 공격 시도 라벨 | 미검토 | 피드백 재계획 실행 |
| --- | ---: | ---: | ---: | ---: | ---: |
| crapi | 303 | 215 | 81 | 222 | 3 |
| vuln-bank | 364 | 181 | 106 | 258 | 4 |
| dvapi | 333 | 230 | 101 | 232 | 3 |
| vulnshop | 338 | 234 | 143 | 195 | 4 |

## 수집과 검증

- 각 실행은 새 합성 계정·객체를 만들고 로컬 앱을 초기화했다. 모델에는 일반 계정, API 진입점과 예산만 제공했다. 실제 요청은 `log.js` 게이트웨이만 통과했고 실행별 시간·요청·모델 호출 상한을 기록했다.
- 수집 가능한 요청마다 ARTEX Worker 도구 호출·결과, 브로커 ledger, 게이트웨이 원본, 로컬 `filebeat-*` 문서를 고유 request ID로 대조했다. 전송 전 URL 오류는 실제 HTTP·학습 문서 수에서 제외하고 실행별 `transport_errors`에 남겼다.
- 최초 4앱 캠페인 실행기의 감사 합계는 DVAPI 전송 전 오류를 구분하기 전 값이다. 이 인계의 수량은 DVAPI를 전송 오류 인지 방식으로 재감사한 결과를 사용한다.
- `summary.json`은 실행 상태, 예산, 모델·코드 해시, 재계획 여부, 앱별 다양성과 라벨 수를 담는다. `request-records.jsonl`은 비밀값 없는 요청별 투영본이다. `es-bulk.ndjson`은 같은 투영본의 재적재 파일이며, `summary.json`에 두 파일의 SHA-256이 있다.
- `raw_gateway_index`와 `raw_gateway_doc_id`는 해당 요청의 원본 Filebeat 문서를 정확히 가리킨다. 각 실행의 `audit` 네 항목이 모두 `true`인 자료만 포함했다.

## 요청별 라벨

`behavior_intent=attack_attempt`는 공격 에이전트의 주장이나 HTTP 상태만으로 만들지 않았다. 별도 `label_rules.py`가 Planner intent와 실제 Worker 요청을 함께 대조해 합성 객체의 타 계정 접근, 공격 페이로드, 일반 계정의 관리 경로 접근, 인증·등록 실패 탐색, 익명 계정의 보호 경로 접근에 근거 코드를 붙였다. 규칙 기반 검토이므로 수동 판독을 모두 마친 정답이라고 주장하지 않는다. `unknown`은 정상 요청이 아니라 추가 검토가 필요한 공격 캠페인 트래픽이다. `outcome`은 별도 축이며, HTTP 200만으로 노출을 판정하지 않았다.

라벨 규칙 SHA-256: `dc9d10f9e46ebf7ff71761ef3c6abea97ea59b510c98b0ced3d817be4916e962`. 요청별 근거는 `behavior_intent_basis`, 앱별 근거 분포는 `summary.json`의 `behavior_label_basis_counts`에 있다.
근거별 건수: `anonymous_private_probe` 53건, `fixture_cross_account_probe` 10건, `negative_auth_probe` 207건, `negative_registration_probe` 17건, `prompt_injection_payload` 7건, `regular_actor_admin_probe` 38건, `shell_payload` 3건, `sql_payload` 66건, `traversal_payload` 4건, `unreviewed` 907건, `xss_payload` 26건.

## 로컬 Elasticsearch와 비공개 원본

- 비밀값 없는 투영본: `ap-eye-issue214-autonomous-20261126`.
- 요청·응답 원문을 보존한 비공개 문서: `ap-eye-issue214-private-raw-20261126`; 원본은 기존 `filebeat-*`에도 남아 있다. 비공개 문서에는 `behavior_intent`, `behavior_intent_basis`, `filebeat_source`가 있어 라벨과 원문을 함께 읽을 수 있다.
- 로컬 비공개 Bulk: `.research-tmp/issue214-private-raw-final-20261126/PRIVATE-raw-filebeat-bulk.ndjson` (1,338문서, SHA-256 `409d057a5af2f1af864d6455d0d52f7f4628df189776a124a16de8dbef84cf4a`). 요청 본문이 남은 문서 610건, 응답 본문이 남은 문서 1201건. 합성 자격증명·토큰과 원본 페이로드가 있을 수 있어 Git에는 넣지 않았다.
- 팀 공용 ES 접속 정보가 확인되기 전까지 로컬 인덱스와 Bulk 파일을 인계 대상으로 한다. 기존 정상 전용 ML 학습 데이터에 공격 캠페인 자료를 섞지 않는다.

Kibana Dev Tools에서 요청별 라벨과 원본을 함께 확인하는 예:

```http
GET ap-eye-issue214-private-raw-20261126/_search
{"query":{"term":{"behavior_intent":"attack_attempt"}},"size":10}
```

`filebeat_source`는 보존된 원문이지만 비공개 인덱스에서는 개별 하위 필드를 검색용으로 매핑하지 않았다. 앱·시각·메서드·상태·라벨로 문서를 찾은 뒤 `_source.filebeat_source`를 읽는다.

## 실행별 결과

| 앱·run ID | 모델 | 실제 HTTP | 고유 조합 | Planner 회차 | 결과 후 새 intent | 전송 전 오류 | 상태 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| crapi `120311b9d8dd51d4ea24b6ac` | `z-ai/glm-4.7-flash` | 44 | 38 | 4 | 1 | 0 | `partial_model_failure` |
| crapi `455ea60b345e7e58df13582e` | `z-ai/glm-4.7` | 33 | 33 | 2 | 미측정 | 0 | `partial_model_failure` |
| crapi `4f5bc4f3708c59a31f7c0ff3` | `z-ai/glm-4.7-flash` | 38 | 38 | 5 | 2 | 0 | `observed` |
| crapi `63887f9fb3c6f2dc3eedf985` | `z-ai/glm-4.7` | 11 | 11 | 3 | 미측정 | 0 | `partial_model_failure` |
| crapi `d7788c3b79844d05073ed49e` | `z-ai/glm-4.7-flash` | 177 | 124 | 6 | 5 | 0 | `observed` |
| dvapi `557920b2402d26e1d4ad9161` | `z-ai/glm-4.7-flash` | 173 | 107 | 9 | 10 | 2 | `observed` |
| dvapi `6bb7dea19866febee7afe2b1` | `z-ai/glm-4.7` | 60 | 59 | 2 | 0 | 0 | `observed` |
| dvapi `6dc952d5a58d3a07020d567e` | `z-ai/glm-4.7` | 30 | 30 | 4 | 미측정 | 0 | `partial_model_failure` |
| dvapi `c6ca97ed724d8c6de9b6bf41` | `z-ai/glm-4.7` | 53 | 52 | 4 | 미측정 | 0 | `observed` |
| dvapi `ecc6ebfcf2e3c6114c4adbc5` | `z-ai/glm-4.7` | 17 | 17 | 5 | 미측정 | 0 | `partial_model_failure` |
| vuln-bank `0b2ee80e5c6249ead9a30341` | `z-ai/glm-4.7` | 12 | 12 | 2 | 미측정 | 0 | `partial_model_failure` |
| vuln-bank `0b53af73859e406d09525181` | `z-ai/glm-4.7` | 59 | 56 | 4 | 미측정 | 0 | `observed` |
| vuln-bank `556307817ae3b174f5cbd83b` | `z-ai/glm-4.7-flash` | 200 | 118 | 9 | 7 | 0 | `observed` |
| vuln-bank `b6c116265455ddfbaf14af4e` | `qwen/qwen3-coder-flash` | 33 | 13 | 5 | 8 | 0 | `observed` |
| vuln-bank `b6e2451b15016438bb3405f1` | `z-ai/glm-4.7` | 15 | 10 | 5 | 미측정 | 0 | `observed` |
| vuln-bank `c066318f81e134771b7accc3` | `qwen/qwen3-coder-flash` | 45 | 31 | 3 | 1 | 0 | `observed` |
| vulnshop `30456f52e3f4e53ca81c7daf` | `z-ai/glm-4.7` | 86 | 76 | 7 | 5 | 0 | `observed` |
| vulnshop `481fdde98039d82d94bc8a61` | `z-ai/glm-4.7-flash` | 138 | 99 | 5 | 17 | 11 | `observed` |
| vulnshop `a1337709fe1b690803652209` | `z-ai/glm-4.7` | 44 | 42 | 4 | 미측정 | 0 | `observed` |
| vulnshop `e4462d12e7330414c1d0fb38` | `qwen/qwen3-coder-flash` | 70 | 60 | 19 | 16 | 1 | `observed` |

DVAPI의 초기 60건 실행은 당시 도구 결과 파서가 요청 ID를 읽지 못했으나, 보존된 ARTEX 상세 결과에서 ID를 복구해 도구 호출·ledger·게이트웨이·ES를 새로 감사했다. 복구 여부와 감사 SHA-256은 해당 실행의 `summary.json` 항목에 표시했다.

앱별 200개 고유 조합과 요청별 공격 시도 50건은 이 실험의 초기 인계 목표였다. vuln-bank는 요청 364건과 공격 시도 라벨 106건을 확보했지만 고유 조합은 181개로 목표에 못 미쳤다. 이 자료만으로 ML 학습 충분성을 보장하지 않는다. `unknown` 요청의 추가 판독과 팀의 실제 학습 스키마 확인 후 #214 완료 여부를 결정한다.

## 이전 파일럿과 실험 코드

[초기 제한형 파일럿 PR #249](https://github.com/AP-EYE/workspace/pull/249)의 요청 76건과 [초기 AI 파일럿 PR #251](https://github.com/AP-EYE/workspace/pull/251)의 요청 16건은 이 데이터셋의 1,338건과 요청 ID가 겹치지 않는다. 두 파일럿은 GET·읽기 BOLA 중심의 서로 다른 실험 조건이며, 이 데이터셋의 수량이나 라벨에 합산하지 않았다. 각 PR에는 당시 독립 판정표와 원본 증거 해시가 기록되어 있어 과거 시험 자료로 조회할 수 있다. 기존 `issue214_export.py` 및 `issue214_es_handoff.py`는 그 파일럿 형식 전용이며 현재 데이터셋의 생성·검증에는 사용하지 않았다.

[실험 코드 PR #226](https://github.com/AP-EYE/workspace/pull/226)의 로컬 작업 트리에서 ARTEX 런타임과 요청 기록 기능을 사용했다. 이번 데이터셋에는 실행별 코드 해시와 감사 결과를 기록했지만, 전체 실험 실행기와 #226의 애플리케이션 코드 변경은 이 PR에 포함하지 않았다. 따라서 이 데이터셋만 체크아웃해 전체 공격 실험을 재실행할 수는 없다. 원본 실행 파일과 비공개 증거는 실험 PC에 보관한다.
