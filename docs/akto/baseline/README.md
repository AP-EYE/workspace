# Akto baseline 측정 — 정답 96개 대조표 (이슈 #15)

담당: 임성빈(heahgo). 기한: 2026-10-17. 산출물: 96개 사례별 정답 ↔ Akto 결과 대조표와 결과 요약 1쪽.

연결 이슈: #16 중간발표(10/23 20분)에 이 결과를 발표 파트로 제공한다.

## 정정: 96개 원시 기록은 이미 레포에 있다

처음 이 작업을 시작할 때는 96개 사례별 원시 기록(계정·조회대상·반환값·엔드포인트)이 레포에 없다고 판단했다. 그런데 develop을 최신화해 보니 심재훈(J4EH00N)이 2026-10-11에 올린 PR #19(브랜치 docs/18-dataset-validation-scripts)가 정확히 이 데이터를 담고 있었다.

- 위치: docs/dataset/validation-2026-10-06/cases.jsonl (136줄 = wger 60 + Memos 36 + VAmPI 40)
- 각 줄에 case_id, 요청자(requester), 소유자(owner), 엔드포인트(path), 실제 HTTP status·응답 본문, 사람이 정한 정답(gold_label: NORMAL/BOLA), 그리고 아직 비어있는 detector_verdict가 있다.
- 자세한 선정 근거와 고정 이미지(wger 2.4/2.5, Memos 0.9.0, VAmPI) digest는 docs/dataset/validation-2026-10-06/README.ko.md에 있다.
- docs/dataset/validation-2026-10-06/excluded.jsonl에 앱 오류로 제외한 mealitem 경로 20건의 사유가 있다.

즉 정답(gold_label)까지는 이미 확정돼 있고, 비어있는 건 Akto판정(detector_verdict) 뿐이다. 이 폴더의 역할은 그 96건을 대조표 스키마로 변환하고, 10/13 Akto 실행값이 오면 Akto판정 칸을 채워 맞힘/오탐/놓침을 집계하는 것이다.

재실행은 하지 않았다. docs/dataset/validation-2026-10-06/README.ko.md의 재실행 절은 Docker+uv+Windows PowerShell로 wger/Memos/VAmPI를 직접 띄워 136개 HTTP 요청을 재현하는 절차인데, 이미 그 결과가 cases.jsonl로 커밋돼 있어 다시 돌릴 필요가 없었다.

## 이 폴더의 파일

| 파일 | 내용 |
|---|---|
| build_answer_key.py | docs/dataset/validation-2026-10-06/cases.jsonl에서 app이 wger/Memos인 96건만 뽑아 answer-key.csv로 변환한다. 행위자(자기/타인/비로그인/잘못된인증)는 requester·owner를 비교해 자동으로 판정한다. 원본이 갱신되면 다시 실행해서 answer-key.csv를 재생성한다. |
| answer-key.csv | 96행 실데이터(1~60 wger, 61~96 Memos). 번호·앱·버전/모드·행위자·객체/엔드포인트·조회방식·정답은 이미 채워져 있다. Akto판정은 TBD(10/13 Akto 실행 필요) — 그 외엔 비어 있다. |
| label-rules.csv | 참고용 배경 규칙표(선정 결과 문서·arch/BOLA 판정 구조 제안.md 기반). cases.jsonl에 이미 정답이 있어 필수는 아니지만, 왜 그 정답이 나왔는지 설명하는 용도로 둔다. |
| compute_results.py | 대조표를 받아 (1) 정답이 비어있으면 label-rules.csv로 자동 매칭하고 (2) Akto판정과 비교해 맞힘/오탐(FP)/놓침(FN)/해당없음을 집계하고 (3) 정밀도·재현율을 계산한다. 실행: python3 compute_results.py answer-key.csv → answer-key.filled.csv 생성. 합성 샘플로 매칭·집계 로직 검증 완료. |

## 정답 분포 (build_answer_key.py 실행 결과, cases.jsonl 기준)

| 앱 | 건수 | BOLA | 정상 |
|---|---:|---:|---:|
| wger | 60 | 14 | 46 |
| Memos | 36 | 8 | 28 |
| 합계 | 96 | 22 | 74 |

docs/dataset/validation-2026-10-06/README.ko.md의 표와 정확히 일치한다(교차 검증 완료).

## 10/13까지 양유상·곽민경에게 요청할 것 (이슈 코멘트 초안)

아래를 이슈 #15에 코멘트로 올려 조율한다. (현재 세션에 gh CLI 인증이 없어 직접 올리지 못했다 — 사용자가 복사해서 올려야 한다.)

> @yangyu0330 @kkaturi14 #15 대조표 작업 중 중요한 변경이 있어요. 심재훈이 10/11에 올린 docs/dataset/validation-2026-10-06/cases.jsonl에 wger 60건·Memos 36건의 정답(gold_label)과 실제 요청 조건(계정, 엔드포인트, 응답)이 이미 다 들어있습니다. 그래서 10/13에 Akto를 실행할 때 새 트래픽을 임의로 만들 필요 없이, 이 파일에 적힌 고정 이미지·계정·엔드포인트와 최대한 똑같은 조건으로 Akto를 돌려주시면 됩니다.
> - wger: 이미지 digest 2종(2.4/2.5), 계정 alice/bob/charlie(+anonymous/invalid 토큰), 엔드포인트는 nutritionplan/meal의 nutritional_values, repetitions-config, max-repetitions-config (docs/dataset/validation-2026-10-06/README.ko.md 참고)
> - Memos: 0.9.0 고정, 계정 alice/bob(+anonymous), /api/memo/{id} 상세와 /api/memo?creatorId=...&visibility=... 목록
> - 실행 후 각 case_id(예: wger-001, Memos-011)별로 Akto가 내린 판정(정상/BOLA/보류 등)만 알려주시면 제가 docs/akto/baseline/answer-key.csv의 Akto판정 칸에 매핑해서 집계·정밀도·재현율을 내겠습니다. 형식은 case_id → 판정 매핑 표(엑셀/시트/CSV 아무거나)면 충분합니다.
>
> @심재훈 cases.jsonl 덕분에 원시 기록 문제가 해결됐습니다. 감사합니다. 혹시 Akto 쪽에 바로 먹일 수 있는 요청 재현 스크립트(validation/scripts/*)가 있다면 양유상·곽민경이 그대로 재사용해도 될까요?

## 10/13 이후 진행 순서

1. 양유상·곽민경에게서 case_id별 Akto판정을 받는다.
2. answer-key.csv의 Akto판정 칸에 채운다(case_id로 매칭).
3. python3 compute_results.py answer-key.csv 실행 → answer-key.filled.csv + 집계·정밀도·재현율 콘솔 출력.
4. 집계 결과로 결과 요약 1쪽(docs/akto/baseline/summary.md, 추가 예정)을 쓴다. 이슈 #16 중간발표 자료로 연결한다.

## 상태 (2026-10-12)

- [x] 레포 내 96개 원시 기록 존재 여부 재확인 → cases.jsonl에 이미 있음(최초 판단 정정)
- [x] build_answer_key.py로 answer-key.csv 96행 생성, 분포 교차 검증
- [x] label-rules.csv 작성(배경 규칙표)
- [x] compute_results.py 작성·샘플 데이터로 검증
- [ ] 이슈 #15에 코멘트 게시 (사용자 작업 필요 — gh 인증 없음)
- [ ] 10/13 양유상·곽민경의 case_id별 Akto판정 반영
- [ ] 정밀도·재현율 집계, 결과 요약 1쪽
