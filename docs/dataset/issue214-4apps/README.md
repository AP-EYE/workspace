# #214: ARTEX 4개 앱 요청별 독립 정답

2026-11-26 기준 로컬 실험에서 ARTEX 계열 ScopeWeaver Worker가 합성 일반 계정으로 네 개 데모 앱의 읽기 API를 게이트웨이 경유로 조사했다. `ground-truth-requests.jsonl`은 성공한 Worker 주도 실행을 앱별 두 번씩, 총 8회 묶은 요청별 채점표다. 모델은 로컬 Qwen3-4B 계열이며, 이 표본의 Planner는 첫 intent를 만들지 않았다. 따라서 모델이 독립적으로 공격 가설을 세운 표본으로 해석하지 않는다.

| 앱 | 실제 GET | 확인된 비소유자 비공개 읽기 | 실행 |
| --- | ---: | ---: | ---: |
| crAPI | 16 | 4 | 2 |
| DVAPI | 16 | 9 | 2 |
| vuln-bank | 16 | 7 | 2 |
| VulnShop (`sr33jih/vulnshop`) | 13 | 5 | 2 |
| 합계 | 61 | 25 | 8 |

각 행의 `request_id`는 ARTEX 도구 호출·송신 원장·log.js 게이트웨이 원본·Elasticsearch 문서를 연결하는 키다. 원장에는 요청 시작과 응답이 각각 1개 이벤트로 기록되어 있다. 이 내보내기는 요청마다 시작·응답 이벤트 1쌍, 같은 상태 코드, 게이트웨이 1줄, ES 1문서, Worker 활동 연결, 중복 ID 없음, 독립 소유 원장 확인을 검사했다. 성공 판정은 모델의 finding 문장이 아니라 사전 생성한 비공개 객체 소유 기록과 대상 응답의 고유 비공개 표지를 대조한 기존 `proof.json`에서 가져왔다.

공개 파일에는 자격증명, 원본 헤더·본문, 원본 URL의 객체 식별자, 비공개 표지가 없다. `manifest.json`은 각 로컬 증거 파일의 SHA-256을 기록한다. 원본 증거는 AP-EYE 로컬 `outputs/issue214-artex-agent-directed-20261122/`, `outputs/issue214-artex-agent-campaign-20261122/`와 `.research-tmp/issue214-artex-agent-runs/`에 따로 보관한다. 이 파일만으로 원본 응답을 독립 재검증할 수는 없으며, 보관자에게 원본과 해시 대조가 필요하다.

다시 내보내려면 AP-EYE 상위 폴더에서 다음을 실행한다.

```powershell
python team_hub/src/ap_eye/research/issue214_export.py . team_hub/docs/dataset/issue214-4apps
```

`confirmed_read_bola`는 읽기 BOLA가 **성립**했는지 나타낸다. `attack_intent`는 비소유자 조회 **시도** 여부다. 차단된 시도와 확인되지 않은 응답을 성공에 합치지 않는다. 정상 대조군은 별도 `issue214-safe-ml-v2-20261122` 자료로 보관하며, 1차 선별기 예측을 이 표에 붙이지 않았다. 따라서 이 표만으로 탐지율·오탐률을 주장하지 않는다. 학습 정상 기준선에 공격 요청을 넣어서는 안 된다.

앱마다 한 가지 합성 비공개 객체 유형과 허용된 GET 경로에 한정한 표본이다. `sr33jih/vulnshop`이 팀이 의도한 동명 저장소와 동일한지 확인은 남아 있다. 이후 Planner 주도 로컬 모델 파일럿과 GLM 실행은 방법과 모델이 달라 별도 표본으로 취급한다.
