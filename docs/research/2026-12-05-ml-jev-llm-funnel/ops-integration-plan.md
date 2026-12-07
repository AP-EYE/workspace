# ops에 규칙 필터·Jev·규칙 사실 판정 붙이기: 작업 계획

#312 측정 순서(규칙 필터 → ML → Jev → 규칙 사실 → 판정 LLM → 대시보드)를 운영 서비스에서 실제로 돌리기 위한 계획이다. 2026-12-05 작성.

#316 리뷰 반영: 자동 수집은 정규화 중 요청 단위 필터를 적용하고, 창 단위 규칙과 ML 결과가 Jev 단계로 이어질 때만 외부로 요청을 보낸다. 규칙·SemIf 소유자 신호로 2차에 직행하거나, 규칙 필터에서 모두 제외되거나, ML이 정상으로 선별한 창은 Jev 호출을 건너뛴다. 당시 수집에서 Jev 답변을 얻지 않은 요청은 이후 재평가에서 검토 대상으로 남길 수 있다. 경로 템플릿이 확인되지 않은 요청은 모든 경로 조각을 가명화한다.

## 지금 ops 구조 (develop)

- 수집: `ops/auto_ingest.py`가 게이트웨이 로그 파일을 읽어 `operations.normalize_events`로 이벤트를 만든다. 인벤토리 API 템플릿에 맞는 경로만 `api_id`가 붙는다.
- 1차: `ops/live_analysis.evaluate_import`가 (api_id, actor, 60초 창)마다 규칙 → (SemIf 소유자) → ML 순으로 `routing.route_first_stage`를 만든다.
- 2차: 창이 끝나면 `ops/stage2_jobs.enqueue`가 `prepare_routed_input`으로 입력을 만들고 `analyze_stage2`를 부른다.
- 대시보드: `ops/operations.py`가 분석 기록과 2차 결과를 보여 준다.
- Jev와 요청 단위 규칙 필터는 운영 코드에 없다(실험 스크립트에만 있다).

## 바꿀 것

| 순서 | 내용 | 파일 | 확인 |
|---|---|---|---|
| 1 | 요청 단위 규칙 필터: 2xx 아님, 공개·본인 범위 API, 객체 없는 2xx. 공개·본인 범위 목록은 검토된 설정 파일로 받는다 | `screening/prefilter.py`(새), 설정 예시 `src/examples/prefilter-artex.json` | 단위 테스트, #304 `prefilter.py`와 656건 결과 일치 |
| 2 | Jev 클라이언트: 기준 요청 + 직전 3건 가명화, 정책(owners·owner_only), 요청자 신원(selves). 키는 `TYPESAFE_API_KEY` | `screening/jev.py`(새, `research/jev_probe.py` 재사용) | 응답 대역 단위 테스트, 실제 1건 호출 |
| 3 | 라우팅: 규칙 필터에서 빠지면 `no_signal`, ML 뒤에 Jev. Jev normal이고 요청자≠소유자가 아니면 `no_signal` | `model/routing.py`, `ops/live_analysis.py`, `ops/stage2_jobs.routing_inputs` | 기존 라우팅 테스트 통과 + 새 분기 테스트 |
| 4 | 규칙 사실로 판정되면 LLM을 부르지 않음: 거부+반환+요청자 확인 → BOLA, 허용+반환+요청자 확인 → 정상 | `model/stage2_generation.fact_decision` 또는 `model/stage2.analyze_stage2` | 4B 실측(이 폴더 `funnel.json`의 `llm.facts_vs_llm`)으로 근거 확인 후 |
| 5 | ARTEX 투입: 비공개 원본을 게이트웨이 로그 줄로 바꿔 auto-ingest 경로에 넣는다. 4개 앱 API 템플릿과 소유자 설정을 인벤토리에 등록 | `.runtime/`(Git 밖), 설정 | Docker 서비스에서 대시보드에 판정이 뜨는지 화면 확인 |
| 6 | 단계별 건수를 대시보드 기록에서 다시 세어 실험 스크립트 결과와 비교 | 보고서 | 같은 건수면 통과 |

## 열린 질문

- ops는 요청 단위가 아니라 (API, 요청자, 60초) 창 단위다. 규칙 필터와 Jev를 창의 기준 요청(anchor) 하나에 적용할지, 창 안 요청 전부에 적용할지 정해야 한다. 기본안: 창 안 요청 중 하나라도 필터를 통과하면 창은 다음 단계로 간다.
- SemIf 소유자 분기(#301)와 Jev를 같이 둘지. 기본안: Jev 단계로 대체하되 SemIf 코드는 지우지 않고 선택자로 남긴다.
- 공개·본인 범위 목록과 Jev 정책표는 지금 정답표 작업에서 사람이 정했다. 운영 설정으로 쓰려면 앱 명세 기준으로 다시 검토해야 한다.
- `routing.py`, `live_analysis.py`는 팀원 코드(#258·#290·#301)와 겹친다. PR 전에 담당자 리뷰가 필요하다.
