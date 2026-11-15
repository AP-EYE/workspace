# 다운로드·추출·정제 방법

## 입력·행 회계

`python -m ap_eye.research.api_corpus <build-fur|build-atrdf|build-atrdf-val|build-restcov> --out <새 빈 폴더> --key-file <저장소 밖 파일>`을 `src/`에서 실행한다. 해시/크기가 고정된 원본만 받는다. FUR은 메모리에서 CSV 파싱, ATRDF는 7z에서 지정 JSON 한 파일을 임시 출력 스트림으로 열고 압축 원본을 임시 폴더에서 삭제, RESTCov는 고정 ZIP의 Petstore 140쌍·명세만 메모리에서 읽는다. ZIP 총 크기·엔트리 수·총 확장 크기·개별 로그 크기를 제한하고 외부 파일로 압축 해제하지 않는다.

| 자료 | 원본 | 보존 | 제외 | 구체적 이유 |
|---|---:|---:|---:|---|
| FUR train | 20,060 | 20,022 | 38 | 무효 메서드/HTTP 상태/경로 38 |
| FUR test | 1,150 | 1,149 | 1 | 무효 HTTP 1 |
| ATRDF-1 train | 4,282 | 4,282 | 0 | 없음 |
| ATRDF-1 val | 755 | 755 | 0 | 없음 (정답 없음은 행 제외 사유가 아니라 유보) |
| RESTCov Petstore | 140 | 139 | 1 | 69번 요청 로그 9,920,360바이트: 개별 로그 100,000바이트 상한 초과 |

각 `manifest.json`에 원본 URL·SHA-256·보존/제외 수, `exclusions.csv`에 사유별 수를 남긴다. 현재 `exclusions.csv`는 **행별 번호가 아닌 사유별 집계**다. 이 한계는 후속 과제로 기록한다.

## 출처별 원본→공통 필드

| 공통 | FUR-API | ATRDF-1 | RESTCov Petstore |
|---|---|---|---|
| `timestamp`, `time_basis` | `timestamp` 분 단위, 시간대 부재 → UTC를 **가정** | 요청 `headers.Date`, 초 단위, 명시 시간대만 허용 | 응답 `Date`, 초 단위. 없으면 null; 요청 도착 시각 아님 |
| `method`, `status` | `method`, `status` | `request.method`, `response.status_code` | HTTP 시작 행 두 개 |
| `api_key` | 메서드 + 원래 URL의 **path만** SHA-256/24 | 같은 방식 | Swagger basePath + 명세 템플릿을 매핑한 경우 메서드/템플릿, 아니면 메서드 + 경로 해시 |
| `principal_key` | 원 IP의 출처별 HMAC. `source_ip_proxy`로 표기 | Cookie의 출처별 HMAC. `cookie_fingerprint_not_account` 또는 null | Authorization의 출처별 HMAC. `authorization_fingerprint_not_account` 또는 null |
| `original_label` | `type`을 별도 labels 파일에 | `Attack_Tag`가 존재하면 None=normal, 유형=anomaly. **키 자체가 없으면 null** | 공격 라벨 없음: null |
| 안전 특징 | 현재 없음 | URL 경로의 `..` 세그먼트 여부. 제한된 percent decoding 최대 4회, 쿼리/본문/쿠키는 검사·보존하지 않음 | Swagger `(method, basePath + path template)` 미매핑 여부 |

원문 요청·응답/헤더/쿠키/본문/쿼리/IP/인증 토큰은 `events.jsonl`에 쓰지 않는다. 로컬 HMAC 키 파일은 Git 밖 별도 경로에 두고 Windows에서는 상속 제거 후 계정과 SYSTEM 권한만 부여한다. 이벤트와 정답은 `event_id`로만 연결된다. 상태 200/404/401은 성공한 공격이나 취약점 증명이 아니다. `route_mapping_status=unmatched`도 실존 섀도 API의 확정 판정이 아니다.

## 출력과 검증

`events.jsonl`, `labels.jsonl`, `audit.json`, `manifest.json`, `splits.json`, `exclusions.csv`(UTF-8 BOM), `checksums.sha256`. 원본 없이 입력 해시가 동일하고 같은 로컬 HMAC 키를 사용하면 이벤트/정답 출력이 결정적이다. `verify_run()`은 6개 파일 해시, 이벤트↔정답 1:1, 금지 이벤트 키·특징 허용 목록, 원본=보존+제외를 다시 확인한다. 키 자체는 결과·로그·저장소에 넣지 않는다. 현재 manifest는 실행 시각과 환경 버전 정보를 저장하지 않으므로 실행 기록 문서로 보완하며 자동 기록은 미완료다.
