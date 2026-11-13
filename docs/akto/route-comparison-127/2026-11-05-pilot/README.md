# 중단한 진단 실행 — 최종 성능 비교에 사용하지 않음

고정한 132회 중 실행기 120회와 Worker 첫 반복 4회의 종료 기록을 남긴 뒤 중단했다. 다음 Worker 실행은 진행 중 중단됐고 `aborted.json`에 별도로 남겼다. 미완료 8회에는 이 진행 중 중단 1회가 포함된다. 이를 성공이나 정상으로 채우지 않는다.

실행기 사례의 실제 대상 조회와 공통 판정은 보존한다. 그러나 **지연 수치로 경로를 선택하지 않는다.** 완료하고 pause한 ScopeWeaver task 1의 planner 호출(538,129 ms)이 task 4 도중 원장에 추가됐다. 첫 R0는 900초 한도를 넘겨 보류했다. 이전 작업의 추론이 다음 작업의 자원을 사용했으므로 같은 조건의 독립 반복이라는 가정이 깨졌다.

Akto도 첫 완료 summary 뒤 run이 계속 `RUNNING`이거나 summary가 추가되는 경우가 있었다. R0 실행기 4회의 차단 47건은 잔여 시도로 의심되지만 원래 job ID가 없어 확정 귀속할 수 없다. 그 R0 실행의 실제 GET은 모두 R0의 도구 호출에 연결됐다. 제한 경계를 우회한 대상 요청은 관측되지 않았다.

- `manifest.json`: 변경하지 않은 최초 실행 계획과 소스 해시.
- [diagnostic-runs.zip](diagnostic-runs.zip): 완료된 124개 관측의 원래 JSON 바이트. 첫 R0 시간 초과도 포함한다. [인덱스와 SHA-256](diagnostic-runs-index.json)으로 대조할 수 있다. 압축을 풀면 `runs/`가 복원된다. [최초 보존 커밋의 개별 JSON](https://github.com/AP-EYE/workspace/tree/5041f3d/docs/akto/route-comparison-127/2026-11-05-pilot/runs)도 볼 수 있다.
- `aborted.json`: 중단 이유, 진행 중 실행의 마지막 상태, 부분 원장 한계.
- `llm-usage.json`: 중단 시점까지 DB에 기록된 호출. 프로세스 종료 당시 진행 중인 호출의 완전한 토큰 원장이 아니다.
- `native-lifecycle.json`: 중단 시점 native run/summary 상태.
- `validation.json`: 독립 대상 경계 검증. native 엔진 즉시 중단과 구별한다.

후속 비교는 실행마다 Worker·모델 상태를 새로 만들고 Akto 실행 프로세스를 종료해 이전 작업이 다음 실행에 넘어오지 않도록 한다. 이 폴더는 실패를 숨기지 않기 위한 진단 기록이며 후속 비교와 합산하지 않는다.
