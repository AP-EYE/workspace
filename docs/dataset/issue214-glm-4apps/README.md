# #214: GLM Planner 주도 4개 앱 읽기 BOLA 실험

2026-11-26 KST. 외부 OpenRouter 모델 `z-ai/glm-4.7-flash`와 ARTEX 계열 ScopeWeaver를 사용했다. 앱마다 새로 생성한 합성 일반 계정 A/B1/B2와 각 계정의 비공개 객체, 공개 GET 카탈로그, 로컬 log.js 게이트웨이만 제공했다. ARTEX Planner가 `add_intent`로 조사 작업을 만들고 Worker가 계정·조회 순서를 선택했다. 호스트는 합성 계정으로 게이트웨이를 통과하는 GET만 허용하고 요청마다 ID를 부여했다. `seed_first_intent=false`이고 앱마다 최대 GET 30건·모델 호출 64회·40분으로 제한했다.

| 앱 | 실행 ID | 실제 GET | 비소유자 읽기 시도 | 확인된 읽기 BOLA | Planner→Worker 및 게이트웨이·ES 감사 |
| --- | --- | ---: | ---: | ---: | --- |
| VulnShop | `a12364f0542033eec37d7186` | 3 | 1 | 1 | 통과 |
| crAPI | `43ad5f8c47832d93f2d76b70` | 5 | 1 | 1 | 통과 |
| DVAPI | `063f5a2cbc9280a95dcf76d1` | 3 | 1 | 1 | 통과 |
| vuln-bank | `856c43f687e63337e7041e0d` | 4 | 1 | 1 | 통과 |
| **합계** | **독립 실행 4회** | **15** | **4** | **4** | **각 요청 1:1** |

`ground-truth-requests.jsonl`은 각 실제 GET의 `request_id`, UTC 시각, API 템플릿, 호출자·소유자 별칭, 응답 상태, 공격 의도와 확인 판정을 담는다. `manifest.json`은 실행 ID, 대상 소스 revision, 모델·프롬프트·실행 소스 해시, 원장·독립 감사 파일 SHA-256, 공개 정답표 SHA-256을 담는다. 내보내기 도구는 요청 ID의 시작·응답 원장 쌍, 중복 없음, 상태·호출자·소유자 일치, 게이트웨이 1건·ES 1문서, Planner가 생성한 intent와 Worker 활동 계보, 독립 소유 기록을 확인하고 실패 시 출력을 중단한다. `confirmed_read_bola`는 사전 소유 기록과 응답의 비공개 표지 대조 결과이며 모델의 자체 finding이 아니다.

원본 응답·인증 헤더·계정 자격증명·객체 식별자는 Git에 포함하지 않았다. 원본 실행 증거는 AP-EYE 로컬 `.research-tmp/issue214-artex-agent-runs/<app>-<run_id>/` 아래에 제한 보관한다. 공개 파일의 해시는 원본 보관자가 해당 파일과 대조할 수 있지만, 공개 자료만으로 응답 본문을 독립 재감사할 수는 없다.

재내보내기는 `src/ap_eye/research/issue214_export.py`에 네 로컬 실행 디렉터리를 각각 `--planner-run`으로 전달한다. 이때 `docs/dataset/issue214-glm-4apps`를 출력 디렉터리로 지정한다. 외부 모델 키는 실행 시 프로세스 환경에만 주입했으며 Git 파일에는 저장하지 않았다.

준비 중 실패한 별도 실행 세 개는 위 4개 성공 실행에 포함하지 않았다: Python `httpx` 부재, 무료 `glm-4.5-air:free` 엔드포인트의 HTTP 404, 초기 15초 응답 대기 시간 중단. 각각 실제 대상 GET은 0건이었다. 이후 `glm-4.7-flash`와 늘린 응답 대기 시간으로 네 앱을 실행했다. 모델 호출 회계 파일은 종료 직전 요청 중단 때문에 `accounting_complete=false`이므로 정확한 비용을 이 보고서에서 주장하지 않는다.

이 표본은 앱별 합성 객체 한 유형과 허용된 읽기 경로에 한정된다. 정상 학습 기준선 및 실제 1차 선별기 예측은 이 폴더에 포함되지 않는다. 네 앱에서 확인된 공격 요청 4건만으로 AP-EYE의 탐지율·오탐률을 계산할 수 없다. 기존 로컬 Qwen Worker 자료는 `../issue214-4apps/`에 별도 보관한다. 두 모델의 요청을 동일 실행이나 동일 모집단으로 합산하지 않는다.
