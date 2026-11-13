# 공개 API 연구 자료에서 관측 신호·규칙 후보 도출

**상태:** 오프라인 추출·감사 및 단일 요청 후보의 탐색 평가 완료. 독립 공격 정답이 없어 규칙 채택·개발 DB 재생은 보류. 본문 숫자는 2026-11-13 실행에서 측정한 결과이며 운영 탐지 실적이 아니다.

## 산출물 지도

- `01-source-catalog.md`: 실제 사용한 출처/해시/라이선스.
- `02-extraction-method.md`: 원본→공통 필드/제외/비식별/실행 명령.
- `03-data-card.md`: 구성, 정답의 의미, 허용·금지 해석, split.
- `04-split-and-leakage.md`: 노출 이력과 중복 신호.
- `05-rule-cards.md`와 `rules.frozen.json`: 규칙 후보, 고정 해시, 반례, 채택 판단.
- `06-evaluation.md`: 실제 비교와 정답 부재 처리.
- `07-dev-db-replay.md`: 아직 실행하지 않은 재생 조건과 보류 이유.
- `08-reproduction.md`: 코드/원본/산출물 검증 명령.
- `decision-log.md`: 계획 대비 변경/실패/제외.
- 원문·가명 데이터는 Git **밖** `C:/Users/imcas/AppData/Local/ap-eye-research/api-corpus/runs/`에만 있다. 저장소에는 코드·집계·절차만 포함한다.

## 현재 결론

FUR-API는 요청별 정상/이상 라벨이 있으나 공격 종류 정답이 없다. ATRDF-1 train에서 경로 `..` 후보가 traversal 태그 270건에 전부 걸렸지만, 동일 생성기의 validation 755건에는 **Attack_Tag 필드 자체가 없다**. validation의 경고 48건을 FP라고 부를 수 없고 precision/recall은 N/A다. RESTCov Petstore 140쌍 중 1개를 크기 제한으로 제외한 139쌍에서 명세 미매핑 1건(404)을 보았지만 공격 정답은 없다. 따라서 현시점에 활성화 가능한 검증된 새 탐지 규칙은 **0개**다.

미해결: 외부 독립 정답과 라벨 의미 확인, 출처 계약/명세 격리 구현, DB 백업 및 안전한 연구 재생 경로. 기존 `/traffic`, 활성 규칙, 개발 DB는 이번 실행에서 변경하지 않았다.
