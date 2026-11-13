# 정책 계약 반례 실행 결과

합성 계약 시험이다. 제품 기능·탐지율·모델 성능 검증이 아니다.

| 사례 | 조건 | 기대 | 문서 해석 | 실험용 검증 추가 | 후속 행동 |
|---|---|---|---|---|---|
| C01 | 비공개 객체를 무권한 계정이 조회 | BOLA | BOLA | BOLA | historical_verdict |
| C02 | 비공개 객체 403 차단 | 정상 | 정상 | 정상 | historical_verdict |
| C03 | 비공개 객체 404 차단 | 정상 | 정상 | 정상 | historical_verdict |
| C04 | 공개 객체의 정상 조회 | 정상 | 정상 | 정상 | historical_verdict |
| C05 | 허용된 공유 대상의 정상 조회 | 정상 | 정상 | 정상 | historical_verdict |
| C06 | 공유 대상 밖 계정의 조회 | BOLA | BOLA | BOLA | historical_verdict |
| C07 | 소유자 기준 조회 실패 | 보류 | 보류 | 보류 | rescan |
| C08 | 다른 객체를 받은 응답 | 보류 | 보류 | 보류 | rescan |
| C09 | 통신 오류를 차단으로 오인하지 않음 | 보류 | 보류 | 보류 | rescan |
| C10 | 목록에서 객체가 안 보임은 차단 증거 아님 | 보류 | 보류 | 보류 | rescan |
| U01 | 관리자 예외의 적용 여부 미확인 | 보류 | BOLA | 보류 | review_policy |
| U02 | 객체별 공유 예외 미확인 | 보류 | BOLA | 보류 | review_policy |
| U03 | 미들웨어 근거 미확인인데 PUBLIC만 확인됨 | 보류 | 정상 | 보류 | review_policy |
| U04 | LLM 초안만 있고 운영자 채택 없음 | 보류 | 보류 | 보류 | review_policy |
| U05 | 현재 값에 적용할 정책 항목 미확인 | 보류 | 보류 | 보류 | review_policy |
| U06 | 이 계정에는 무관하다고 확인한 관리자 예외 | BOLA | BOLA | BOLA | historical_verdict |
| U07 | 정책이 허용한 공개 조회를 앱이 403 거부 | 보류 | 보류 | 보류 | review_policy |
| U08 | 정책이 허용한 공유 조회를 앱이 404 거부 | 보류 | 보류 | 보류 | review_policy |
| S01 | 목록의 공개 요약 정책과 응답 범위가 일치 | 정상 | 정상 | 정상 | historical_verdict |
| S02 | 같은 객체의 상세 본문은 비공개 | BOLA | BOLA | BOLA | historical_verdict |
| S03 | 목록 요약용 공개 규칙을 상세 본문에 재사용 | 보류 | 정상 | 보류 | review_policy |
| S04 | 다른 객체의 공유 대상 목록을 가져옴 | 보류 | 정상 | 보류 | review_policy |
| S05 | 지원하지 않는 조직·그룹 상속 권한 | 보류 | BOLA | 보류 | review_policy |
| S06 | 로그인 근거가 있는 signed_in 규칙 | 정상 | 정상 | 정상 | historical_verdict |
| S07 | 계정 별칭은 있으나 로그인 근거 없음 | 보류 | 정상 | 보류 | rescan |
| S08 | 관련 예외가 있지만 효과를 표현하지 못함 | 보류 | BOLA | 보류 | review_policy |
| R01 | 정책 버전만 변경: 같은 시점 근거로 재판정 | 정상 | 정상 | 정상 | historical_verdict |
| R02 | 공개 범위 필드 위치 변경 | 보류 | BOLA | 보류 | rescan |
| R03 | 소유자 필드 위치 변경 | 보류 | BOLA | 보류 | rescan |
| R04 | 같은 계정 별칭의 실제 사용자 ID 변경 | 보류 | BOLA | 보류 | rescan |
| R05 | 정책이 참조하는 계정 역할 변경 | 보류 | BOLA | 보류 | rescan |
| R06 | 검사 대상 앱 버전 변경 | 보류 | BOLA | 보류 | rescan |
| R07 | 다른 대상 서버의 과거 근거 | 보류 | BOLA | 보류 | rescan |
| R08 | 공개 범위 없는 구형 v1 근거 | 보류 | 보류 | 보류 | rescan |
| R09 | 과거 계정 식별 매핑이 저장되지 않음 | 보류 | 보류 | 보류 | rescan |
| R10 | 추출기 버전 변경 시 호환성 미확인 | 보류 | BOLA | 보류 | rescan |
| R11 | 불리언 false를 문자열 false로 오인하지 않음 | 보류 | 보류 | 보류 | review_policy |
| R12 | 불리언 false의 명시적 타입 규칙 | BOLA | 보류 | BOLA | historical_verdict |
| R13 | 저장 이후 근거 변경을 해시로 발견 | 보류 | 정상 | 보류 | rescan |
| R14 | 정책 수정 이후에도 과거 검사 시점으로 한정 | BOLA | BOLA | BOLA | historical_verdict |

`review_policy`: 사람의 정책 확인/범위 수정. `rescan`: 필요한 근거를 추가 확보한 뒤 재평가.
`historical_verdict`: 저장된 근거 수집 시점에 한정한 판정. 현재 상태 보장이 아니다.

전체 입력·사유·비교값·소스 해시는 results.json 및 cases.json을 확인한다.
