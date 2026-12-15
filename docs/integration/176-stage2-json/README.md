# #176 2차 LLM 연결 — JSON v4와 운영 흐름

2026-11-18. **1차 의심·정보 부족 후보 → 실제 로컬 LLM → JSON 검증 → PostgreSQL → 운영 화면**을 연결했다. 정책 없는 후보도 분석한다. 선정한 Memos 36건의 [별도 모델 블라인드 검토와 근거 조정](independent-review.md)까지 기록했다. [#176](https://github.com/AP-EYE/workspace/issues/176)의 완료 조건별 산출물을 [#182](https://github.com/AP-EYE/workspace/pull/182)에 갖추므로 `Closes #176`을 유지한다. 팀 승인·병합은 별도다.

## 1. 리뷰 반영과 규격

- 신뢰도 미확인은 #179·#172와 같은 **-1**로 통일했다. 0~1은 신뢰도다. 미확인 2인 v3와 의미가 달라 본문·서버 결과를 `/4`로 올렸다. 이전 기록은 원본 버전으로 보존하고 자동 변환하지 않는다.
- 2026-11-28 [#271](https://github.com/AP-EYE/workspace/issues/271)에서 `/5`로 올렸다. `identity`에 `anonymous`(인증 헤더·세션 쿠키 없음)를 추가하고, `anonymous + blocked`를 객체·권한과 관계없는 정상 조합으로 넣었다. 판정 조합은 필요한 항목만 지정하고 나머지는 어떤 상태든 허용한다. v4 기록은 그대로 보존한다.
- **숫자 결측 규칙은 `confidence`에 적용한다.** 서버 봉투의 `analysis=null`은 분석 결과 없음, `error_code=null`은 오류 없음, `analysis_id=null`은 호출자 ID 없음, `transfer_policy=null`은 전송 범위 미확인을 나타낸다. 이는 서버 계약의 설계 판단이며 교수님이 각 예외를 승인했다고 주장하지 않는다.
- 중간 규격·검증 산출물 이후 실제 호출·자동 등록·저장·화면 표시를 추가했다.

| 자료 | 역할 |
|---|---|
| [analysis.schema.json](analysis.schema.json) | `ap-eye.stage2-analysis/5`: LLM 판단 본문 |
| [result.schema.json](result.schema.json) | `ap-eye.stage2-result/5`: 서버 결과 봉투 |
| [analysis.example.json](analysis.example.json) · [results.example.json](results.example.json) | 설명용 예시. 실제 모델 결과와 구분 |
| [review-criteria.md](review-criteria.md) | 모델 답과 독립된 평가 정답 검토 기준 |
| [independent-review.md](independent-review.md) | 36건 블라인드 검토 원답·오류·공식 근거 조정, 완료 조건 대응 |
| [verification.md](verification.md) | 실제 실행·회귀 검증과 한계 |

본문의 모든 키는 필수다. `decision`은 정상·보류·BOLA, `confidence`는 0~1 또는 -1, `reason`은 전체 판단 이유다. `basis`는 신원·객체 대응·읽기 허용 의도·실제 반환/차단의 상태와 근거 ID, `evidence`는 근거의 해석 이유, `context`는 한계와 추가 확인 사항이다.

| 판단 | 필요한 상태 |
|---|---|
| 정상 | 신원·객체 확인 + 허용된 읽기 내용 반환, 또는 금지된 읽기의 안전한 차단 |
| BOLA | 신원·객체 확인 + 독립 근거상 읽기 금지 + 보호 내용 실제 반환 |
| 보류 | 필수 근거 부재·충돌 또는 앞의 결론을 지지하지 못함. 부족 사유 필수 |

신뢰도 -1은 판단 보류와 별개이며 화면에서 **미확인**으로 표시한다. 퍼센트·평균·임계값은 0~1에만 적용한다. confidence의 null·문자열·불리언·NaN/Infinity·범위 밖 숫자는 거부한다. 높은 신뢰도도 필수 근거를 대신하지 않는다.

결과 봉투의 `status=ok/unavailable/error/skipped`는 실행 상태다. `ok, decision=보류`와 모델 실행 실패를 구분한다. 실패는 `analysis=null`과 고정 오류 코드로 남기며 검증 실패를 보류 판단으로 바꾸지 않는다. 3회 판정이 일치하지 않으면 `skipped/decision_disagreement`로 남기며 모델이 만들지 않은 보류 본문을 합성하지 않는다. JSON은 UTF-8 65,536바이트 이하 객체 하나이며 중복 키·추가 필드·미제공 근거 인용을 거부한다.

## 2. 실제 입력과 모델 호출

`ap_eye.model.stage2.prepare_input(first_stage, evidence=...)`가 서버의 입력 스냅샷을 만든다. 수치 요약은 기존 허용 목록으로 재구성하며 인증정보·원시 요청자 지문·원문 전체·평가 정답은 자동 복사하지 않는다.

추가 근거는 서버 통합 코드에서만 `{ref, kind, text, source_ref}`로 제공한다. kind는 `identity/object/authorization/access/observation`이며, 같은 사례·버전에 대응하는 검토·정제된 요약이어야 한다. 독립 업무 명세·정책·이전에 승인받아 수집한 ARTEX 자료가 있을 때 이 연결점을 사용한다. HTTP API는 임의 근거·프롬프트·모델 설정을 받지 않는다.

`evidence_catalog={ref: kind}`는 입력 자료에서 만들고 모델 출력에서 역으로 만들지 않는다. 요청량을 권한 근거로 표시하지 않는다. 지문·타인 소유·HTTP 200만으로 신원·금지 의도·보호 내용 반환을 확인했다고 하지 않는다. basis에서 인용한 ID는 evidence에도 이유가 있어야 하며 종류도 일치해야 한다.

`analyze_stage2()`는 Ollama에 JSON Schema를 전달하고 반환 JSON을 다시 검증한다. 첫 판정이 정상 또는 BOLA이면 같은 입력을 총 3회 판정하고 decision, 네 basis 상태, 인용 ref 집합이 모두 같을 때만 채택한다. 첫 판정이 보류이면 한 번으로 끝낸다. 한 호출이라도 실패하면 실패 상태를 그대로 보존한다. [구조화 출력](https://docs.ollama.com/capabilities/structured-outputs)의 형식 제약은 사실성까지 증명하지 않는다. 모델 판단은 원본 근거·검토 정답과 별도로 비교한다.

분석기 v2는 생성용 Schema를 별도로 사용한다. 입력에 실제 존재하는 종류별 ref와 근거 상태를 제한하고, 판정 요약 `reason`을 판정·상태와 일치하는 4개 문장 중 선택하게 한다. 사례별 상세 설명은 `evidence[].reason`·`context`에 유지한다. 선택한 요약이 근거와 다르면 `$.reason` 검증 오류로 거절하며 모델 답을 보정하지 않는다. 공개 저장 규격 v4와 과거 자유 서술 기록은 변경하지 않는다. [원인 분석·실제 모델 재검증](failure-analysis.md)을 참고한다.

전용 설정 `src/ap_eye/model/stage2-config.json`은 로컬 `qwen3:8b`, 루프백 `localhost:11434`, 온도 0, 출력 상한 2,048토큰, 호출 제한 300초, 판정 반복 3회다. `decision_repetitions`는 1 또는 3만 받는다. 온도 0도 모델의 결정성을 보장하지 않으므로 세 응답이 다르면 `held`로 남겨 재현율이 낮아질 수 있다. 뒤 호출에서 오류나 시간 초과가 나면 앞선 의견도 채택하지 않고 전체 실행을 실패로 기록한다. `AP_EYE_STAGE2_CONFIG`로 별도 JSON 설정 경로를 지정할 수 있다. `model_version`은 운영자가 실제 digest를 기록하며 미확인이면 `unknown`이다. 기존 평문 설명 설정과 분리했다.

루프백 주소 검증·프록시 비사용·리다이렉트 차단은 기존 백엔드를 따른다. 모델 미설치·미실행은 `unavailable`로 저장한다. 자동 모델 다운로드나 외부 API 전환은 수행하지 않는다.

## 3. 자동 등록·저장·화면

수집 구간 또는 수동 규칙 재생 결과를 저장할 때 같은 DB 트랜잭션에서 2차 작업을 등록한다. `suspect/insufficient`는 후보이며 정상·비활성·1차 실행 실패는 호출 없이 구분한다. #172 공통 결과는 `screening.pipeline.screen()` 또는 `screening.stage2.handoff_stage2()`로 전달한다. 이전 `screening.handoff.handoff()`는 과거 연구 재현용 평문 경로다.

`ops_records`, kind=`stage2_job`에 입력·근거·모델 설정 스냅샷, 시도, 결과와 `decision_gate`를 남긴다. 같은 분석 ID·입력·설정·규격의 자동 호출은 한 번이다. 조치 상태 변경만으로 재분석하지 않는다. 재시도는 이전 결과를 덮어쓰지 않고 다음 시도를 만든다. 동일 입력의 검토 근거를 유지하며 새 입력에는 이전 근거를 자동 승계하지 않는다. `read_access=authenticated`는 인증 사용자의 타인 조회를 허용한다고 별도로 검토한 정책이다. 키 생략과 과거 `owner_only:false`는 미확인으로 유지한다.

분석기 버전도 호출 식별에 포함한다. `analyzer_version`과 `validation_error={code,path}`는 작업 메타데이터이며 공개 결과 봉투의 필드를 바꾸지 않는다. 성공 시 `validation_error=null`, 기존 이력의 새 메타데이터 부재도 유지한다. 제품에는 검증기가 만든 코드·경로만 저장하고 실패 원문·예외 메시지는 저장하지 않는다.

작업자는 DB/환경별 advisory lock을 확보한 뒤 한 번에 한 건씩 실행한다. 추론 중 수집 트랜잭션을 잡지 않는다. 입력이 바뀐 대기 작업은 생략하고, 실행 중 바뀐 결과는 과거 기록으로 남긴다. 시도 번호 순으로 현재 작업을 골라 이전 실행의 늦은 완료가 새 시도를 가리지 않게 한다.

| 작업 상태 | 의미 |
|---|---|
| pending / running | 대기 / 실제 실행 중 |
| completed | JSON 검증까지 성공. 판단은 본문에서 확인 |
| failed | 실행·응답·검증 실패. 고정 오류 코드 확인 |
| interrupted | 작업자 비정상 중단 후 복구. 수동 재시도 필요 |
| superseded | 입력 변경으로 현재 결과에 적용하지 않는 과거 작업 |
| held | 입력 부족으로 호출하지 않았거나 3회 판정 불일치로 확정하지 않음. `reason`으로 구분 |
| skipped | 1차에서 호출 대상으로 선택하지 않음 |

재시작하면 pending을 이어 처리한다. running은 단독 작업자 lock을 확보한 후 interrupted로 표시한다. 동일 실패를 자동 반복 호출하지 않으며 analyst/admin이 재시도한다.

| HTTP 인터페이스 | 동작 |
|---|---|
| `GET /api/results/{id}/stage2` | viewer 이상. 현재 입력의 작업과 시도 이력 |
| `POST /api/results/{id}/stage2` + `{}` | analyst/admin. 비동기 등록·재시도, 202 + 작업 ID. 동일 실행 중 작업 재사용 |
| `GET /api/operations`의 `stage2` | 분석 ID별 현재 작업. 화면은 2초마다 읽기만 수행 |

서버의 운영/시험 트래픽 범위를 확인한다. 화면에는 1차와 별도로 2차 판단·신뢰도·이유·근거·한계·모델·실제 호출 수를 표시한다. 새로고침·조회는 LLM을 호출하지 않는다. 저장된 이전 평문 설명은 별도 접기로 보존한다.

## 4. 재현

`src/`에서 실행한다. DB 검사는 별도 `*_test` DB를 `AP_EYE_TEST_DATABASE_URL`로 지정한다.

```powershell
python -B -m unittest -q ap_eye.tests.test_stage2_contract ap_eye.tests.test_stage2_connector ap_eye.tests.test_stage2_jobs
node ap_eye/tests/stage2_ui.mjs
python -B -m unittest discover -q -s ap_eye/tests -t .
```

실제 검사는 로컬 Memos/게이트웨이와 실행 중인 Ollama가 필요하다. `AP_EYE_DATABASE_URL`은 시험용 로컬 PostgreSQL을 가리켜야 한다. Playwright와 Chromium도 준비한다.

```powershell
python -B -m ap_eye.tests.run_memos_target start
python -B -m ap_eye.tests.run_stage2_e2e --run-id <출력된-run-id> --config <모델-설정.json> --output .runtime/stage2-e2e
python -B -m ap_eye.tests.run_memos_target stop
```

시험 규칙 구간은 5초이며 운영 기본 300초와 구분한다. 실제 GET 3회가 발생한 동일 구간의 후보를 확인하고 실제 LLM 완료·DB 저장·브라우저 자동 갱신·새로고침·모바일·JS 오류·추가 호출 없음을 검사한다. 요청 시각을 복제하거나 가짜 모델 결과를 넣지 않는다. 해당 실행의 전용 DB와 증거를 보존한다.

[실행 확인서](verification.md)의 범위와 한계를 함께 읽는다. 합성 계정의 로컬 연결 검증이며 운영 탐지 성능·사람 검토 완료를 뜻하지 않는다.
