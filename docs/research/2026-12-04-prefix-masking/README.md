# #295 앞 3글자 부분 마스킹

[이슈 #295](https://github.com/AP-EYE/workspace/issues/295)의 최한림 교수님 피드백을 반영했다. 비밀번호류를 전부 `***`로 바꾸던 로깅과, 그 필드를 제외하던 세션 요약을 함께 수정했다.

게이트웨이와 Elasticsearch에는 앞 3글자를 남긴 값을 저장한다. 2차 분석용 요약은 기본으로 이 값을 제외한다. 부분 마스킹이 모델 설명에 미치는 영향을 비교하는 실험에서만 `AP_EYE_STAGE2_PREFIX_PREVIEWS=1`로 전달을 켠다.

## 적용 범위와 규칙

필드 이름을 소문자로 바꾸고 `-`, `_`를 제거했을 때 `password`, `passwd`, `pwd`, `secret`으로 끝나면 대상이다. JSON 중첩 객체·배열, 폼 본문, URL 쿼리, 요청·응답의 해당 헤더에 적용한다. `data`처럼 다른 이름에 숨은 민감값을 찾아내는 탐지 기능은 이 변경의 범위에 포함하지 않는다.

| 입력 | 결과 | 해석 |
| --- | --- | --- |
| `abcdef12`, `abcdefghijklmnop` | `abc***` | 길이와 무관하게 앞 3글자 뒤에 고정 `***`를 붙인다 |
| `xyzdef12` | `xyz***` | 앞부분이 다른 값을 구별할 수 있다 |
| `abcother` | `abc***` | 첫 예시와 원래 값이 달라도 같은 결과가 된다 |
| `a`, `ab`, `abc` | `***` | 3글자 이하도 고정 마스킹 문자열을 쓴다 |
| 빈 문자열 | 빈 문자열 | 빈 값과 미수집을 구분한다 |
| `가나다라마` | `가나다***` | Unicode 코드 포인트 기준 |
| `😀😃😄tail` | `😀😃😄***` | UTF-16 코드 유닛 때문에 이모지가 잘리지 않는다 |
| 숫자·불리언·null·객체 값 | `***` | 비문자열 민감값은 부분 공개하지 않는다 |
| 짝이 없는 UTF-16 surrogate 또는 대체 문자 U+FFFD를 포함한 문자열 | `***` | 손상된 유니코드를 부분 공개하지 않고 UTF-8 직렬화 실패를 막는다 |
| 과거 로그의 `***` | `***` | 이미 가린 앞부분을 복원하지 않는다 |
| 과거 로그의 `abc*****` | `abc***` | Python 수집·실험 요약에서 예전 미리보기를 고정 표식으로 다시 가린다 |

인증 토큰·API 키·세션·쿠키는 기존 HMAC 연결 방식을 유지한다. HMAC 키가 없으면 토큰류는 `***`가 되고 비밀번호류의 부분 마스킹은 계속 적용된다. 쿠키는 이름이 `secret`이어도 쿠키 값 전체의 지문을 쓴다.

## 전달 경로

1. 일반 게이트웨이 `log.js`는 파일에 기록하기 전에 부분 마스킹한다. 폼·쿼리 앞부분에 `&`, `+`, `=` 등이 있으면 다시 인코딩해 파라미터 구조를 보존한다.
2. 통합 서비스의 `evidence.js`는 `AP_EYE_PREFIX_PREVIEWS=1`일 때 선택한 비밀번호류만 `request.masked`, `response.masked`로 로그에 추가한다. `docker-compose.service.yml`에서 로그용으로 활성화했다.
3. Filebeat는 두 미리보기 맵을 `flattened`로 저장한다. `session.to_record` → `gateway.to_event`에서 경로·필드 이름을 검증하고 다시 부분 마스킹한다.
4. 실험 설정이 켜진 세션 요약의 `req.masked`, `resp.masked`에만 JSON Pointer 경로와 마스킹 결과를 넣는다. 예: `/body/items/0/secret`, `/query/0/password`, `/headers/x-password`. 사용자·객체 식별용 `fields`와 분리한다.
5. 일반 2차 분석과 MCP `read_session`은 같은 실험 설정을 적용한다. 설정을 끈 뒤 예전에 준비한 분석 작업을 실행해도 최종 Ollama HTTP 요청에서는 미리보기를 걸러낸다.

## 실험 설정

통합 서비스는 기본값 `AP_EYE_STAGE2_PREFIX_PREVIEWS=0`으로 시작한다. 실험에서만 PowerShell에 `$env:AP_EYE_STAGE2_PREFIX_PREVIEWS = '1'`을 설정하고 저장소 루트에서 `python scripts/service.py up`을 실행한다. 실험 후 값을 `'0'`으로 바꾸고 `up`을 다시 실행하면 설정이 반영된 컨테이너가 시작된다. `restart`는 기존 컨테이너 환경을 재사용한다. 로컬 2차 분석 CLI도 같은 환경변수를 읽는다.

요청·응답별 최대 8개, 탐색 깊이 8, 경로 길이 256, 기존 세션 요약 32 KiB 예산을 적용한다. 필드·깊이·경로 상한에 걸리면 `masked_truncated`, 예산 때문에 미리보기를 제거하면 `masked_omitted`를 남긴다. 반복 요청을 축약할 때도 미리보기의 변화 여부를 비교한다. 입력 예산에 맞춰 이벤트가 생략되는 기존 동작은 `omitted`로 알린다.

모델 지침에는 같은 미리보기가 같은 비밀번호·사용자·접근 권한을 증명하지 않는다는 제한을 추가했다. 앞부분이 다르면 관측한 문자열이 다르다는 정보를 얻지만, 같으면 나머지 값이 같다고 판단할 수 없다. 별표 수는 고정하므로 마스킹 문자열에 원래 길이를 표시하지 않는다. 4글자 값은 앞 3글자가 공개된다. 로그의 본문 바이트 수·Content-Length는 트래픽 측정용으로 별도 기록한다.

## 초기 실험의 실제 저장본과 전후 입력 확인

기준 커밋: `02fecd97fd15048a4c01cce16ced8a617b953e70`. 전후 모두 같은 합성 로그인 → 자기 객체 조회 → 다른 객체 조회 3건을 사용했다. 세 변형이 ES에서 서로 섞이지 않도록 테스트용 HMAC 키만 각각 달리했다.

아래 초기 실험과 `evidence/` 파일은 별표 수를 고정하기 전에 기록한 결과다. 현재 구현은 위 표의 고정 `***` 규칙을 따른다.

| 경로 | 게이트웨이/ES 비밀번호 | 2차 세션 요약 | 실제 저장 확인 |
| --- | --- | --- | --- |
| 변경 전 `log.js` + 변경 전 요약 | `***` | 비밀번호 필드 없음 | 3건 |
| 변경 후 `log.js` + 변경 후 요약 | `abc*****`, `xyz*****` | 경로별 미리보기 유지 | 3건 |
| 변경 후 통합 서비스 `evidence.js` | 별도 `masked`에 부분 마스킹 | 경로별 미리보기 유지 | 3건 |

nginx `1.31.5-alpine`, Filebeat `9.5.6`, Elasticsearch `9.5.6`를 실제 실행했다. 게이트웨이 로그·ES `_source`·세션 요약에 합성 비밀번호와 토큰 원문이 없고, 쿼리·요청 헤더·응답 헤더·중첩 배열의 부분 마스킹이 남는지 단언했다. 기존 실행 서비스에는 테스트 트래픽을 보내지 않았다.

증거: [전달 결과](evidence/transport.json), [변경 전 저장본](evidence/before-stored.json), [변경 후 저장본](evidence/after-stored.json), [통합 서비스 저장본](evidence/evidence-stored.json), [변경 전 입력](evidence/before-input.json), [변경 후 입력](evidence/after-input.json), [통합 서비스 입력](evidence/evidence-input.json).

## 테스트

- 수집·세션·2차 입력·요청 증거·ML 피처·소유권·통합 서비스 회귀를 함께 실행: 317개 중 310개 통과, Docker/DB 실행 조건이 없는 7개 건너뜀.
- 이후 추가한 대소문자·별칭·중첩 JSON Pointer 검사 1개 통과. 총 고유 회귀 318개 중 311개 통과, 7개 건너뜀.
- 실제 njs 함수 검사 8개 통과: 한글·이모지·짧은 값·빈 값, 본문 처리, 토큰·쿠키 연결.
- Node 기반 전송 검사는 실제 `log.js`/`evidence.js`와 실제 Ollama HTTP 커넥터를 사용하되 ES와 응답 모델은 테스트 대역이다. 위 실제 nginx·Filebeat·ES 실행과 아래 로컬 모델 실행을 구분한다.
- `.github/workflows/ci.yml`에 새 부분 마스킹 회귀를 포함했다.

## 초기 실험의 같은 모델·프롬프트 비교

`qwen3:1.7b` (digest `8f68893c685c3ddff2aa3fffce2aa60a30bb2da65ca488b61fff134a4d1730e7`), temperature 0, 최대 출력 2048, context 8192로 비교했다. 네 번의 최종 판정 호출에서 시스템 프롬프트 SHA-256은 모두 `ee8f468ea1a0a2c4ba3439b605172c38ed53de5f6ffd270db584af416dc2f30b`였다. 모델 실행기가 실제 전송한 HTTP 요청을 기록하고 `messages[1].content.input.session`이 준비한 요약과 같은지 단언했다.

| 입력 | 모델 응답·형식 검증 | 최종 판정 | 권한 근거 | 실제 HTTP 입력 |
| --- | --- | --- | --- | --- |
| 변경 전 | 정상 완료, 131.5초 | 보류 | unknown | 비밀번호 미리보기 없음 |
| 변경 후 일반 로그 | 정상 완료, 73.6초 | 보류 | unknown | `abc*****`, `xyz*****` 등 유지 |
| 변경 후 통합 서비스 | 정상 완료, 58.7초 | 보류 | unknown | 같은 미리보기 유지 |
| 통합 서비스 + 실제 MCP 추가 조회 | 정상 완료, 최종 판정 79.8초 | 보류 | unknown | 직접 준비한 입력과 동일 |

MCP는 모델이 `read_session({})`을 실제 선택한 뒤 로컬 stdio 서버를 실행했다. ES 검색 7회로 이벤트 3건을 읽었고, 추가 조회 전체는 6.573초였다. 조회 결과로 다시 만든 입력이 직접 준비한 통합 서비스 입력과 같은지 확인했다. 시간은 해당 실행의 관측치이며 캐시 등의 차이가 있으므로 성능 개선 수치로 해석하지 않는다.

처음에는 기본 CPU 스레드 수에서 300초 타임아웃이 발생했다([실패 기록](evidence/initial-timeout.json)). 비교 실행기에서만 모든 변형에 `options.num_thread=4`를 동일하게 지정한 뒤 정상 완료했다. 이 옵션은 [Ollama 공식 API](https://github.com/ollama/ollama/blob/main/docs/api.md)의 런타임 설정을 사용했다. 운영 모델 설정은 바꾸지 않았다.

**입력 전달 성공과 판정 품질을 구분한다.** 변경 전후 모두 권한 근거가 없어 최종 판정은 보류였다. 모델이 부분 마스킹을 판정 근거에 명시적으로 활용했다는 증거는 없으며, 정확도 개선을 주장하지 않는다. 변경 후 설명에는 실제 이벤트가 3건인데 `seq 5`를 언급하는 오류가 있었다. 다른 응답에서도 입력에 없는 `from` 연결을 언급하거나 흐름 관측만으로 권한을 허용한다고 설명했다. 형식 검증이 통과해도 이런 설명 오류가 없어지는 것은 아니다. 이번 변경은 부분 마스킹만으로 사용자·권한·접근을 확정하는 참조를 추가하지 않았다.

1차 판정은 기존 `test_stage2_connector.FIRST` 호출용 fixture를 사용했다. 거기에 든 `distinct_ids=20`은 이 합성 세션 3건을 실제 1차 분석해 얻은 값이 아니다. 따라서 이번 비교는 마스킹 전달 경로와 제한된 모델 응답 관찰이며, 1차 모델·BOLA 탐지 정확도·실사용 데이터셋 평가가 아니다.

증거: [전체 비교](evidence/model-comparison.json), [변경 전 HTTP 요청·응답](evidence/before-model.json), [변경 후 HTTP 요청·응답](evidence/after-model.json), [통합 서비스 HTTP 요청·응답](evidence/evidence-model.json), [모델의 실제 도구 선택·MCP 결과·최종 요청](evidence/mcp-model.json).

## 재현

프로젝트 Python 의존성과 Node, Docker, 로컬에 내려받은 `qwen3:1.7b` 모델 볼륨이 필요하다. 아래는 `src/`에서 실행한다. 다른 작업이 쓰는 네트워크와 겹치면 `setup --subnet`으로 바꾼다. `--model-volume`은 기존 모델 볼륨을 읽기 전용으로 마운트하며 다운로드하지 않는다.

```powershell
python -m unittest ap_eye.tests.test_prefix_masking ap_eye.tests.test_session_summary ap_eye.tests.test_stage2_session
python -m ap_eye.tests.run_prefix_masking_e2e setup --model-volume ap-eye-service_ollama_data
docker compose -f .runtime/295-prefix/compose.json up -d
python -m ap_eye.tests.run_prefix_masking_e2e collect
```

`collect`는 실험과 기본값의 입력을 모두 검증하고 `.runtime/295-prefix/evidence`에 보존한다. 실제 stdio MCP를 통해 ES를 조회하는 검사도 포함하며 도구 선택 응답만 테스트에서 고정한다.

모델 단계는 테스트 Ollama와 같은 네트워크 공간에서 실험 설정을 켜고 실행한다. `<src 절대경로>`와 `<evidence 절대경로>`는 이 체크아웃과 `collect` 결과 폴더를 가리켜야 한다. `ap-eye-service-ops`는 프로젝트 의존성을 설치한 로컬 이미지다.

```powershell
docker run --rm --user 0 --network container:ap-eye-295-prefix-ollama-1 `
  -v <src 절대경로>:/app:ro -v <evidence 절대경로>:/results -w /app `
  -e ES_HOST=http://es:9200 -e ES_PASSWORD=synthetic -e AP_EYE_STAGE2_PREFIX_PREVIEWS=1 `
  ap-eye-service-ops python -m ap_eye.tests.run_prefix_masking_e2e model --output /results --num-threads 4
docker compose -f .runtime/295-prefix/compose.json down
```

ES 데이터와 Filebeat 레지스트리는 테스트 전용 tmpfs에만 저장한다. 재실행은 이 프로젝트를 종료한 뒤 새로 시작해 세션이 누적되지 않게 한다. `evidence/`의 합성 로그·요약·모델 요청/응답은 비교 증거로 남긴다.
