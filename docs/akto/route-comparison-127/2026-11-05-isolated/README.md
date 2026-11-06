# v2 실행기 비교와 중단된 Worker 구간

이 원래 schedule은 132회다. 120회 실행기 비교는 모두 절전 전에 완료했으며 최종 비교에 사용한다.

Worker는 3회만 기록됐다. R2는 완료, R1은 Windows 절전 때문에 `TimeoutExpired`/48639.516초, 복귀 후 R2S는 완료했다. 중단된 Worker 블록 전체는 비용·순위 비교에서 제외하고 원본 기록으로 보존한다. 성공한 R2/R2S도 최종 Worker 표에 섞지 않는다. 미실행 Worker 9회는 완료로 세지 않는다.

[Windows 절전 근거](host-suspend.json), [중단 상태](interrupted.json), [부분 수집](partial-collection.json)을 함께 읽는다. `summary.json`의 전체 schedule은 incomplete이며 `strata_completion.executor.complete`만 true다.

같은 구현·가중치·템플릿·입력·원래 Worker 순서로 사전 고정한 [12회 Worker 재측정](../2026-11-06-worker/manifest.json)을 사용한다. 전체 설계 판단은 [결과 문서](../results.md)에 있다.
