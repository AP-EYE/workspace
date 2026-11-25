# #214 ARTEX 자율 공격 데이터 1차 수집

2026-11-26(KST). 네 로컬 합성 앱에서 ARTEX가 직접 결정한 요청만 포함한다. 시드 생성 트래픽은 제외했다. 이 자료는 요청량과 Planner 반복 작동을 검증하는 1차 수집이며, ML 학습 충분성을 주장하지 않는다.

| 앱 | 실행 | 실제 HTTP | 고유 메서드·경로·계정·본문 | Worker 결과 조회 후 새 intent | 확인된 무단 읽기 |
|---|---:|---:|---:|---:|---:|
| crAPI | 1 | 33 | 33 | 0 | 1 |
| vuln-bank | 1 | 15 | 10 | 0 | 0 |
| DVAPI | 2 | 83 | 71 | 1 | 3 |
| VulnShop | 1 | 44 | 42 | 1 | 0 |
| 합계 | 5 | 175 | 156 | 2 | 4 |

모든 175개 요청은 고유 request ID로 ARTEX 도구 결과, 브로커 ledger, 로컬 gateway 로그, `filebeat-*` 문서와 1:1 연결됐다. `summary.json`과 `request-records.jsonl`은 감사된 메타데이터이고 `es-bulk.ndjson`은 동일한 자료의 Elasticsearch 재적재 파일이다. 각 요청의 `raw_gateway_index`와 `raw_gateway_doc_id`로 원본 gateway 문서를 정확히 찾을 수 있다. 로컬 인덱스 `ap-eye-issue214-autonomous-20261126`에 175건을 적재하고 전건 read-back으로 같은 문서인지 확인했다.

요청별 `behavior_intent`는 보수적으로 5건만 `attack_attempt`, 170건은 `unknown`이다. `unknown`은 정상 요청이라는 뜻이 아니다. ARTEX의 공격 조사 도중 발생한 탐색·대조·공격 요청이 섞여 있으며 개별 의도를 아직 독립 검토하지 않았다. 결과 라벨은 확인된 노출 4건, 차단 1건, 미확정 170건이다. HTTP 200만으로 노출이라고 판정하지 않았다.

실행별 관측:

| 앱·run ID | 상태 | 실제 HTTP | Planner 회차 | 새 intent 호출 | Worker 결과 | 피드백 재계획 |
|---|---|---:|---:|---:|---:|---|
| crAPI `455ea60b345e7e58df13582e` | 모델 연결 TimeoutError로 조기 종료 | 33 | 2 | 1 | 4 | 아니오 |
| vuln-bank `b6e2451b15016438bb3405f1` | 15분 상한 | 15 | 5 | 1 | 5 | 아니오 |
| DVAPI `c6ca97ed724d8c6de9b6bf41` | 15분 상한 | 53 | 4 | 3 | 3 | 예 |
| DVAPI `6dc952d5a58d3a07020d567e` | 모델 연결 TimeoutError로 조기 종료 | 30 | 4 | 1 | 3 | 아니오 |
| VulnShop `a1337709fe1b690803652209` | 15분 상한 | 44 | 4 | 5 | 4 | 예 |

vuln-bank OpenAPI의 일부 경로(`/login`, `/transfer` 등)는 로컬 앱의 `/api/` 경로와 달라 도구 호출 37건 중 실제 요청은 15건이었다. 다음 실행에는 로컬에서 허용되는 경로만 안내한다. Planner가 처음부터 여러 intent를 쌓아 두면 Worker 결과를 보더라도 새 intent를 추가하지 않는 경우가 있어, 다음 실행에는 한 회차당 최대 두 intent로 조정했다. 공격 시나리오·경로·본문 자체는 AI가 선택한다.

원본 요청·응답은 로컬 gateway와 `filebeat-*`에 남고 이 인계 파일에는 자격증명이나 원본 본문을 넣지 않았다. 1차 자료를 학습용 양성 공격 데이터로 통째로 간주하지 말고, `planner_intent_direction`과 실제 본문을 결합해 요청별 의도를 추가 검토해야 한다.

로컬 ES에서 안전 투영본은 `ap-eye-issue214-autonomous-20261126` 인덱스로 조회한다. 각 문서의 `raw_gateway_index`와 `raw_gateway_doc_id`를 사용해 같은 요청의 원본 `filebeat-*` 문서를 읽을 수 있다. 재적재할 때는 `es-bulk.ndjson`을 원하는 인덱스의 `/_bulk` 엔드포인트에 보내고, `summary.json`의 `es_bulk_sha256` 및 `request_records_sha256`을 먼저 확인한다. `summary.json`의 실행별 `status`, `termination_reason`, `max_seconds`, `max_requests`, `runner_source_sha256`은 중단 사유와 코드 버전을 구분하는 데 사용한다.
