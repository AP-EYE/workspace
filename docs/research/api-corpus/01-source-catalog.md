# 자료 출처·버전·재배포 판단

원문 필드를 실제로 읽은 **자료 원본 조사(1차)**와 저장소 문서의 서술을 구분한다. 기록 날짜 2026-11-13. SHA-256은 다운로드한 바이트에서 계산했다.

| 출처 | 버전(커밋)·원본 위치 | 원본 SHA-256 | 원본 행/쌍 | 라벨 | 이용 판단 |
|---|---|---|---:|---|---|
| FUR-API train | [`train.csv`](https://github.com/yijunL/FUR-API/blob/fe63412637b60f7273d71613d9b8d39acd286187/dataset/train.csv) | `b86549a4e3167754cf747d7a12c704a40a6bb36560818d27e2fa4ad55fe02acb` | 20,060 | 요청 `type` normal/anomaly | GitHub API 라이선스 null, 라이선스 파일 미발견. 원본 재배포 보류 |
| FUR-API test | [`test.csv`](https://github.com/yijunL/FUR-API/blob/fe63412637b60f7273d71613d9b8d39acd286187/dataset/test.csv) | `7a71ae7ca2a7a54efb1507c7d3c05ca8963c313b676ae2c3be397be016809a1c` | 1,150 | 요청 `type` | 같은 이용 제약, 이전 조사에서 이미 열람 |
| ATRDF-1 train | [`dataset_1_train.7z`](https://github.com/ArielCyber/Cisco_Ariel_Uni_API_security_challenge/blob/9494785a35dfa447bedddd80c0bb3fff3f0f464a/Datasets/dataset_1_train.7z) | `29af96d8f701370aa12b3ca770ed23bb0963d76fe2506aa642a8f50350aa32f9` | 4,282 | `request.Attack_Tag`: None 또는 공격 유형 | GitHub API 라이선스 null, 라이선스 파일 미발견. 원본 재배포 보류 |
| ATRDF-1 val | [`dataset_1_val.7z`](https://github.com/ArielCyber/Cisco_Ariel_Uni_API_security_challenge/blob/9494785a35dfa447bedddd80c0bb3fff3f0f464a/Datasets/dataset_1_val.7z) | `fda545233a94fb5c028d2ea5788031eac88d8fda548d00c7d842d6953a613b69` | 755 | **`Attack_Tag` 필드가 전 행에 없음** | 공격 정답으로 사용 불가. 같은 생성기의 추가 관측값 |
| RESTCov Petstore | [저장소 고정 커밋](https://github.com/2tolgahan2/RESTCov/tree/db317405ee48a8e8a33df814dd3d50bc5dbde469/examples/petstore), [라이선스](https://github.com/2tolgahan2/RESTCov/blob/db317405ee48a8e8a33df814dd3d50bc5dbde469/LICENSE) | 저장소 ZIP `0a9c8b4a0c72d4fb253998a65f7a6f55d56f1278d6e77a1bd4891ced734d360c` | 140쌍, Swagger 20개 연산 | 공격 정답 없음 | 라이선스 첫 줄 CC BY-NC-SA 4.0; 재배포·상업 이용 조건 별도 검토. 원본 미포함 |

APISensor의 Figshare 복제 패키지는 원문 파일 접근·필드 확인 실패로 이 데이터셋에 **포함하지 않았다**. ATRDF 2/4의 앞선 파일 조사도 동일 스키마 보장이나 이 실험의 독립 평가 근거가 아니다. URL 공개 여부는 재배포 허용을 뜻하지 않는다. 원본 쿠키·Authorization·원 IP·접속 문자열은 코드/문서/저장소에 복사하지 않는다.
