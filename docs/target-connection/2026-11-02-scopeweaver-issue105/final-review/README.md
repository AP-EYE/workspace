# #105 / PR #112 최종 리뷰 재검증

2026-11-02, 실행 코드 `d0acf46`에서 실제 Docker 격리 검증을 다시 수행했다.
#111의 종료·JSON 전송 수정 `e87ec46`을 포함하며, ScopeWeaver 핀과 격리 토폴로지는 바꾸지 않았다.

```powershell
# src/ 기준, 기존 테스트용 Python 환경 사용
python -B -m scopeweaver_lab.lab check --docker-wsl --output .runtime/pr112-final-review --approve-local
```

- 실제 ScopeWeaver HTTP 실행기 → #104 어댑터 → Memos GET **10회**.
- 직접 대상 접근·임의 외부 접근·쓰기 메서드·범위/계정/예산 우회는 거부했다.
- 독립 canary의 정상 수신은 긍정 대조군 1회뿐이며, 금지 경로의 추가 수신은 0회다.
  `forbidden_egress_receipts` 배열의 1개 행은 이 `/positive-control` 요청이다.
- 마지막 예산 초과 시험은 추가 요청을 보내지 않고 `failed/request_budget_exceeded`로 기록했다.
  이것은 예상한 부정 시험의 종료 상태이며, 정상 판정으로 바꾸지 않는다.
- 실행에 속한 컨테이너·채널 볼륨·canary 네트워크를 제거하고 기존 다른 프로젝트 컨테이너는 보존했다.

전체 수신 기록, 실행 이미지, 로드한 파일 해시와 정리는 [validation.json](validation.json)에 있다.
기존 기록은 그대로 보존했다. 이 실행은 모델 준비 전 probe를 쓰는 #105 격리 검증이며,
실제 모델 Worker의 두 계정 호출은 PR #113에서 별도로 재검증한다.

최종 코드 리뷰에서 #105 자체의 추가 결함은 찾지 못했다. Worker와 같은 컨테이너의 제어기·DB
애플리케이션 권한을 서로 독립된 보안 경계로 주장하지 않는다. 보장하는 경계는 전체 Worker
컨테이너와 별도 대상/승인/호스트 사이이며, 대상 요청은 고정 어댑터 채널을 통해서만 나간다.
