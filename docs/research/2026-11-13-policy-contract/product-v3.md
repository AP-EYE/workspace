# 정책에 필요한 추가 근거와 주인·독자별 재사용 요건 (#154 / PR #155)

> 리뷰 반영: 현재 생산자는 evidence v3 / context 3 / runtime `configured/4`다. `approved_at`은 브라우저 클릭 시각이 아니라 서버 또는 실행 경계의 승인 요청 수락 시각이다. 운영 검사도 쿼리를 사용할 수 있다. 쿼리가 있는 미리보기 설정은 서버 메모리에 최대 10분 보관하고 DB에는 값 없는 식별자만 기록한다. 실행 결과에는 쿼리 값을 저장하지 않으므로 쿼리가 있는 근거의 재사용은 보류한다. 서버 재시작이나 유효기간 만료 시 미리보기부터 다시 해야 한다. 이전 형식으로 DB에 저장된 쿼리 계획은 실행하지 않으며 자동 삭제하지 않는다. 기존 v2 및 context 2 / `configured/3` 기록은 이력 그대로 읽는다.

공개 범위만 저장하면 객체별 공유 대상·테넌트·역할 조건을 쓰는 정책에 근거가 부족하다. 주인의 정책 속성과 독자의 접근 관측에 같은 필수 필드를 요구하면, 주인 응답에 공개 범위가 있어도 독자 응답에 없다는 이유로 불필요하게 보류된다. v3는 **설정한 추가 사실과 필드 존재 여부를 수집하고, 주인·독자별로 필요한 근거를 지정**한다.

기준은 develop `3b169e76c1be4eb0068f4a5917097c26360466c1`과 병합된 #149 설계 head `79863835648d9da5d8635026d8f2949f3fd4bc63`이다. #148/#149의 첫 정책 모델보다 넓은 사실을 담을 수 있도록 생산자 계약을 확장했다. 이 추가 필드가 정책 초안·채택·판정에 모두 연결되었다는 의미는 아니다. [v2 문서·결과](product-v2.md)와 [초기 실험](README.md)은 당시 기록으로 보존한다.

## 설정과 수집 범위

기존 config `version=1`에 선택 필드를 추가한다. 다음은 전체 실행 설정이 아닌 추가 필드의 위치 예시다. 실제 실행에는 기존 대상·두 계정·객체·한도와 명시적 승인이 필요하다.

```json
{
  "accounts": [{
    "name": "reader", "principal": "7", "role": "member",
    "tenant_id": "tenant-a", "groups": ["team-a"],
    "assertion_ref": "operator-notes:17",
    "auth": {"type": "bearer", "env": "AP_EYE_TARGET_READER"}
  }],
  "apis": [{
    "key": "notes", "object_type": "note", "representation": "detail",
    "response": {
      "items": "/data", "id": "/id", "owner": "/creatorId", "visibility": "/visibility",
      "facts": {
        "tenant_id": {"pointer": "/tenantId", "kind": "identifier"},
        "shared_with": {"pointer": "/sharedWith", "kind": "identifier_list"},
        "allowed_roles": {"pointer": "/allowedRoles", "kind": "identifier_list"},
        "state": {"pointer": "/state", "kind": "scalar"}
      },
      "fields": {"title": "/title", "content": "/content"}
    }
  }]
}
```

| 위치 | 기록하는 정보와 한계 |
|---|---|
| `response.facts` | API당 최대 16개 이름→JSON pointer/kind. `scalar`: 문자열 256자 이하·불리언·정수·유한 실수·null. `identifier`: 문자열/정수 ID(표현 길이 1~128자) 또는 null. `identifier_list`: ID 최대 128개인 평면 목록 또는 null. 원래 타입을 보존하며 객체·중첩 목록은 거절한다. |
| `response.fields` | API당 최대 32개 이름→JSON pointer. 선택 필드의 존재·JSON 타입만 기록하며 내용은 저장하지 않는다. 문자열·숫자·불리언·null·배열·객체를 구분한다. |
| API `object_type`, `representation` | 운영자가 입력한 객체 종류와 목록/상세 등 표현 분류. API/query 키/응답 매핑과 함께 당시 문맥에 저장한다. 응답 전체 구조나 표현 동등성을 자동 검증한 값은 아니다. |
| 계정 `tenant_id`, `groups` | 문자열/정수 테넌트와 최대 128개 평면 그룹 ID. 당시 principal/role처럼 값·출처·확인 상태를 남긴다. 생략/null은 미기록, 빈 groups는 운영자가 빈 목록을 입력한 상태다. |
| 계정 `assertion_ref` | 운영자가 확인 자료를 찾을 때 쓸 짧은 참조. 인증서·토큰·비밀번호를 넣는 필드가 아니다. 참조의 실제 내용 조회나 신원 검증은 하지 않는다. |

이름은 영문·숫자·`_`·`-` 1~80자이며 JSON pointer는 기존 256자 제한과 escape 규칙을 따른다. facts는 루트 전체를 선택할 수 없다. fields의 빈 pointer는 객체 루트의 존재·타입만 기록한다. 계정별·API별 매핑은 승인 미리보기 JSON에 표시된다. 승인 후에는 해당 설정 사본을 사용한다.

실행 결과의 `facts[]`는 `name/state/type/value`, `fields[]`는 `name/state/type`이다. 각 이름의 출처 pointer/kind와 계정 정보는 실행당 `context` 한 번에 기록한다. 관측 시각·계정·API·객체·실행/승인 참조·digest는 v2 계약을 이어 쓴다. 기존 scan 레코드에 이 JSON을 저장하며 새 DB나 이력 화면을 추가하지 않는다.

| 추가 필드 상태 | 의미 |
|---|---|
| `value` | 허용한 값 또는 필드 존재·타입을 관측함. `[]`는 관측된 빈 목록이다. |
| `null` | 실제 JSON null이 있음. 누락이나 빈 목록과 다르며 소비자가 명시적으로 허용해야 한다. |
| `missing` | 지정한 위치에 키/배열 원소가 없음. |
| `invalid_type` | 경로의 컨테이너나 값이 지원 타입과 맞지 않음. |
| `limit_exceeded` | 목록 128개 또는 문자열 256자 수집 한도를 넘음. 일부만 잘라 저장하지 않는다. ID별 128자 한도 위반은 `invalid_type`이다. |
| `not_observed` | 거부·전송 실패·객체 식별 실패 등으로 관측하지 못함. |
| `redacted` | 실행 비밀값이 선택한 값에 반사되어 전체 해당 fact를 보류함. 목록 일부가 마스킹되어도 전체 목록을 정책 값으로 사용하지 않는다. |

미설정 추가 필드는 행을 만들지 않으며, 요구 시 `extended_field_not_configured`로 보류한다. 선택하지 않은 필드와 응답 본문은 저장하지 않는다. 새 facts도 토큰·비밀번호를 매핑할 용도가 아니며 승인된 권한 속성만 지정해야 한다. 실행기가 아는 인증 비밀값의 문자열·숫자·목록 반사는 보류하지만, 임의의 미지 비밀정보를 자동 분류하는 기능은 아니다.

공유 목록을 관측했다는 사실만으로 **목록의 완전성이나 의도된 허용 정책**을 확정할 수 없다. 응답이 잘리거나 페이지로 나뉘는 대상은 완전성에 관한 별도 근거와 정책 소비자 검사가 필요하다. `fields.content`도 내용의 동등성·민감도·정책 위반을 증명하지 않는다. #148대로 다른 계정의 200 응답을 허용 정책의 근거로 자동 채택하지 않는다.

## 주인과 독자의 요건 지정

```python
decision = assess_reuse(
    saved_scan,
    expected_context=policy_required_historical_context,
    api_key="notes", object_id=9,
    owner_account="writer", reader_account="reader",
    required_by_subject={
        "owner": {
            "record_id": ["integer"], "owner": ["integer"],
            "visibility": ["string"], "facts.shared_with": ["array"],
            "facts.tenant_id": ["string"],
        },
        "reader": {
            "record_id": ["integer"], "owner": ["integer"],
            "facts.tenant_id": ["string"], "fields.content": ["object"],
        },
    },
    required_account_attributes={
        "owner": {"tenant_id": ["string"]},
        "reader": {"tenant_id": ["string"], "groups": ["array"], "role": ["string"]},
    },
    require_roles=False,  # 이 예제는 독자 역할만 위에서 요구한다.
    require_verified_identity=False,  # 운영자 입력을 전제로 한 기술적 호환성 검사에 한함.
    temporal_scope="historical",
)
```

이 예제에서 주인의 공개 범위·공유 목록은 필요하지만 독자 200의 공개 범위는 필요하지 않다. 독자가 403/404를 받았다면 독자 응답에 객체 필드를 만들지 않으며 해당 필수 값 검사를 생략한다. 당시 계정 요건과 주인의 200 근거는 여전히 필요하다. 독자 401/500은 충분한 거부 근거로 취급하지 않는다.

`required_types`는 기존 호출 호환성을 위해 유지하며 주인·독자 양쪽에 적용한다. `required_by_subject`와 동시에 전달하면 거절한다. 두 subject 모두 ID/owner 요건은 있어야 한다. `required_account_attributes`의 role/tenant_id/groups는 필요한 주체만 지정할 수 있다. 기존 `require_roles=True`는 여전히 양쪽 역할을 요구하므로 이를 대체할 때 False를 명시한다.

**이 함수는 정책을 해석하거나 필수 필드를 자동으로 정하지 않는다.** 정책 소비자가 채택 정책의 범위를 확인하고 요건을 생성해야 한다. 값의 존재·타입 확인 뒤 실제 공유 대상 포함 여부·테넌트 일치·허용 역할·예외·확인 상태를 대조하는 일도 정책 판정기의 책임이다. `compatible=true`는 과거 근거를 사용할 기술적 조건을 만족했다는 뜻이며 `verdict=null`이다.

principal/role/tenant/groups는 항상 `operator_config` 또는 `not_recorded`, `verification=unverified`다. assertion 참조가 있어도 승격하지 않는다. 기본 `require_verified_identity=True`는 계속 `identity_not_verified`로 보류한다. 위 예제의 False는 인증 검증을 대체하거나 `signed_in`을 확정하지 않는다. 문맥은 과거 적용 범위를 독립적으로 정해야 하며, 저장 값을 그대로 복사해서 검사를 통과했다고 정책 범위가 검증되는 것은 아니다.

## 버전과 재현

| 형식 | 현재 지원 |
|---|---|
| v1 | 기존 `interpret_response`/`serialize_evidence`/`ApprovedReadRun`과 decoder 유지. 표시 가능하나 재사용 보류. |
| 저장된 v2 | 기존 core/visibility 및 context 1/mapping 1/`json-pointer/2`/`configured/2` 그대로 검증. 옛 fixture 수정 없이 재사용 가능. 추가 fact/presence 요구는 미수집으로 보류. |
| configured v3 | 현재 context 3/mapping 2/`json-pointer/3`/`configured/4`. 쿼리 키만 보존하고 값이 필요한 경우 호환성 확인을 보류. 기존 context 2/`configured/3`도 형식대로 읽음. |

v1 decoder는 v3를 명시적으로 거절한다. #138 고정 커밋 `899d35b16052d9e644c79f084caf22680eeffe62`의 소비자와 테스트 소스를 임시 사본에 읽어 현재 제품과 결합했다. 원래 작업 폴더·측정 결과는 수정하지 않았다. 실제 Worker가 v3를 생산하거나 모델·Akto를 실행했다는 의미는 아니다.

```powershell
Set-Location src
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.product_check --output .runtime/my-v3-check --check-fixture ../docs/research/2026-11-13-policy-contract/runs/product-v2/fixture-v2.json
..\.venv-policy-contract\Scripts\python.exe -B -X utf8 -m policy_contract_lab.check_consumer --ref 899d35b16052d9e644c79f084caf22680eeffe62 --output .runtime/my-v3-consumer-check
```

새 출력 폴더만 허용한다. [v3 fixture](runs/product-v3/fixture-v3.json)는 실제 제품 함수를 호출하지만 응답·시각은 고정 합성값이고 `requests_sent=0`이다. 원래 40건·반례 6쌍·파서 거절 3건·52개 회귀와 v2의 118개/35건 로그를 덮어쓰지 않는다.

| 검증 | 결과·범위 |
|---|---|
| [제품·기존 회귀](runs/product-v3/regression.txt) | 리뷰 전 `bb3eb14` 이력: 135개. 일부 합성 loopback HTTP 사용. 리뷰 후 재검증 결과는 PR 본문에 별도로 기록. |
| [PostgreSQL 승인·저장](runs/product-v3/ops-regression.txt) | 2개. 미리보기의 수집 범위/계정 속성, 실제 GET, 승인 plan 재사용 거절, 추가 필드 저장 및 내용 미저장, 설정 변경 후 기존 결과 보존. 전용 임시 DB 사용. |
| [제품 계약](runs/product-v3/results.json) | 56건 기대 호환/보류 일치, 기존 실험 40건 재실행·반례 후속 6건·파서 3건. 기존 v2 fixture 외부 재읽기 일치. 소켓 생성 차단. 소스별 LF 정규화 SHA-256 포함. |
| [#138 소비자 결합](runs/consumer-899d35b-v3/compatibility.json) | [16개 통과](runs/consumer-899d35b-v3/tests.txt). 고정 커밋의 경로·예산·중단·계획·집계와 v1 경계 검증. |

이 결과는 동일 작성자의 계약·회귀 시험이며 독립적인 탐지 정확도를 측정하지 않았다. 정책→요건 변환, 정책 생성·확인·채택과 새 판정, 실제 신원 검증원은 후속 연결 사항이다. #164의 실행·취소·부분 실패 보존·Worker/Akto 운영 연결·새 저장 구조/이력 화면은 #155와 #138 둘 다 develop 병합 후 진행한다. 팀 승인 전 이 PR은 Draft를 유지한다.

관련: [#148](https://github.com/AP-EYE/workspace/issues/148), [#149](https://github.com/AP-EYE/workspace/pull/149), [#154](https://github.com/AP-EYE/workspace/issues/154), [#155](https://github.com/AP-EYE/workspace/pull/155), [#164](https://github.com/AP-EYE/workspace/issues/164).
