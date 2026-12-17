# #335 개발 데이터 비교: 검증, 파일럿, 실행 절차

2026-12-18에 [Akto 전수 재실행](full-run-2026-12-17.md)을 완료했다. #289 개발 GET 7,929건을 모두 선택해 로컬 Akto로 검사했고, 7,528건이 등록됐다. 저장 경고 3,561건 중 변형 요청 기준 BOLA 3,521건과 공개 프로필 오경고 40건을 확인했다. AP-EYE의 네 앱 전체 최종 요청별 판정과 두 도구의 같은 원본 요청 성능 비교는 아직 없다.

2026-12-16에 [저장 결과 전수 대조와 완료 조건](saved-evidence-inventory.md)을 추가했다. Akto DB의 #289 사례는 기존 80개 묶음 안에 있었고 AP-EYE 최종 판정과 연결된 원본은 0건이었다. 저장된 경고 변형 요청 28건은 별도 서명 검증으로 정탐 21건·공개 프로필 오탐 7건을 확인했다. 75%는 이 28건의 경고 정밀도이며 원본 7,929건의 탐지 성능이 아니다.

2026-12-16에 [네 앱의 소유자 불일치 기준선과 Akto 검사 기록](source-comparison.md)을 대조했다. 기준선은 원본 7,929건에서 확인 노출 893건과 공개 허용 20건을 표시했다. Akto의 본 실험 70건 중 경고가 연결된 28건에서 원본의 소유자가 불일치한 건수는 9건이다. 두 도구의 최종 판정 쌍은 0건으로 성능 비교는 보류한다.

2026-12-15에 [네 앱의 Akto 검사 범위와 경고 근거](archive-analysis.md)를 재집계했다. 본 실험 원본 70건 중 49건에서 기본 템플릿이 실행됐다. 이름 수정 전후에 FUZZ가 선택한 원본은 같은 21건이고 경고는 모두 0건이었다. 당시 [본문 없는 경고 기록](akto-probe-alert-audit.json)에서는 소유자 전용 21건의 호출자를 확인할 수 없었다.

2026-12-13에 [같은 사례 인정 기준과 저장 결과 대조](case-alignment.md)를 추가했다. 개발 자료 7,929건에서 재실행의 응답 원문이 일치한 7,705건을 확인했다. 그중 3,690건은 앱·API·상태·경로·본문 해시가 같아도 요청자에 따라 정답이 섞인 묶음에 속한다. 파일럿 결과를 해당 API의 모든 요청에 복제하지 않았다. 현재 두 도구의 최종 판정을 함께 확인한 요청은 0건이며, 비교 성능은 `NA`다.

2026-12-12에 #289 공유 데이터의 무결성과 기존 결과의 재사용 가능성을 확인하고, VulnShop 개발 사례 2건으로 로컬 Akto 파일럿을 실행했다. 네 앱 전체 비교에 앞서 팀이 확인할 [실행 절차](PROTOCOL.md)와 [파일럿 결과](live-pilot.md)를 정리했다. 당시 네 앱 전체의 Akto 재실행과 AP-EYE 전체 최종 판정 실험은 완료되지 않았다.

데이터·기존 결과 감사의 기준 저장소 커밋은 `49f4d5911ed647bbb42f4231a84eecf95ce478ff`이다. 기존 작업공간을 변경하지 않고 별도 worktree에서 정리했다.

## 확인한 결과

- 기존 데이터 검증기 `verify.py`가 통과했다. 전체 74,621요청의 입력/정답 연결, 파일 해시, 정상 학습·보정 분할을 확인했다. 원본에 이미 기록된 미해결 모델 응답 참조 1건은 그대로 남아 있다.
- 이번 비교의 입력은 **development 11,461건**이다. train 52,632건과 calibration 10,528건을 비교표 분모에 합치지 않는다.
- 입력 전체는 보존하고, **GET 객체 읽기 정답이 확정된 7,929건**을 주 채점 범위로 고정했다. 확인 노출 893건이 양성이고, 허용된 읽기 6,635건과 객체 접근 차단 401건이 음성이다.
- 로그인·설정·지원·인증 거부 3,523건은 문맥용으로 유지하며, 객체 BOLA 판정의 정상 성공 사례로 세지 않는다. 정답 불명 9건은 별도 보고한다.
- 지정한 기존 결과 파일 14개를 확인했다. Akto 과거 CSV 12개와 #312 부분 결과에서는 현재 개발 데이터와 직접 일치하는 요청 ID를 찾지 못했다. 이 결과는 확인한 파일과 ID 열에 한정되며, 외부 대응표의 부재를 증명하지 않는다.
- 최신 저장소의 #289 모델 벤치마크는 VulnShop `GET /api/users/{id}` 한 API에 대한 **1차 선별 집계**다. 네 앱 전체의 2차 최종 판정 결과로 사용할 수 없다.
- 로컬 Akto `1.78.5_local`에서 VulnShop 양성 GET 2건의 기본 BOLA 템플릿 3종과 `FUZZ_USER_ID` 이름 목록 수정 전·후 파일럿을 수행했다. `ADD_USER_ID`는 한 API에 경고, `FUZZ_USER_ID`는 두 API 무경고, `REPLACE_AUTH_TOKEN`은 두 API Skip이었다. 실행된 테스트의 원본 사례 ID는 저장 요청 헤더에서 확인했지만, 장바구니 사례의 현재 응답이 원본과 달라 성능 채점에는 넣지 않는다. 상세 설정·YAML 해시·실행 ID·해석 한계는 [실측 파일럿](live-pilot.md)에 기록했다.
- 2026-12-13에 [네 앱 재전송 사전 점검](replay-preflight.md)을 추가했다. 채점 대상 GET 7,929건 전부 현재 앱에서 원본과 같은 HTTP 상태였고, 원본 응답 해시가 있는 7,745건 중 7,705건은 응답 바이트도 같았다. 비밀 필드를 제외한 JSON은 7,881건이 같고 나머지 48건의 변경 필드를 기록했다. 이 점검은 Akto/AP-EYE 탐지 결과가 아니다.

| 앱 | 입력 전체 | 확인 노출 | 허용 읽기·객체 차단 | 문맥용 | 정답 불명 |
| --- | ---: | ---: | ---: | ---: | ---: |
| crAPI | 2,721 | 201 | 1,502 | 1,017 | 1 |
| DVAPI | 2,836 | 199 | 1,600 | 1,037 | 0 |
| vuln-bank | 3,240 | 204 | 2,307 | 726 | 3 |
| VulnShop | 2,664 | 289 | 1,627 | 743 | 5 |
| 합계 | 11,461 | 893 | 7,036 | 3,523 | 9 |

이 수량은 요청 사례 수이며 독립 취약점 수가 아니다. 문맥용·불명 요청도 `score.py`가 생성하는 `artifacts/request-ledger.csv`에 유지한다. 원래 입력 파일을 줄이거나 정답 라벨을 탐지 입력에 합치지 않았다. 생성 원장은 정답을 포함하므로 **채점 전용**이며, 이미 공유된 데이터에서 재생성할 수 있어 이 PR에는 포함하지 않는다.

## 비교 및 채점 기준

결과 행은 `ap_eye_final`, `akto_before`, `akto_after`의 세 가지다. Akto 수정 전은 필요한 환경·인증·역할 설정을 갖춘 기준이며, 수정 후와 데이터·정답·채점 범위를 동일하게 유지한다. 설정·수정 이력과 해시를 기록한다. 개발 결과를 보며 선택한 설정은 독립 평가 결과로 해석하지 않는다.

AP-EYE 1차 선별 점수는 최종 BOLA 판정으로 대체하지 않는다. Akto가 별도 조건에서 발견한 API 취약점도 원래 요청의 BOLA 정답에 자동 연결하지 않는다. 저장된 증거로 같은 평가 사례임을 확인한 결과만 `case_match=verified`로 입력한다. 이 집계기는 대응 여부를 스스로 검증하지 않으며, 제공된 결과와 근거 참조를 채점한다.

| 결과 상태 | 전체 양성 재현율 | 추가 처리 |
| --- | --- | --- |
| detected | TP | 음성 정답에 대해서는 FP |
| not_detected | FN | 음성 정답에 대해서는 TN |
| skip | FN | 검사 제외 사유 별도 집계. 음성 Skip은 TN으로 인정하지 않음 |
| abstain | FN | 최종 보류로 별도 집계. 검사한 양성 분모에는 포함 |
| error / unmatched / 누락 | 확정 성능값 산출 보류 | 미탐이나 Skip으로 자동 변환하지 않음 |

주지표는 `TP / 전체 양성` 재현율이며 Skip과 보류를 포함한다. 보조지표는 `TP / 실제 검사한 양성` 재현율이다. 정밀도는 `TP / (TP+FP)`다. `fpr_decided_negatives`는 **정상/탐지 결정이 실제로 나온 음성**에서의 오탐률이며, 전체 음성에 대한 오탐률로 표시하지 않는다. 모든 누락·오류·Skip·보류 수를 정답 그룹별로 함께 남긴다. 분모가 0이면 `null`/`NA`다.

현재 세 결과 행은 모두 `not_run`이다. 이는 결과 묶음이 아직 공급되지 않았다는 뜻이며 도구가 모든 요청을 놓쳤다는 뜻이 아니다. [comparison.csv](artifacts/comparison.csv), [상세 JSON](artifacts/comparison.json)에 같은 상태를 기록했다.

## 재현 가능한 오프라인 검사

Python 표준 라이브러리만 사용한다. 아래 명령은 파일만 읽고 집계하며, 앱·Akto·외부 모델을 호출하지 않는다. 저장소 루트에서 실행한다.

```powershell
python -B docs/dataset/issue289-development-v1/verify.py
python -B docs/akto/rerun-2026-12/score.py --dataset docs/dataset/issue289-development-v1 --output docs/akto/rerun-2026-12/artifacts
python -B docs/akto/rerun-2026-12/audit_existing_results.py --repo . --commit 49f4d5911ed647bbb42f4231a84eecf95ce478ff --artifacts docs/akto/rerun-2026-12/artifacts
python -B -m unittest discover -s docs/akto/rerun-2026-12 -p test_score.py -v
```

`--results`를 생략하면 결과 미수집 상태로 산출물을 만든다. 실제 저장 결과가 있으면 각 arm의 JSON 묶음을 `--results <파일>`로 추가한다. 테스트의 합성 결과를 실제 성능표에 넣지 않는다.

비공개 원본 로그가 있는 환경에서는 [이름 조건 감사 스크립트](audit_fuzz_name_gate.py)에 `--dataset`, `--raw`, `--template`, `--output`을 지정해 [정적 검사 결과](artifacts/fuzz-name-gate-audit.json)를 재현할 수 있다. [실행 절차](PROTOCOL.md)는 Akto 재전송과 AP-EYE 최종 판정의 추가 확인 조건을 적는다.

## 저장 결과 입력 형식

아래는 단일 결과 묶음의 최소 형식이다. 도구 간 비교에서는 [판정 근거 검토 기록](case-alignment.md#저장된-판정의-검토-기록)을 함께 확인해 양쪽에서 인정된 같은 사례만 채점한다.

JSON 최상위에 다음 정보를 포함한다. 해시·버전·실행 식별자는 실제 기록을 사용한다.

| 필드 | 내용 |
| --- | --- |
| schema | `ap-eye.issue335.saved-results/1` |
| arm | `ap_eye_final`, `akto_before`, `akto_after` 중 하나 |
| dataset_manifest_sha256 | 현재 `manifest-v3.json`의 SHA-256 |
| evaluation_unit | `request` |
| config_sha256 | 동결한 설정 파일의 SHA-256 |
| detector_version / run_id / evidence_index | 도구·모델 버전, 실행 식별자, 근거 색인 참조 |
| records | 요청별 결과 객체 목록 |

각 결과 객체에는 `request_id`, `status`, `evidence_ref`가 필요하다. 탐지·무탐·Skip·보류에는 `case_match: "verified"`가 필요하며, Skip·보류·오류·대응 불가에는 `reason`도 필요하다. 동일 arm 안에서 템플릿별 결과를 사전에 증거에 따라 통합하고, 그 통합 규칙을 설정 기록에 포함한다. API 경로만 같은 결과를 요청별 판정으로 강제하지 않는다.

중복 ID, 입력 밖 ID, 다른 manifest, 같은 arm의 여러 설정, 확인되지 않은 사례 대응은 오류로 거부한다. 입력 스키마와 출처 필드의 형식을 확인하지만 근거 파일의 내용이나 설정 해시의 진위까지 증명하지는 않는다.

## 남은 실행 범위

- [Akto 전수 재실행](full-run-2026-12-17.md)은 원본 GET 7,929건을 모두 선택했고 7,528건의 검사 결과와 401건의 미등록 사유를 남겼다. 앞선 [70건 검사 기록](live-batch-2026-12-15.md)은 파일럿이며, 비공개 원본·인증 자료는 이 폴더에 복사하지 않았다.
- 네 앱 원본 GET 7,929건의 인증과 HTTP 상태를 재현했다. 원본 해시가 있는 7,745건 중 7,705건은 응답 바이트가 같고, 비밀 필드를 제외한 JSON은 7,881건이 같다. VulnShop 장바구니 40건과 공개 상품 8건에서 다른 값이 확인됐다. 원본 해시가 없는 184건은 응답 원문 일치 여부를 판단할 수 없으며, 특히 장바구니의 원본 사례 대응을 별도로 확인해야 한다. [재전송 집계](artifacts/replay-preflight-summary.json)는 탐지 성능이 아니다.
- [API·정답·템플릿별 결과](artifacts/archive-matrix.csv)와 [전체 원본의 검사 범위](artifacts/archive-coverage.csv)를 구분했다. 표본 밖 원본에는 Akto 판정을 복제하지 않았다. 원본과 변형 요청의 정답을 구분해야 한다.
- 네 앱 전체에 대한 AP-EYE 최종 요청별 판정도 아직 확보하지 못했다. [단일 API의 1차 선별 결과](../../289-multimodel-request-bola-benchmark.md)는 별개다.
- 필드 이름 수정은 [전수 실측](full-run-2026-12-17.md)에서 변형 요청을 늘렸지만 경고를 추가하지 못했다. 원본 요청의 성능값은 Akto 변형 요청의 정답과 AP-EYE 최종 판정이 없어서 `NA`다.

따라서 **#335를 완료로 처리하거나 이 자료를 논문의 완성된 성능 비교표로 쓰면 안 된다.**

## 근거

- [이슈 #335](https://github.com/AP-EYE/workspace/issues/335)
- [#289 공유 데이터 설명](../../dataset/issue289-development-v1/README.md), [정답 해석 안내](../../dataset/issue289-development-v1/TEAM-GUIDE.md)
- [기존 Akto 집계 및 해석 범위](../baseline/summary.md)
- [요청별 단계 구분 기록](../../results/09-integrated-evaluation/README.md)
- [Akto 공식 테스트 역할 설명](https://docs.akto.io/test-editor/how-to/add-test-role-in-editor)
