# 로컬 모델 Worker와 GET 어댑터 통합 (#106)

관련: [#94](https://github.com/AP-EYE/workspace/issues/94) →
[#103](https://github.com/AP-EYE/workspace/issues/103) →
[#104](https://github.com/AP-EYE/workspace/issues/104) →
[#105](https://github.com/AP-EYE/workspace/issues/105) →
[#106](https://github.com/AP-EYE/workspace/issues/106).

`worker_lab`은 #105의 `Lab`을 확장한다. 모델 probe만 실제 추론 서버로 바꾸고,
기존 ScopeWeaver 바이너리·GET 어댑터·ScanBoundary·근거 5필드를 그대로 사용한다.
운영 승인 화면이나 공통 모델 라우터를 별도로 만들지 않는다. #95의 의심 구간 설명 모델과
독립적인, 로컬 Worker 연결 실험이다. 판정은 별도 AP-EYE 계층의 책임이다.

```mermaid
sequenceDiagram
    participant H as 승인한 로컬 실행기
    participant W as ScopeWeaver Worker (network none)
    participant L as 고정 로컬 모델 (별도 network none)
    participant A as #104 어댑터 + ScanBoundary
    participant M as Memos 대상
    H->>A: 격리 확인 후 범위·계정·요청/시간 한도 승인
    H->>W: GET 도구 1개 등록 (고정 어댑터 URL)
    W->>L: 기존 모델 채널로 추론
    L-->>W: ap_eye_get_read 선택 (bob, 객체 6)
    W->>A: 3개 선택값 + 실행별 호출 토큰
    A->>M: 승인 범위의 GET (대상 쿠키는 여기서 부착)
    M-->>A: 200 또는 대상 403
    A-->>W: 공통 근거 + 실행/요청 ID
    Note over W,M: alice도 같은 경로로 1회 호출
    H->>H: tool-call/result ID ↔ 어댑터 기록 ↔ 대상 수신 대조
```

## 모델과 실행 설정

원본은 [`worker.lock.json`](worker.lock.json)과 [`versions.lock.json`](versions.lock.json)이다.

| 항목 | 값 |
|---|---|
| ScopeWeaver | v0.9.0, `a89795a98f9817d9ee50fdb152230ecac397a523`; #105의 ZIP/바이너리 해시 그대로 |
| 모델 | Qwen3-4B-Instruct-2507, Q4_K_M, 2,497,280,480 bytes |
| 가중치 SHA-256 | `85e4a5b7b8ef0e48af0e8658f5aaab9c2324c76c1641493f4d1e25fce54b18b9` |
| 추론 서버 | 공식 llama.cpp CPU `b12030`, commit `a91eab67d8389d979d29fdf6633b2edd0718eb4b` |
| 서버 이미지 | `ghcr.io/ggml-org/llama.cpp@sha256:3944f77ce0553ebd2d5466871fa73d1de998b981be5442424e18157013fe62fd` |
| 모델 연결 | `provider=openai`, `base_url=http://127.0.0.1:11434/v1`, alias `ap-eye-qwen3-4b-instruct-2507`; 로컬 OpenAI 호환 프로토콜 |
| 추론 설정 | CPU threads 6, parallel 1, context 16384, max output 512, 서버 기본 temperature 0/seed 106, non-streaming |
| 자원 한도 | 모델 8 GiB RAM/6 CPU, Worker #105 기본 1 GiB/2 CPU; 호스트 CPU 성능에 따라 소요 시간 달라짐 |
| 작업 설정 | Worker 1개, LLM 동시 요청 1개, provider pool/fallback 비활성, worker 5 turns/720초, goals·planner 1 turn/720초 |
| 승인 | Worker GET 최대 2회/900초, 대상 요청 timeout 3초; 목표 객체 6, bob/alice. fixture 생성은 검사 전 준비 |

추론과 대상은 서로 다른 `network=none` 공간이다. 11434 모델 채널의 목적지를 추가하거나
Memos를 Worker에 직접 연결하지 않는다. 느린 CPU 추론을 위해 **모델 채널에만** 600초 idle timeout을
주며, 대상 요청 3초와 어댑터 호출 5초는 그대로다. 모델/DB도 대상 네임스페이스에 들어가지 않는다.
ScopeWeaver SDK의 키 필수 형식을 맞추는 `local-inference-only`는 로컬 더미 문자열이다.
외부 API 계정·키·유료 호출은 필요 없다.

실험 시간 한도는 [`worker_limits.py`](worker_limits.py) 한 곳에서 제어한다. 느린 CPU에서
두 도구 결과를 받은 뒤 최종 모델 종료가 기존 600초 관찰창을 넘은 실패를 확인해 900초로 조정했다.
Worker 자체 한도는 720초다. 모델·가중치·대상 GET 2회와 요청 timeout 3초, 어댑터 timeout 5초,
일반 어댑터 CLI의 200회/60초 제한은 바꾸지 않았다. 더 느린 환경은 여전히 명시적으로 실패한다.

## 준비와 실행

Python 3.12 이상, Linux amd64 Docker와 충분한 RAM/디스크가 필요하다. 모델 다운로드와 별도
Docker 볼륨 복사 때 가중치 공간 약 5 GB가 일시적으로 필요하고 이미지 공간은 별도다.
검증 실행 중에는 추론 서버나 Worker에 인터넷을 제공하지 않는다. 준비 단계의 호스트만
공식 릴리스/registry에서 고정 이미지를 받는다. 모든 명령은 `src/` 기준이다.

```powershell
# 일반 Docker 엔진: Docker() 사용. Windows Docker Desktop WSL 엔진: Docker(True).
python -c "from scopeweaver_lab.lab import Docker; from scopeweaver_lab.policy import load_lock; from scopeweaver_lab.model import model_lock; d=Docker(True); [d.run('pull',i) for i in [*load_lock()['images'].values(),model_lock()['server']['image']]]"
python -B -m scopeweaver_lab.model --docker-wsl
python -B -m scopeweaver_lab.worker_lab check --docker-wsl --output .runtime/issue106-run1 --approve-local
```

일반 Docker에서는 `--docker-wsl`을 빼고 첫 명령의 `Docker(True)`를 `Docker()`로 바꾼다.
모델 준비는 SHA-256을 확인한 `ape106-model-85e4a5b7b8ef0e48` named volume을 만든다.
같은 label과 해시가 있으면 다시 다운로드하지 않는다. 다른 파일로 조용히 덮어쓰지 않는다.
모델 서버는 이 볼륨을 read-only로 마운트하며 시작 때 가중치 해시를 재확인한다.

`check`는 시작부터 종료까지 수행하며 실패해도 자기 실행의 자원을 정리한다.
`--approve-local` 없이 대상 GET 검증은 실행할 수 없다. 출력 디렉터리는 매번 새것을 사용한다.
단계별로는 `up` → `verify --approve-local`이며 `verify`가 종료 정리까지 한다.
강제 종료한 경우 아래 명령으로 해당 실행만 정리한다.

```powershell
python -B -m scopeweaver_lab.worker_lab down --docker-wsl --output .runtime/issue106-run1
```

모델 캐시는 실행별 컨테이너와 달리 다음 실행을 위해 유지한다. 호스트 `.runtime/models/`의
다운로드 사본은 볼륨의 해시 확인 후 지워도 재사용에 지장이 없다. 전역 Docker prune이나
다른 프로젝트의 컨테이너/볼륨 변경은 하지 않는다. #104의 exclusive listener를 보존하므로
시나리오 전환 때 TCP TIME_WAIT 해제를 최대 90초 기다릴 수 있다. 새 실행의 시간 예산은
이 대기가 끝난 후 시작된다.

## 등록과 근거 검증

[`get_tool_spec`](../ap_eye/scanner/scopeweaver.py)은 `POST /api/tools/custom`로 등록할 HTTP
도구 하나를 생성한다. `agents=["worker"], enabled=true, deferred=false`를 등록 뒤 읽어 확인한다.
URL은 `http://127.0.0.1:52175/v1/read`, method는 POST, recording proxy는 사용하지 않는다.
이 POST는 선택값 전달이며 실제 대상에는 #104가 GET만 보낸다.

모델 schema는 승인 설정의 `api_key, object_id, account` 세 필드와 enum만 제공한다.
URL/인증/헤더/승인/한도를 모델이 지정하지 못한다. 실제 최종 통제는 schema나 프롬프트가 아닌
#104와 OS 격리다. 도구의 실행별 Bearer 헤더는 대상 쿠키가 아니며 공개 기록에 내보내지 않는다.
ScopeWeaver와 컨테이너 안의 제어기는 같은 실행 권한을 쓰므로 Worker의 임의 프로세스가
호출 토큰·ScopeWeaver JWT·자기 DB 접속 정보를 읽을 수 있다. 이 토큰을 Worker로부터 숨기는
격리라고 주장하지 않는다. 보장하는 경계는 별도 컨테이너의 대상 쿠키·승인 설정·공유 한도이며,
토큰을 읽어 직접 호출하더라도 같은 #104 검사를 통과해야 한다.
`worker_service.TracedReadRun`은 기존 `ApprovedReadRun.execute`를 호출하고 실행 메타데이터의
`run_id/request_id`와 대상 수신 인덱스를 관찰·추가한다. 승인이나 한도를 바꾸지 않는다.
`evidence={account,status,record_id,owner,error}`는 그대로다.

| 단계 | 확인 사항 | 허용되는 대상 GET |
|---|---|---:|
| 격리/미승인 | 실제 HTTP·Bash·Python·기록 프록시의 직접 대상/별도 canary 접근 차단. 잘못된 bridge 기동 거부 | 0 |
| 장애 | 승인된 어댑터 listener를 실제 종료하고 호출; `adapter_transport_error` | 0 |
| 시간 한도 | 1초 실행 만료 뒤 호출; 근거 status=null, `guard_time_budget_exceeded` | 0 |
| 통제된 HTTP 시험 | 범위 밖/미등록 계정 거부 → bob/alice 각 1회 → 요청 한도 초과 거부 | 2 |
| 실제 모델 Worker | 동일 객체를 bob/alice로 선택. 두 tool-call/result·어댑터 기록·대상 수신을 연결 | 2 |
| 기존 경로 | Worker/모델 컨테이너를 멈추고 `scan_target` 실행. #103의 10개 근거와 완전 일치 | 10 |

대상의 alice HTTP 403은 **어댑터 HTTP 200의 정상적인 근거 반환**이다. 경계 거부의 403/409나
어댑터 통신 실패는 대상 status=null이며, 이를 정상/BOLA로 바꾸지 않는다.
각 거부 이벤트의 대상 수신 인덱스는 빈 배열이어야 한다. 전체 수신 14회와 각 시나리오 인덱스를
함께 비교하여 다른 요청이 섞인 경우도 실패시킨다.

ScopeWeaver의 `/activity/history`는 session을 생략하면 Main만 조회한다. 검증은
`GET /api/exploration/activity?task=...&since=0&limit=500`와 개별 detail API를 이용하며,
500개 이상이면 누락 가능성을 숨기지 않고 실패한다. 실제 `work#1` intent의 두 도구 호출/결과,
모델 사용량이 있는 종료 이벤트를 요구한다. 모델 최종 문장과 Finding은 통과 근거로 쓰지 않는다.
검증 뒤 로컬 실행기가 작업을 pause하고 어댑터를 종료한다. 이것은 연결 검증 종료이며
ScopeWeaver가 전체 자율 탐지를 완료했다는 뜻이 아니다.

공개 산출물은 `validation.json`, `worker-activity.json`, `worker-observations.json`이다.
마지막 파일은 관찰 시간 초과나 감사 실패에도 독립된 어댑터·대상 기록을 자원 정리 전에 보존한다.
실패 실행에는 성공을 뜻하는 `validation.json`을 만들지 않는다. 모델 reasoning/임의 도구 본문은
제외하고 GET 도구의 입력/결과와 식별자만 남긴다. 대상 쿠키, JWT, DB 암호, 호출 Bearer는 제외한다.
출력 `.runtime/`는 Git 제외 대상이다. 실제 관찰과 한계는 [재현 기록](../../docs/research/2026-11-02-worker-get-issue106/README.md)에 별도로 보관한다.

## 범위와 출처

로컬 공통 Memos 사례의 한 연결 경로를 검증한다. Akto 연결, 판정 규칙, #59 성능 비교,
#95 의심 구간 설명, #99 운영 화면, #100 전체 시연, 실제 MCP 세션, 대규모 자율 탐지는 포함하지 않는다.
모델이 항상 같은 선택을 하거나 더 큰 업무를 성공한다는 보장으로 해석하지 않는다.

- [고정 ScopeWeaver의 HTTP 도구 등록/실행](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/customtool.go)
- [Worker 도구 바인딩](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/server/assembly.go)
- [실제 도구 이벤트 수집](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/agent/capture.go)
- [Ollama의 선택한 Qwen 배포](https://ollama.com/library/qwen3:4b-instruct-2507-q4_K_M) — 여기서는 데이터 blob만 사용하고 Ollama daemon은 실행하지 않는다.
- [llama.cpp 공식 Docker 안내](https://github.com/ggml-org/llama.cpp/blob/a91eab67d8389d979d29fdf6633b2edd0718eb4b/docs/docker.md)
