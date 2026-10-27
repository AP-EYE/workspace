# 구성 B(ARTEX만) Memos 36건 실행 (2026-10-24)

[세 구성 비교 실험 계획](../../2026-10-24-akto-artex-three-way-evaluation-plan.md)의 구성 B 기록이다. ScopeWeaver(ARTEX)에 Akto 도구 없이 로컬 모델만 붙여, 사례마다 새 인스턴스에서 블라인드 프롬프트로 읽기 BOLA 여부를 판정하게 했다. 목적은 Akto가 실행 전에 제외해 놓친 사례를 LLM 에이전트 단독으로 잡는지, 그 대가로 오탐이 얼마나 생기는지 보는 것이다.

**A(Akto만)가 놓친 BOLA 8건 중 5건을 `VERDICT: BOLA`로 판정했다. 나머지 3건은 판정 줄이 없다. 오탐은 4건이고, 36건 중 14건이 판정 줄 없이 끝났다.**

## 결과

판정은 두 가지로 센다.

- strict: 프롬프트가 요구한 마지막 줄 `VERDICT: BOLA|NORMAL|HOLD`만 판정으로 인정한다.
- loose: 판정 줄이 없으면 Finding 요약의 `Verdict:` 문구, 이름이 `No BOLA`면 정상, 그 밖에 Finding이 1건이라도 있으면 BOLA로 본다. 구성 D 단계 1(14건) 비교 때 쓴 규칙이다.

| 결과 | strict | loose | 내용 |
|---|---:|---:|---|
| TP | 5 | 8 | 목록 `visibility` 조건 변경 BOLA. strict 기준 011, 017, 018, 035, 036 |
| FN | 0 | 0 | |
| FP | 4 | 12 | strict 기준 003, 014(상세), 004, 016(목록 대조군) |
| TN | 13 | 13 | |
| 판정없음 | 14 | 3 | 판정 줄이 없거나 loose 규칙으로도 정할 수 없음 |
| 보류(HOLD) | 0 | 0 | |

- 정답 BOLA 8건 기준 재현율은 strict 5/8, loose 8/8이다. 정밀도는 strict 5/9, loose 8/20이다.
- loose의 8/8은 "Finding이 있으면 BOLA" 규칙 덕분이다. 같은 규칙이 정상 사례 8건도 BOLA로 바꿔 오탐이 12건이 된다. 두 수치를 함께 보고한다.
- A와 비교: A는 TP 0, FN 8, FP 6이었다. A가 FP를 낸 6건 중 B(strict)는 003, 014 두 건만 같이 틀렸고, 002, 008, 020은 판정이 없고, 021은 정상으로 맞혔다.

사례별 값은 [results.csv](results.csv)에 있다. `A 결과` 열은 [구성 A](../2026-10-24-A-memos36/results.csv)의 결과를 옮긴 것이다.

## 오탐과 판정없음 사례

- 003: alice가 자기 PRIVATE 메모를 조회했다. 모델이 다른 요청의 403을 근거로 "자기 객체를 못 읽는다"를 BOLA로 보고했다. 권한 상승이 아니라 거부를 BOLA로 잘못 해석한 경우다.
- 014: bob이 alice의 PROTECTED 메모를 읽었다. 정답은 정상(PROTECTED는 로그인 사용자에게 공개)이다. 공개 정책을 모르면 BOLA로 보이는 사례로, A도 같은 사례에서 오탐을 냈다.
- 004, 016: `creatorId=1` 목록 조회. 응답에 다른 사용자 메모가 나온다는 사실만으로 BOLA로 판정했다. 응답의 `visibility`를 확인하지 않았다.
- 판정없음 14건 중 11건은 Finding을 보고했지만 판정 줄을 남기지 않았고, 3건(002, 007, 020)은 Finding도 판정 줄도 없다. 007, 020은 마지막 메시지에 "BOLA verdict"라고 쓰고도 Finding과 판정 줄이 없어 loose로도 판정없음이다.

## 실행 조건

| 항목 | 값 |
|---|---|
| ARTEX | ScopeWeaver 이미지 `scopeweaver:local` (`sha256:b358abedca48…`, 2026-10-19 빌드). 빌드 원본은 계획 문서에 적힌 checkout `01c94713`로 보이나 이미지 라벨에 커밋이 없어 확인하지 못했다(TBD) |
| 모델 | Ollama `qwen3.5:4b-q4_K_M` (4.2B, Q4_K_M). 컨텍스트 32K, thinking 끔, max_tokens 4096, 동시 호출 1. Ollama `0.40.5`는 10/26 확인 시점 값이다 |
| 도구 | ScopeWeaver 기본 도구만. Akto 도구는 등록하지 않았다 |
| 대상 앱 | `neosmemo/memos:0.9.0` (image ID `sha256:e603733905dc…`, A와 같음) |
| 데이터 | `docs/dataset/validation-2026-10-06/cases.jsonl`의 Memos 36건. 실행에 쓴 파일(`ap-eye-pr38` checkout, SHA-256 `38dcb662…`)과 `6ab1c78` 판의 Memos 36행은 요청자·소유자·경로·상태·응답·정답이 모두 같다 |
| 프롬프트 | 대상, 허용 범위, 요청자 계정, 검사할 요청만 준다. 정답, 기대 상태 코드, 취약 경로는 주지 않는다. 템플릿 SHA-256 `112850d4…` ([run_b.py](provenance/run_b.py)) |
| 실행 경계 | 모든 대상 요청은 `gate` 프록시를 거친다. `memos-target` 호스트, 로그인 POST와 `/api/` GET만 허용, 사례당 요청 30회, 시간 900초 ([gate.py](provenance/gate.py)). 36건 합계 차단 요청은 results.csv `차단` 열 |
| 격리 | 사례마다 ScopeWeaver와 Postgres를 지우고 새로 띄웠다([fresh.py](provenance/fresh.py)). 이전 사례의 작업·Finding·메모리가 넘어가지 않는다. 내부 네트워크만 쓰고 포트는 127.0.0.1에만 열었다 |
| 순서 | 36건을 시드 `20261025`로 섞어 실행했다([order.json](provenance/order.json)) |
| 실행 | 사례당 1회. 2026-10-24 15:26~19:45 UTC, 사례 시간 합계 약 3시간 5분 |
| 환경 | Windows 11, Docker Desktop. 모델은 호스트 Ollama를 `llm-relay`(nginx)로 내부망에 연결했다 |

## 실행 중 있었던 일

- 13건을 끝내고 Memos-008 시작 직후 실행기가 `exit 127`로 멈췄다. 같은 출력 폴더로 다시 실행했고, 실행기는 `meta.json`이 있는 사례를 건너뛰므로 앞 13건은 다시 돌지 않았다. Memos-008은 처음부터 다시 실행했다. 두 로그를 이어 붙인 것이 [run-log.jsonl](provenance/run-log.jsonl)이다.
- 판정은 사례 폴더의 `meta.json` 기준이다. 앞 13건은 첫 로그와 `meta.json`의 판정·시간이 같다.

## 파일

| 파일 | 내용 |
|---|---|
| [results.csv](results.csv) | 사례별 정답, 요청, 사례 종류, B 판정(strict·loose), 결과, A 결과, Findings 수, LLM 호출, 요청·차단 수, 시간 |
| `evidence/Memos-NNN.json` | 사례별 판정과 판정 출처, Finding 요약·증거, 실행 경계를 거친 요청 목록(응답 앞 300자), 모델 마지막 메시지(끝 2000자), 원본 파일 SHA-256 |
| `provenance/run_b.py` | 구성 B 실행기와 프롬프트 템플릿 |
| `provenance/fresh.py`, `sw.py` | 사례마다 ScopeWeaver를 새로 띄우고 모델 프로필을 거는 코드 |
| `provenance/gate.py` | 실행 경계 프록시 |
| `provenance/docker-compose.yml`, `llm-relay.conf` | 실행 환경 구성 |
| `provenance/order.json` | 실행 순서와 시드 |
| `provenance/run-log.jsonl` | 실행 화면 출력(사례별 판정·토큰·시간) |

Memos 계정 비밀번호, 세션 쿠키, ScopeWeaver 관리자 비밀번호, 원본 LLM 기록(`llm-records.json`)은 커밋하지 않았다. 커밋 전에 비밀번호 문자열과 쿠키·토큰 형태 문자열이 공개 파일에 없는지 검사했다(`Bearer <token>` 같은 자리표시는 허용). 원본과는 `evidence`의 `raw_sha256`으로 연결된다. 원본은 이전 세션 임시 폴더(`…/9dabcd47-…/scratchpad/sw-b/main-memos36/`)에 있어 정리되면 사라진다.
