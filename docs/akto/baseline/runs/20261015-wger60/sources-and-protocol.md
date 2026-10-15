# 출처와 실험 조건

## 공식 사례와 독립 정답

- 팀 데이터 원본: [cases.jsonl](https://github.com/AP-EYE/workspace/blob/6909e77d8765c4dbcfdc979c549335b033a19daa/docs/dataset/validation-2026-10-06/cases.jsonl), [선정·정답 설명](https://github.com/AP-EYE/workspace/blob/6909e77d8765c4dbcfdc979c549335b033a19daa/docs/dataset/validation-2026-10-06/README.ko.md).
- 공식 60건은 wger 프로젝트가 배포한 독립 벤치마크라는 뜻이 아니라 **AP-EYE 이슈 #15에서 채택한 wger 60개 요청**이다. 알려진 두 결함 원인의 요청·사용자·버전 변형이며 독립 취약점 60개를 뜻하지 않는다. 제외된 mealitem 20건은 추가하지 않았다. ID가 1~80 사이에서 일부 빠지는 것은 원본 제외 규칙 때문이다.
- [영양값 공식 보안 공지](https://github.com/wger-project/wger/security/advisories/GHSA-g8gc-6c4h-jg86): 타인 영양값 읽기 결함의 외부 정책 근거.
- [반복 설정 공식 보안 공지](https://github.com/wger-project/wger/security/advisories/GHSA-xf68-8hjw-7mpm): 사용자별 반복 설정의 읽기 권한 근거.
- 원본 fixture 생성 코드 2개는 GitHub 정답 근거에 기록된 SHA-256과 정확히 일치하는 로컬 사본을 사용했다. [fixture 스크립트](provenance/fixture-scripts/)를 함께 제공한다. 앱 인증·인가 코드는 수정하지 않았다.
- 원본 manifest 일부 해시는 Windows CRLF 기준이다. Git의 LF bytes를 CRLF로 복원하면 사례·HTTP 결과·출처 파일의 hash가 일치한다. 게시 과정에서 수정된 README는 기존 manifest와 일치하지 않아 현재 고정 commit의 bytes hash를 별도로 기록했다. [파일별 비교](provenance/preflight.json).

## Akto 환경과 실제 실행

- 대시보드·테스트 엔진: `1.78.5_local`. [고정 이미지 digest](provenance/image-digests.json), [실행 전에 동결한 규칙 hash](provenance/run-manifest.json).
- 변경 없는 기본 규칙: `REPLACE_AUTH_TOKEN`, `FUZZ_USER_ID`, `ADD_USER_ID`. 사례당 한 번씩 3종을 함께 실행했다. 180개 결과는 180개 HTTP 변조 요청을 뜻하지 않는다.
- 새 합성 wger 2.4/2.5 컨테이너를 별도로 만들었다. 기존 확장 실험 DB·결과를 재사용해 공식 결과라고 부르지 않았다.
- 실제 검사가 수행된 결과의 GET 경로, 쿼리, 요청자 인증, 상태 코드, JSON 본문을 공식 정답 재현과 대조했다. 선택 실패는 오류 원문·결과 ID·실제 message 부재로 확인했다.
- raw 원본에는 토큰이 있어 비공개 로컬에 보존했다. 공개 근거는 허용한 필드만 발췌했다. SHA-256은 원본과 연결하는 무결성 단서이며 독립적인 제3자 증명 자체는 아니다.

## 60개 요청을 토큰 교체 스캐너에 연결한 방식

공식 정답은 요청자와 객체가 정해져 있지만 Akto 토큰 교체 규칙은 성공한 원본 요청과 교체할 인증 정보를 필요로 한다. 상세 조회는 객체 소유자의 성공 응답을 입력했고, 목록은 Alice의 성공 응답을 입력했다. 사례마다 공격자 역할에 공식 요청자의 인증값을 설정하고 이전 그룹이 끝난 뒤 다음 그룹으로 넘어갔다.

Akto의 [removeAuthIfNotChanged](https://github.com/akto-api-security/akto/blob/5fe41695d196528a2b75e981dd783c3c0d92ea30/apps/testing/src/main/java/com/akto/test_editor/execution/Executor.java#L559)는 원본과 동일한 인증 문자열이면 헤더를 제거한다. 자기 조회 대조군을 비로그인 요청으로 바꾸지 않기 위해 성공 seed에는 `token`, 실제 검사 역할에는 `Token` 표기를 썼다. 두 표기가 같은 소유자의 같은 응답을 반환함을 실제 HTTP로 확인했다. 비로그인 사례는 두 값을 동일하게 두어 Akto의 기존 동작으로 인증 헤더가 제거되도록 했다. 실제 emitted request에서 헤더 부재를 확인했다. 잘못된 인증은 원본과 같은 `Token invalid`를 사용했다.

이것은 **사례 대응용 어댑터 조건**이다. 템플릿과 앱 코드를 고친 시험은 아니지만, 자기 조회 8건은 서로 다른 사용자라는 공격자 역할 전제를 충족하는 공격 실험도 아니다. 따라서 해당 8건의 경고는 원본 요청별 정답표상 FP로 기록하되, 독립 제품 결함이나 일반적인 2사용자 BOLA 시험의 오탐률이라고 주장하지 않는다. 이 조건을 빼고 정밀도만 전달하지 않는다.

## 선택 조건의 코드 설명과 관측의 구분

실행 원본에서 `private_variable_context` 실패가 직접 확인됐다. 참고한 [v1.78.5 FilterAction](https://github.com/akto-api-security/akto/blob/5fe41695d196528a2b75e981dd783c3c0d92ea30/libs/utils/src/main/java/com/akto/test_editor/filter/FilterAction.java#L1326)은 요청의 private resource count로 이 조건을 판단한다. `param_context`는 같은 컬렉션의 후보 필드를 조회한다. 소스와 실행 이미지의 완전한 재빌드 동일성은 입증하지 않았으므로 직접 결론은 실제 오류·요청·응답·화면에 근거한다.

기존 확장 1,500건의 결과와 이번 60건은 분모·정답을 구분한다. Memos의 실제 상세 원본은 이번 wger 측정에 포함되지 않았으며, 민경님 공개 캡처로 확인되는 선택 실패 단계까지만 비교한다.

## 집계·재검증

- [PR #22](https://github.com/AP-EYE/workspace/pull/22)의 `16dbf33def95ea73bfa07d16fd98d1957e18f927` 집계 코드로 wger 60행만 처리해 자체 집계와 대조했다. 미입력 0. 정상 미검사는 NA이고 양성 미검사는 전체 과정의 FN이다.
- [quality-gate.json](quality-gate.json)에 60개 원본 연결과 전·후 재현 검증을 기록했다. 사람의 독립 리뷰·승인을 대신하는 파일은 아니다.
- [실행 및 검증 코드](provenance/audit-scripts/)는 실제 사용본이다. 실행 코드는 측정 전에, 검증 코드는 전달 묶음의 파일 해시로 고정했다. 당시 Windows 로컬 폴더 구조와 로컬 Akto 인증 클라이언트를 참조하므로 다른 환경에서 실행하려면 경로·인증 설정이 필요하다. 인증 자료는 배포하지 않았다.
- [파일 해시 목록](file-manifest.json), [캡처별 실행 ID](screenshot-manifest.json)로 자료를 대응할 수 있다. 이미지 UI의 날짜 표시에 시간대 차이가 있으므로 JSON의 UTC epoch와 실행 ID를 기준으로 한다.
