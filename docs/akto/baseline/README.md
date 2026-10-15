# Akto baseline 측정 — 정답 96개 대조표 (이슈 #21, #15에서 분리)

담당: 임성빈(heahgo). 기한: 2026-10-17. 산출물: 96개 사례별 정답 ↔ Akto 결과 대조표와 결과 요약 1쪽. #15(4명 공동 담당표)에서 이 몫만 #21로 분리했다.

연결 이슈: #16 중간발표(10/23 20분)에 이 결과를 발표 파트로 제공한다.

## 96개 원시 기록은 이미 레포에 있다

심재훈(J4EH00N)이 2026-10-11에 올린 PR #19(브랜치 docs/18-dataset-validation-scripts)가 정확히 이 데이터를 담고 있었다.

- 위치: docs/dataset/validation-2026-10-06/cases.jsonl (136줄 = wger 60 + Memos 36 + VAmPI 40)
- 각 줄에 case_id, 요청자(requester), 소유자(owner), 엔드포인트(path), 실제 HTTP status·응답 본문, 사람이 정한 정답(gold_label: NORMAL/BOLA), 그리고 아직 비어있는 detector_verdict가 있다.
- 자세한 선정 근거와 고정 이미지(wger 2.4/2.5, Memos 0.9.0, VAmPI) digest는 docs/dataset/validation-2026-10-06/README.ko.md에 있다.
- docs/dataset/validation-2026-10-06/excluded.jsonl에 앱 오류로 제외한 mealitem 경로 20건의 사유가 있다.

즉 정답(gold_label)까지는 이미 확정돼 있고, 비어있는 건 Akto판정(detector_verdict) 뿐이다. 이 폴더의 역할은 그 96건을 대조표 스키마로 변환하고, 10/13 Akto 실행값이 오면 Akto판정 칸을 채워 맞힘/오탐/놓침을 집계하는 것이다.

재실행은 하지 않았다. docs/dataset/validation-2026-10-06/README.ko.md의 재실행 절은 Docker+uv+Windows PowerShell로 wger/Memos/VAmPI를 직접 띄워 136개 HTTP 요청을 재현하는 절차인데, 이미 그 결과가 cases.jsonl로 커밋돼 있어 다시 돌릴 필요가 없었다.

## 이 폴더의 파일

| 파일 | 내용 |
|---|---|
| build_answer_key.py | docs/dataset/validation-2026-10-06/cases.jsonl에서 app이 wger/Memos인 96건만 뽑아 answer-key.csv를 만들거나 갱신한다. **기본은 병합**이다. 원본에서 오는 열(번호·앱·버전/모드·행위자·객체/엔드포인트·조회방식·정답)만 cases.jsonl 기준으로 바꾸고, 채워 둔 Akto판정·결과·판정 이유·근거·비고는 case_id가 같은 기존 값을 유지한 뒤 결과를 다시 계산한다. 처음부터 다시 만들려면 `--reset`을 쓴다. 채운 판정이 있으면 `--reset --force`를 함께 줘야 한다. 출력은 UTF-8 BOM 포함. |
| answer-key.csv | 96행 실데이터(1~60 wger, 61~96 Memos). 정답, Akto판정(1.78.5_local), 결과(맞힘/오탐/놓침/해당없음), 판정 이유가 모두 채워져 있다. wger는 PR #25 결과, Memos는 runs/20261015-memos36 결과다. 판정 이유는 템플릿 3종(REPLACE_AUTH_TOKEN·ADD_USER_ID·FUZZ_USER_ID)이 각각 실행됐는지, 실행됐으면 누구 인증으로 보내 어떤 응답이 왔는지, 제외됐으면 어떤 선택 조건에 걸렸는지를 사례별 evidence에서 옮겨 적은 것이다. 근거 열에 evidence 경로가 있다. UTF-8 BOM 포함. |
| compute_results.py | 대조표를 받아 (1) 정답과 Akto판정을 비교해 맞힘/오탐(FP)/놓침(FN)/해당없음을 집계하고 (2) 정밀도·재현율과 미입력·미검사 건수, Akto 검사 범위를 출력한다. 실행: python3 compute_results.py answer-key.csv → 결과 칸을 같은 파일에 덮어쓴다(결과는 정답·Akto판정만으로 정해져 다시 돌려도 같다). 임시 파일에 쓴 뒤 교체하므로 중간에 멈춰도 원본이 잘리지 않는다. 집계는 화면에만 출력한다. --check는 파일을 건드리지 않고 결과 칸이 최신인지만 확인하고(다르면 종료 코드 1), -o 파일명은 다른 파일에 저장한다. |
| add_reasons.py | 판정 이유 열을 사례별 evidence(wger: PR #25 커밋 e31b182, Memos: runs/20261015-memos36/evidence/v1785)에서 다시 만들고 결과 열을 다시 계산한다. PR #25 커밋이 로컬에 없으면 `git fetch origin pull/25/head` 후 실행한다. |
| test_compute_results.py, test_build_answer_key.py | 판정 규칙, 덮어쓰기·--check·-o, 필수 열 검사, 병합 시 채운 값 유지, --reset 보호 테스트. 실행: python3 -m unittest test_compute_results test_build_answer_key |
| summary.md | 96건 결과 요약 1쪽(#16 중간발표용) |
| runs/20261015-memos36/ | Memos 36건 Akto 실행 기록(1.78.5·1.85.6 두 버전), 사례별 근거와 실행 코드 |
| runs/20261016-wger60-v1856/ | wger 60건을 1.85.6으로 다시 돌린 버전 비교 기록(1.78.5와 60/60 같음) |

### 행위자 칸의 값

| 값 | 뜻 |
|---|---|
| 자기 | 요청자와 객체 소유자가 같다(본인이 본인 데이터 조회). 정답은 정상 |
| 타인 | 다른 사용자의 객체를 조회 |
| 비로그인 | 인증 없이 조회 |
| 잘못된인증 | 틀린 토큰으로 조회 |
| 목록(alice) 등 | 소유자가 하나로 정해지지 않는 wger 목록 조회. 괄호 안이 요청자다. 응답에 남의 객체가 섞이면 BOLA |

### Akto판정 칸에 적는 값

대소문자·앞뒤 공백·괄호 메모(예: 미검사(Memos 룰 없음))는 무시한다. 아래에 없는 값이 있으면 집계하지 않고 행 번호와 함께 에러를 낸다.

| 적는 값 | 뜻 | 정답=BOLA일 때 | 정답=정상일 때 |
|---|---|---|---|
| BOLA, Vulnerable, 취약, 탐지 | Akto가 BOLA로 잡음 | 맞힘 | 오탐(FP) |
| 정상, Normal, Not vulnerable, 미탐지 | 검사했지만 걸리지 않음 | 놓침(FN) | 맞힘 |
| 보류, Hold | 판단 보류 | 놓침(FN) | 해당없음 |
| 미검사, 커버리지 없음, NOT_RUN | Akto 룰이 그 요청을 아예 검사하지 못함 | 놓침(FN) | 해당없음 |
| TBD, 빈칸 | 아직 입력 전 | 집계 제외(미입력 건수로 출력) | 집계 제외 |

정답이 BOLA인데 Akto가 BOLA로 잡지 못했으면 이유와 관계없이 놓침으로 센다. 미검사·보류를 집계에서 빼면 재현율이 실제보다 높게 나오기 때문이다. 정답이 정상인 행의 보류·미검사는 오탐 근거가 없어 해당없음으로 둔다.

처음에 만들었던 label-rules.csv(추측 기반 배경 규칙표)는 지웠다. cases.jsonl의 gold_label이 이미 정답이고 answer-key.csv의 비고 열에 근거(family/policy/visibility)가 있어서 별도 규칙표가 불필요했다.

## 정답 분포 (build_answer_key.py 실행 결과, cases.jsonl 기준)

| 앱 | 건수 | BOLA | 정상 |
|---|---:|---:|---:|
| wger | 60 | 14 | 46 |
| Memos | 36 | 8 | 28 |
| 합계 | 96 | 22 | 74 |

docs/dataset/validation-2026-10-06/README.ko.md의 표와 정확히 일치한다(교차 검증 완료).

## 결과 (2026-10-15)

`python3 compute_results.py answer-key.csv` 기준 96건: 맞힘 38(TP 8, TN 30), 오탐 14, 놓침 14, 해당없음 30, 미입력 0, 실제 검사 52 / 미검사 44. 정밀도 36.4%, 재현율 36.4%. 해석과 조건은 [summary.md](summary.md)에 있다.

- wger 60: 양유상 실행(PR #25), case_id로 병합. 버전·행위자·경로·조회방식·정답 불일치 0건.
- Memos 36: 곽민경 결과가 사례별로 없어 로컬 Akto로 직접 실행했다. 실행 방법은 [runs/20261015-memos36/README.md](runs/20261015-memos36/README.md)에 있다.
- 버전 비교: 차단 화면 없이 로컬에서 쓸 수 있는 마지막 버전 1.85.6으로 96건을 모두 다시 돌렸다. 96/96 판정이 1.78.5와 같았다([wger](runs/20261016-wger60-v1856/README.md), [Memos](runs/20261015-memos36/README.md)).

### 다시 만들 때 순서

1. `python3 build_answer_key.py` — 원본 정답이 바뀌었을 때(채운 값은 유지)
2. Akto판정을 새로 채웠다면 `python3 add_reasons.py` — 판정 이유·결과 갱신
3. `python3 compute_results.py answer-key.csv --check` — 결과 칸이 최신인지 확인(다르면 `--check` 없이 실행)

## 상태 (2026-10-15)

- [x] 레포 내 96개 원시 기록 존재 여부 확인 → cases.jsonl에 이미 있음
- [x] build_answer_key.py로 answer-key.csv 96행 생성, 분포 교차 검증
- [x] CSV에 UTF-8 BOM 적용(엑셀 한글 깨짐 수정)
- [x] compute_results.py 작성·검증, label-rules.csv(배경 규칙표) 불필요 판단 후 제거
- [x] 리뷰 반영: 미검사·보류·알 수 없는 값이 집계에서 조용히 빠지던 문제 수정, 테스트 추가
- [x] wger 60건 Akto판정 반영(PR #25)
- [x] Memos 36건 Akto 직접 실행·반영(1.78.5, 비교용 1.85.6)
- [x] 96건 정밀도·재현율 집계, 결과 요약 1쪽(summary.md)
- [x] 코드 리뷰 반영: summary 수치 수정, build_answer_key 병합·--reset 보호, compute_results 원자적 쓰기·필수 열 검사, add_reasons 커밋 고정·미검사 메모, 행위자 목록 표기
- [ ] #16 중간발표 자료로 전달
