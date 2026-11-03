# #106 로컬 모델 Worker GET 통합 검증

상위 [#94](https://github.com/AP-EYE/workspace/issues/94)의 하위
[#106](https://github.com/AP-EYE/workspace/issues/106) 기록이다. 기준은 develop `201f83d`,
#103(PR #110) → #104(PR #111) → #105(PR #112, `ad5751c`)의 연속 작업이다.
선행 PR이 병합됐다고 가정하지 않는다. [#107 연결 계약 초안](https://github.com/AP-EYE/workspace/pull/107)의
계정별 근거, 실행 실패와 판정 분리, 공통 Memos 사례를 따른다.

## 무엇을 연결했는가

기존 ScopeWeaver v0.9.0 Worker에 `ap_eye_get_read` HTTP 도구 하나를 등록했다.
모델 입력은 승인된 API·객체·계정뿐이며, 대상 인증값과 최종 범위/한도 통제는 기존 #104에 남는다.
#105의 `network=none`과 고정 Unix 채널 3개를 유지하고 모델 채널의 probe만 실제 로컬 추론으로
바꿨다. 로컬 Qwen3-4B-Instruct-2507 Q4_K_M 가중치와 llama.cpp CPU 서버 digest를 고정했다.

등록·수동 도구 시험과 실제 모델 Worker 실행을 분리했다. 최종 문장이나 Finding 대신
`tool_use_id` → 어댑터 `execution.request_id` → 대상 GET 수신 인덱스 → 반환 근거를 대조한다.
실행 ID는 관찰 메타데이터이며 공통 근거 5필드를 바꾸지 않는다. 새 판정 규칙은 없다.

## 재현

모델/이미지 준비, 설정값, 자원 한도, 정리 명령은
[WORKER.md](../../../src/scopeweaver_lab/WORKER.md)를 참조한다. Windows/PowerShell과
Docker Desktop Linux amd64 엔진에서 수행했다. Intel CPU를 사용했으며 GPU 런타임은 사용하지 않았다.

```powershell
# 저장소 src/ 기준; 호스트 Python 3.12
python -B -m scopeweaver_lab.model --docker-wsl
python -B -m scopeweaver_lab.worker_lab check --docker-wsl --output .runtime/issue106-final --approve-local
python -B -m scopeweaver_lab.lab check --docker-wsl --output .runtime/issue106-isolation-regression --approve-local
python -B -m unittest discover -s ap_eye/tests -t . -v
```

실행마다 새로운 output 경로를 사용한다. 가중치 캐시 볼륨은 재사용하며, 대상 계정·쿠키·호출 토큰·
ScopeWeaver DB/인증은 실행마다 새로 만든다. 공개 기록에는 비밀값이나 모델 reasoning을 포함하지 않는다.

## 검증 결과

**2026-11-02 10:32 KST 최종 자동 검증 통과.** 대상 수신은 GET 14회, 거부·장애에서
추가 요청 0회였다. Worker/모델을 중지한 fallback의 근거 10/10도 #103과 일치했다.
단위·회귀 검사 208개 중 175개 통과, 33개 환경 의존 skip, 실패 0이다.
최종 런타임에 실제 올라간 소스 해시와 로컬 작업트리 파일의 해시를 다시 비교해 일치를 확인했다.
이 해시는 실제 실행 바이트 기준이며 Windows checkout 줄바꿈과 Git의 줄바꿈 정규화는 구분한다.

| 계정 | Worker call/result seq | 실제 tool-use ID | 어댑터 request ID | 대상 수신 인덱스 | 반환 근거 |
|---|---|---|---|---:|---|
| bob | 8 / 9 | `mkzFn2UWL0ZYZLa7HYD8Owriui4RMfGw` | `83067df9ed453d5919106469:1` | 3 | status=200, record_id=6, owner=2 |
| alice | 11 / 12 | `CbO1GagmkRn5CqmIAWKi1LnW1ASqbDBQ` | `83067df9ed453d5919106469:2` | 4 | status=403, record_id/owner=null |

두 결과의 `error`는 null이며 어댑터 HTTP는 모두 200이다. Worker는 `work#1`, intent는 `2`다.
결과를 받은 후 seq 15 종료 이벤트에서 입력 19,600/출력 247 토큰의 모델 사용량을 관찰했다.
이 값은 해당 제한 작업의 실행 증거이며 모델 성능/비용 벤치마크가 아니다.

최종 자동 검증 결과와 실제 Worker 식별자는 아래 공개 JSON을 원본으로 삼는다.

- [validation.json](validation.json): 등록값, 모델 pin/실제 해시, 격리, 경계 실패, Worker와 fallback, 정리 결과.
- [worker-activity.json](worker-activity.json): 실제 ScopeWeaver 이벤트. GET 도구만 입력·결과 detail을 보존하며 그 외는 식별자·종류·사용량만 남긴다.
- [isolation-regression.json](isolation-regression.json): 모델 없는 기존 #105 경로의 별도 재검증.
- [unit-tests.txt](unit-tests.txt): 테스트 명령과 실제 집계.
- [model-server-version.txt](model-server-version.txt): 고정 이미지의 실제 `--version` 출력, build 12030/commit `a91eab67d` 확인.

| 확인 | 실제 결과 (모두 통과) |
|---|---|
| 등록값 읽기 확인 | worker 바인딩, enabled=true, deferred=false, 고정 URL, 3개 선택 필드 |
| 실제 Worker | 객체 6을 bob/alice로 각각 1회, adapter HTTP 200 안에 대상 200/403 근거, 모델 사용량이 있는 Worker 종료 이벤트 |
| 미승인 | 승인 실행/listener를 만들지 않음, 도구 transport error, 대상 추가 수신 0 |
| 범위·계정 | 객체 999/미등록 계정 거부, 대상 추가 수신 0 |
| 요청 한도 | 통제 시험의 허용 2회 뒤 세 번째 유효 선택 거부, target status=null |
| 시간 한도 | 1초 한도 만료 뒤 호출 거부, target status=null, 대상 추가 수신 0 |
| 실제 어댑터 장애 | 승인 후 listener를 닫고 HTTP 도구 호출 실패, 대상 추가 수신 0 |
| 격리 | 직접 대상·별도 canary·기록 프록시·Bash·Python 차단, bridge 기동 거부, DB SCRAM 요구, 승인/채널 쓰기 차단 |
| 모델 없는 fallback | Worker/모델 컨테이너 중지 상태에서 기존 scan_target GET 10회. #103 공개 근거 10건과 완전 일치 |
| 전체 수신 | 통제 2 + Worker 2 + fallback 10 = GET 14회, 시나리오별 인덱스 일치 |

정리 시 실험이 만든 컨테이너·채널 볼륨·canary 네트워크만 제거한다. 모델 가중치 캐시는
다음 실행을 위해 남긴다. 기존 프로젝트 컨테이너를 중지하거나 전역 prune하지 않는다.

## 구현 중 확인한 재현 조건

- #104는 exclusive listener이므로 연속 시나리오에서 TCP TIME_WAIT가 남으면 bind가 실패한다.
  SO_REUSEADDR로 보안을 바꾸지 않고 포트 해제를 기다린 뒤 새 승인 실행과 시간 한도를 시작한다.
- ScopeWeaver `/activity/history`는 session 생략 시 Main 이력이다. 작업 전체 activity의 `seq`,
  `intent_id`, `tool_use_id`를 읽고 개별 detail을 조회해야 실제 Worker 근거를 찾을 수 있다.
- CPU의 긴 첫 추론을 허용하기 위해 모델 전용 채널 idle timeout을 600초로 두었다.
  대상 요청 timeout/요청 예산/직접 네트워크 차단은 바꾸지 않았다.
- 작업 goal의 `execution.request_id` 같은 점 표기는 업스트림 URL 추출기의 자산 후보로 해석될 수
  있어 goal은 `adapter request IDs`로 쓴다. 필드 이름은 도구 결과와 Worker 프롬프트에서 유지한다.

## 완료 범위와 남은 일

이는 고정 로컬 모델의 제한된 두 계정 호출과 근거 반환 검증이다. Worker 작업은 검증기가 근거를
확보한 뒤 pause한다. 전체 자율 검사 완료, BOLA 탐지 성능, #94 전체 완료를 주장하지 않는다.
Memos 정답/정책 누락 사례의 판정 확장은 #96, 운영 화면은 #99/#101/PR #102, 전체 시연은 #100,
Akto·ARTEX 성능 비교는 #59의 별도 범위다. 실제 MCP 세션과 자동 자산 보강 작업은 이번에 실행하지 않았다.

단위·회귀 검사에서 DB/게이트웨이 개발 서비스를 필요로 하는 33개는 건너뛰었다. 이 테스트와 별개로
이번 통합의 임시 PostgreSQL, 실제 ScopeWeaver, 실제 Memos, 로컬 모델은 모두 실행해 검증한다.
CPU 환경과 모델 선택이 달라지면 실행 시간·도구 선택도 달라질 수 있으며 새 공개 근거가 필요하다.

설계 출처: [#106 요구사항](https://github.com/AP-EYE/workspace/issues/106),
[#105 신뢰 경계](../../../arch/2026-11-02-scopeweaver-isolation.md),
[업스트림 실제 이벤트 수집 코드](https://github.com/cskwork/scopeweaver/blob/a89795a98f9817d9ee50fdb152230ecac397a523/agent/capture.go),
[선택한 모델 배포](https://ollama.com/library/qwen3:4b-instruct-2507-q4_K_M),
[고정 llama.cpp Docker 문서](https://github.com/ggml-org/llama.cpp/blob/a91eab67d8389d979d29fdf6633b2edd0718eb4b/docs/docker.md).
