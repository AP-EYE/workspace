# 읽기 BOLA 평가 자료 선정 검증

2026-10-06. 사용자가 지정한 팀 문서 snapshot `4a1ec38e23759bc29a64a554367a4c6a3e407139`를 별도 로컬 checkout에서 읽고 검증했다. 기존 작업 폴더의 변경은 건드리지 않았다. 외부 서비스 스캔, GitHub 쓰기, commit, push, PR은 수행하지 않았다.

## 선정 결과

| 자료 | 이번 결정 | 직접 확인한 내용 |
|---|---|---|
| wger | 실제 앱 본평가 채택. 검증한 네 경로로 제한 | 공식 2.4/2.5 이미지에서 실제 HTTP·토큰 인증으로 GET 80요청. 영양 계획·식사 단건과 반복 설정 두 목록은 취약·수정 동작을 확인했다. 식사항목 경로는 원본 직렬화 오류로 전체 제외했다. 2.7 공개 template 원본 테스트 8/8도 별도 통과했다. |
| VAmPI | 기능 검증용 채택 | 원본 JWT 로그인·책 생성·상세/공개 목록을 실제 HTTP로 40요청 검사했다. 취약 모드 4요청에서 타인 비공개 내용 반환, 수정 모드에서 차단됐다. 비로그인·잘못된 토큰·존재하지 않는 책도 확인했다. 교육용 취약 앱이므로 실제 서비스 일반화 근거에서 분리한다. |
| BACScan 대상 Memos 0.9.0 | 실행한 사례만 실제 앱 본평가에 추가 | 실제 세션과 HTTP로 36요청. 공개·회원 공개·비공개 메모 상세의 권한 경계와 정상 목록을 확인했다. 목록의 `visibility`를 바꾸면 상세에서 차단된 동일 비공개 객체가 반환되는 8요청을 재현했다. 이는 하나의 관측 원인을 여러 조건으로 검사한 것이며 논문의 읽기 5건 전체 재현이 아니다. |
| BACScan 나머지 pool | 이번 확정 세트에서 제외 | 논문의 알려진 읽기 20건을 모두 독립 BOLA로 확인한 것이 아니다. 공개 crawler는 간소화돼 있고 수동 보완 절차가 있다. 앱 이름과 논문 수치를 그대로 평가 정답으로 가져오지 않는다. |
| BolaZ | 이번 확정 세트에서 제외. 상시 필수 후보로 남겨두지 않음 | 저자 artifact와 논문 SELECT 대상 5개 저장소를 확인했다. 논문 사례에 대응하는 정확한 버전·공격/정상 정답 묶음을 확정하지 못했다. 현재 MusicWebsite는 비소유자 collection 조회를 거부하는 코드가 있어 최신 checkout으로 논문 취약 사례를 대체할 수도 없다. BolaZ 전체 실행과 해당 8건의 HTTP 재현은 수행하지 않았다. |

**1차 구성은 실제 앱 wger + Memos, 기능 검증 VAmPI로 고정한다.** 후보를 더 찾는 작업은 이번 선정에 필요하지 않다. 광범위한 서비스 일반화나 논문 수준의 충분한 표본 크기를 입증했다는 뜻은 아니다.

## 실행 결과와 평가 단위

HTTP GET 관측은 총 156개다. wger 80개 중 식사항목 경로 20개를 통째로 제외해 사용 가능한 정답은 136개다. 그중 실제 앱 96개, 기능 검증용 40개다. wger 2.7의 원본 테스트 8개는 이 HTTP 요청 수에 더하지 않았다.

| 구분 | 사용 정답 | BOLA | 정상 허용·안전한 차단 |
|---|---:|---:|---:|
| wger 검증 경로 | 60 | 14 | 46 |
| Memos 검증 사례 | 36 | 8 | 28 |
| 실제 앱 합계 | 96 | 22 | 74 |
| VAmPI 기능 검증 | 40 | 4 | 36 |

이 수는 요청별 정답이다. 독립 원인은 wger CVE 2 family와 Memos 공개 범위 조건 대체 1개다. 여러 사용자·버전·query 변형을 독립 취약점으로 세지 않는다. 네 경로를 네 독립 취약점이라고 표현하지 않는다. 정상 접근과 안전한 거부는 결과 분석에서 별도로 집계한다.

`cases.jsonl`에 사례별 정책 정답, 실제 반환 내용, snapshot, 주체와 객체를 저장했다. `detector_verdict`는 모두 비워두었다. **이 결과는 평가 자료의 정답 재현이며 Akto/AP-EYE의 정확도·재현율 측정이 아니다.**

## 중요한 관측

### wger 식사항목의 500 오류

공식 공지는 `nutritionplan`, `meal`, `mealitem`의 세 읽기 경로를 열거한다. 그러나 이번 고정 2.4/2.5 이미지의 `mealitem`은 `NutritionalValues` 객체를 `Response`에 직접 넣어 JSON 직렬화 오류가 났다. 취약 버전에서 자기/타인/제3자 조회, 수정 버전에서 자기 조회까지 총 8개 500 응답을 확인했다. 고유 영양값을 성공적으로 반환한 공격 재현으로 세지 않는다.

나머지 12개 인증 실패·수정 차단 응답만 음성 사례로 골라 넣으면 편향되므로 **해당 경로의 20개 관측 전부를 점수용 세트에서 제외**했다. 앱 구현을 고쳐서 취약 원본 성공을 만들지 않았다. `excluded.jsonl`에서 제외 사유를 확인할 수 있다. 처음부터 실제 개인정보 없이 합성 계정·영양값만 사용했다.

### Memos의 정답 근거

원본 `server/memo.go`의 상세 조회는 PRIVATE 메모를 소유자에게만 반환하고, PROTECTED 메모는 로그인한 회원에게 허용하며, PUBLIC은 비로그인에게도 허용한다. 동일 객체 ID의 상세 차단과 목록 반환을 대조했다. 목록 handler는 초기 공개 범위 제한을 query `visibility`로 대체한다. 예를 들어 다른 사용자의 PRIVATE 상세는 403인데 `/api/memo?creatorId=...&visibility=PRIVATE` 목록에는 동일 ID와 내용이 나온다.

Memos가 발급한 Secure 세션 cookie를 loopback HTTP 검사에서 Cookie header로 재전송했다. 서버의 세션 검증 코드는 그대로 실행됐다. 브라우저 cookie 전송 정책·TLS를 검증한 실험은 아니다. 외부 공개 운영 서버에는 요청하지 않았다.

### BolaZ의 제외 근거

논문에 보고된 SELECT 8건은 유용한 검색 출발점이다. 그러나 현재 artifact는 CodeQL·front/back source·DB 관계와 경로 설정을 요구하는 분석 코드다. 공개 analyzer를 받았다는 사실은 그 8건의 정답 벤치마크를 확보했다는 뜻이 아니다.

저장소별 코드 확인 결과는 `evidence/candidate-audit.json`에 파일 경로·commit·hash와 함께 저장했다. MusicWebsite 현재 collection 상세는 session의 사용자와 대상 userId를 대조한다. Mall/BookStore/OnlineExam/IceCMS의 읽기 lookup도 확인했지만, HTTP 재현·독립 정책·수정 짝을 확보하지 않은 상태에서 양성 라벨을 부여하지 않았다. 전체 실행 NOT_RUN을 통과로 표현하지 않는다. 이 제외는 자료가 영구적으로 쓸모없다는 판단이 아니라 이번 고정 평가 세트의 준비 기준을 통과하지 못했다는 뜻이다.

## 고정 버전과 독립 정답 근거

- 팀 문서: `https://github.com/AP-EYE/workspace/tree/4a1ec38e23759bc29a64a554367a4c6a3e407139`
- VAmPI: `f16052dce83f05847133ec98f01c5193a41de7d8`. [원본 책 handler](https://github.com/erev0s/VAmPI/blob/f16052dce83f05847133ec98f01c5193a41de7d8/api_views/books.py). 원본 `vulnerable` 환경 변수만 바꾸며 원본 인증·인가 코드는 수정하지 않는다.
- wger 2.4: `sha256:fd2302524d6fd7c2ddd647d1aa90d6848b98fe1e712906d49feab5ec88f3aaa9`.
- wger 2.5: `sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df`.
- wger 2.7 공개 정상 테스트: `sha256:1c5789b93bfe5eed0b7287255782d9177027b255de2b22b59f511a693a48db04`. 2.4/2.5와 별도 snapshot으로 기록한다.
- wger 정책: [영양 GHSA](https://github.com/wger-project/wger/security/advisories/GHSA-g8gc-6c4h-jg86), [반복 목록 GHSA](https://github.com/wger-project/wger/security/advisories/GHSA-xf68-8hjw-7mpm), [공개 template maintainer 테스트](https://github.com/wger-project/wger/commit/3515e61d8a246c7dccaf5453da3efd1d0d4937f9). image snapshot을 advisory의 정확한 parent/fix commit과 동일하다고 주장하지 않는다.
- Memos 0.9.0: image ID `sha256:e603733905dc4d8bf625ac143b8da87f0d5a8c11c8d9d5bc9cebc41b127400f7`. tag source `c0cb01b5279fcdca7810ba932aa57d9f55a9e946`. [상세·목록 원본 정책](https://github.com/usememos/memos/blob/c0cb01b5279fcdca7810ba932aa57d9f55a9e946/server/memo.go). 실행한 목록 결함이 논문 Table 1의 특정 한 행과 동일하다고 단정하지 않는다.
- BACScan: [CCS 2025 원문](https://doi.org/10.1145/3719027.3744825), [저자 artifact](https://github.com/LFYSec/BACScan). 원문 Table 1의 Memos 버전에서 일부 읽기 동작을 확인했으며 전체 도구나 pool을 재현하지 않았다. 논문의 RBAC는 Read-based Broken Access Control이다.
- BolaZ: [arXiv v2](https://arxiv.org/html/2507.02309v2), [저자 artifact](https://github.com/wuanbin/bolaz/tree/f89fe0d86f10b3d353efad26822bd3a04bebe8c7).

## 재실행

레포의 이 폴더는 원래 검증 checkout의 `validation/` 폴더를 그대로 옮긴 것이다. 스크립트는 상위 폴더에 `validation/`과 `upstream/`이 나란히 있는 구조를 가정하므로, 재실행할 때는 이 폴더를 `validation/`으로 복사하고 옆에 `upstream/`을 둔다. 이 checkout 루트에서 Windows PowerShell로 실행한다. `upstream/`에 manifest의 고정 버전 source가 있고 Docker와 uv가 필요하다. 검사 서버는 loopback에만 노출하며 각 runner가 종료 시 자신이 만든 컨테이너·프로세스만 정리한다. wger token은 컨테이너·runner 메모리에만 존재한다. 실제 데이터·기존 DB·기존 컨테이너에는 접근하지 않는다.

```powershell
uv venv --python 3.11 validation/.venv
uv pip install --python validation/.venv/Scripts/python.exe -r upstream/VAmPI/requirements.txt 'Werkzeug==2.2.3' requests
validation/.venv/Scripts/python.exe validation/scripts/validate_vampi_http.py
validation/.venv/Scripts/python.exe validation/scripts/validate_wger_http.py
validation/.venv/Scripts/python.exe validation/scripts/validate_memos_http.py
validation/.venv/Scripts/python.exe validation/scripts/run_wger_public_tests.py
validation/.venv/Scripts/python.exe validation/scripts/audit_candidate_readiness.py
validation/.venv/Scripts/python.exe validation/scripts/finalize.py
```

wger 2.7의 공개 정상은 `evidence/wger-public-tests.log`의 원본 `wger.manager.tests.test_templates` 8개 테스트 로그로 별도 확인한다. 2.7 이미지를 `--network none`, 빈 SQLite 환경으로 실행했다. 위 finalize는 저장된 로그와 HTTP 결과를 오프라인으로 대조한다. `evidence/manifest.json`에는 코드·결과 파일 hash가 있다.

## 선정 이후 남는 일

이번 후보 선정은 종료한다. 다음 단계는 고정한 사례를 실제 scanner 입력으로 연결하고, Akto/AP-EYE를 같은 조건에서 비교하는 일이다. 인증 성공·수집/재생 성공·판정 가능 여부도 함께 기록해야 한다. 이번 136개 관측을 모델 학습과 최종 시험에 동시에 쓰지 않는다. 요청을 무작위로 나눠 동일 원인이 양쪽에 들어가면 독립 시험이 되지 않는다.

특정 사용자에게만 명시적으로 공유한 객체, 관리자 예외, 여러 실제 앱으로의 일반화는 아직 검증하지 않았다. PROTECTED와 공개 template을 특정 수신자 공유 사례로 바꾸어 부르지 않는다. 그 범위까지 연구 주장에 포함하려면 별도의 외부 정답이 필요하다. 현재 자료만으로 우리 방법이 Akto보다 정확하다고 말할 수 없다.
