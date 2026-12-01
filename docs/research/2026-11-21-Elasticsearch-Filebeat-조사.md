# Elasticsearch·Filebeat 조사: 공통 로그 포맷을 어떻게 만들까

- 작성: 2026-11-21. 근거: 11/20 교수 피드백 3·4 ([피드백](../../review/2026-11-20-최한림.md))
- 읽는 사람: ES와 Filebeat를 처음 보는 팀원. 용어부터 설명한다.
- 상태: 문서 조사만 했다. 직접 띄워서 확인하지 않은 항목은 "확인 필요"로 표시했다.

> 2026-11-27 범위 변경: 사용자 지시로 ES MCP와 IP 평판 조회를 데모 필수 범위에 포함했어요. 이 문서의 기술 조사·지원 상태는 11/21 기준이며, MCP 구현을 선택할 때 현재 조건을 다시 확인해요. [ES MCP 필수 작업 #256](https://github.com/AP-EYE/workspace/issues/256)

## 결론 먼저

1. **공통 포맷은 이미 우리 게이트웨이가 만든다.** AP-EYE 게이트웨이(nginx + njs, `src/ap_eye/gateway/log.js`)는 앱 앞에서 요청·응답 한 쌍을 JSON 한 줄로 남긴다. 그래서 앱이 Node든 Flask든 로그 모양이 같다.
2. **Filebeat 모듈은 우리 목적에 맞지 않는다.** nginx 모듈 같은 모듈은 표준 접근 로그를 파싱한다. 표준 접근 로그에는 응답 본문과 헤더가 없다. 교수님이 요구한 "응답까지 남기기"는 모듈로 안 된다.
3. **Filebeat는 게이트웨이 JSON 로그를 그대로 읽어 ES로 보낸다.** `filestream` 입력 + `ndjson` 파서면 된다. 필드 이름은 Filebeat에서 ECS 이름으로 바꾼다.
4. **현재 세션 조회는 Python에서 ES 검색 API를 직접 호출한다.** 11/27부터는 ES MCP도 데모 필수 항목이다. 직접 검색 동작과 MCP 도구 호출 동작을 별도로 확인한다.

## 1. 기본 개념 (처음 보는 사람용)

| 이름 | 한 줄 설명 | 우리 프로젝트에서 |
|---|---|---|
| Elasticsearch(ES) | JSON 문서를 저장하고 빠르게 검색하는 DB | 게이트웨이 로그 저장소 |
| 문서(document) | ES에 저장되는 JSON 하나 | 요청·응답 한 쌍 = 문서 하나 |
| 인덱스 / 데이터 스트림 | 문서를 담는 통. 데이터 스트림은 로그처럼 시간순으로 계속 쌓이는 데이터용 인덱스 묶음 | Filebeat 기본값이 데이터 스트림 |
| 매핑(mapping) | 필드마다 타입(keyword, long, ip, date 등)을 정한 것 | 필드가 너무 많아지지 않게 주의(4절) |
| Kibana | ES 화면. 검색(Discover), 대시보드 | 로그 눈으로 확인용 |
| Filebeat | 로그 파일 끝을 계속 읽어서 ES로 보내는 수집기 | 게이트웨이 `access.log` 수집 |
| 입력(input) | Filebeat가 어디서 읽을지. 파일이면 `filestream` | `filestream` + `ndjson` |
| 프로세서(processor) | Filebeat가 보내기 전에 필드를 고치는 단계 | 필드 이름을 ECS로 바꾸기 |
| 인제스트 파이프라인 | ES가 받은 뒤 문서를 고치는 단계 | 모듈이 내부적으로 씀. 우리는 안 써도 됨 |
| 모듈(module) | 유명 소프트웨어 로그용 입력+파싱 설정 묶음 | 쓰지 않음(2절) |
| ECS | Elastic Common Schema. 필드 이름 표준(`http.request.method` 등) | 표준이 있는 필드는 ECS 이름 사용 |

흐름: `앱 ← 게이트웨이(nginx) → access.log(JSON 한 줄씩) → Filebeat → Elasticsearch → Kibana / 1차 선별 / 2차 LLM`

## 2. Filebeat 모듈로 하면 왜 안 되나

- nginx 모듈은 ES 인제스트 파이프라인으로 로그 줄을 파싱한다 ([Nginx module](https://www.elastic.co/docs/reference/beats/filebeat/filebeat-module-nginx)).
- 뽑히는 필드는 접근 로그에 있는 것뿐이다: IP, URL, 상태 코드, 보낸 바이트 수, User-Agent, 지역 정보 ([Nginx fields](https://www.elastic.co/docs/reference/beats/filebeat/exported-fields-nginx)).
- 응답 본문, 요청·응답 헤더, 인증 토큰은 접근 로그에 없다. 그래서 BOLA 판단(응답에 남의 객체가 나왔는지)과 세션 묶기(토큰·세션 ID)를 할 수 없다.
- 앱마다 웹 서버가 달라 모듈도 달라진다(nginx, Apache, IIS...). Node.js Express나 Flask 개발 서버는 모듈 자체가 없다.

반면 게이트웨이는 앱 앞에 붙는 리버스 프록시라서 앱 종류와 상관없이 같은 로그를 남긴다. 이미 하고 있는 일:

| 게이트웨이가 남기는 것 | 비고 |
|---|---|
| 시각, 요청 ID(`$request_id`), 메서드, 호스트, 경로, 쿼리 | 쿼리의 비밀 값은 가림 |
| 상태 코드, 업스트림 상태, 처리 시간 | |
| 요청 헤더·본문, 응답 헤더·본문 | JSON·폼만, 64KiB까지. 토큰·세션·쿠키는 HMAC 지문, 비밀번호는 `***` |
| 요청자 IP·UA | 원문 대신 지문과 종류 |

따라서 교수님이 말한 "서로 다른 웹 서버 로그를 공통 포맷으로"는 **게이트웨이를 각 앱 앞에 하나씩 붙이는 것**으로 푼다. 모듈은 게이트웨이를 붙일 수 없는 환경에서의 대안으로 남긴다.

## 3. Filebeat 설정 모양

아래는 공식 문서 기준 예시다. 실제 설정은 JSON 필드를 `target: "gw"` 아래에 두고, Docker Compose의 `ES_HOST` 기본값인 `http://host.docker.internal:9200`을 사용한다. [filebeat.yml](../../src/ap_eye/gateway/filebeat/filebeat.yml) · [docker-compose.yml](../../src/docker-compose.yml)

```yaml
filebeat.inputs:
  - type: filestream
    id: ap-eye-gateway            # filestream은 입력마다 고유 id가 필요
    paths:
      - /var/log/ap_eye/access.log
    parsers:
      - ndjson:
          target: ""              # JSON 키를 문서 최상위에 둔다
          add_error_key: true     # 깨진 줄은 error.message로 표시

processors:
  - rename:
      fields:
        - {from: "method", to: "http.request.method"}
        - {from: "status", to: "http.response.status_code"}
        # ... 4절 표대로
      ignore_missing: true

output.elasticsearch:
  hosts: ["https://localhost:9200"]
  # 인증 정보는 환경 변수로. 파일에 쓰지 않는다
```

- `filestream`, `ndjson`의 `target`, `add_error_key`: [filestream input](https://www.elastic.co/docs/reference/beats/filebeat/filebeat-input-filestream)
- 옛 `log` 입력과 `json` 옵션은 `filestream`과 `ndjson`으로 바뀌었다: [Migrate to filestream](https://www.elastic.co/docs/reference/beats/filebeat/migrate-to-filestream)
- 프로세서: [Filter and enhance data with processors](https://www.elastic.co/docs/reference/beats/filebeat/filtering-enhancing-data)

## 4. 공통 포맷: 게이트웨이 필드 → ES 필드

원칙:

- ECS에 같은 뜻의 필드가 있으면 ECS 이름을 쓴다.
- 없으면 `ap_eye.` 아래에 둔다.
- 게이트웨이 `log.js`는 고치지 않는다. 기존 수집기(`collector/gateway.py`)가 지금 이름으로 읽고 있어서다. 이름 변경은 Filebeat에서만 한다.

| 게이트웨이 필드 | ES 필드 | 근거·메모 |
|---|---|---|
| `time` | `@timestamp` | `timestamp` 프로세서가 `gw.time`을 읽어 `@timestamp`에 넣고, `drop_fields`가 `gw`와 함께 `gw.time`을 제거한다. |
| `request_id` | `http.request.id` | ECS가 "X-Request-ID 같은 헤더의 요청 ID"로 정의. 11/20 회의 때 `event.id`로 적었던 것을 이걸로 바꾼다 |
| `method` | `http.request.method` | ECS |
| `host` | `url.domain` | ECS |
| `path` | `url.path` | ECS |
| `query` | `url.query` | ECS. 가린 값 그대로 |
| `status` | `http.response.status_code` | ECS |
| `request.body.bytes` | `http.request.body.bytes` | ECS |
| `response.body.bytes` | `http.response.body.bytes` | ECS |
| `duration_ms` | `ap_eye.duration_ms` | ECS `event.duration`은 나노초라 단위가 다름. 그대로 둔다 |
| `upstream_status` | `ap_eye.upstream_status` | |
| `client`(IP·UA 지문과 종류) | `ap_eye.client.*` | ECS `source.ip`는 ip 타입이라 지문을 넣을 수 없음 |
| `request.headers`, `response.headers` | `ap_eye.request.headers`, `ap_eye.response.headers` | 아래 "필드 폭발" 참고 |
| `request.body`, `response.body` 내용 | `ap_eye.request.body`, `ap_eye.response.body` | ECS `http.response.body.content`는 문자열 필드라 JSON 구조를 잃음 |
| (새로 계산) 세션 키 | `ap_eye.session.key`, `ap_eye.session.key_type` | 5절 |

ECS 근거: [HTTP fields](https://www.elastic.co/docs/reference/ecs/ecs-http).

**필드 폭발 주의.** 응답 본문 JSON을 그대로 넣으면 앱마다 키가 달라 필드가 계속 늘어난다. Filebeat 템플릿의 필드 상한은 12500이고(`index.mapping.total_fields.limit`), ECS 기본 필드만으로 이미 약 7600개를 쓴다. 본문·헤더를 `flattened`로 매핑해 필드 하나로 묶었다. 실험 결과는 8절 "5번 결과".

## 5. 세션 키 (교수님 칠판 내용)

우선순위는 11/20 회의 결정대로 세션 ID → 토큰 → Device·User ID → IP다. 게이트웨이 로그에서 쓸 수 있는 값:

| 우선순위 | 키 | 게이트웨이 로그에 있나 |
|---|---|---|
| 1 | 세션 ID | `cookie` 헤더 지문으로 있음. 단, 쿠키 문자열 전체의 지문이라 다른 쿠키가 바뀌면 지문도 바뀜(확인 필요) |
| 2 | 토큰 | `authorization` 헤더 지문으로 있음 |
| 3 | Device·User ID | 앱마다 위치가 다름(본문, 경로, 커스텀 헤더). 앱별 조사 필요 |
| 4 | IP | `ap_eye.client`의 IP 지문 |

- 기존 수집기도 이미 `authorization` 지문, 없으면 `cookie` 지문을 요청자(actor)로 쓴다.
- 세션 키를 어디서 계산할지(Filebeat 스크립트 프로세서, ES 인제스트 파이프라인, Python 조회 시점)는 다음 태스크에서 정한다.

## 6. ES 설치 방법

| 방법 | 장점 | 단점 |
|---|---|---|
| `start-local` 스크립트(`curl -fsSL https://elastic.co/start-local \| sh`) | 한 줄로 ES+Kibana, 비밀번호·API 키 자동 생성 | 개발·시험용. Windows는 WSL에서 실행 |
| docker compose 직접 작성 | 게이트웨이·Filebeat와 한 compose로 묶기 쉬움 | 인증서·비밀번호 설정을 직접 해야 함 |

- 출처: [Local development quickstart](https://www.elastic.co/docs/deploy-manage/deploy/self-managed/local-development-installation-quickstart), [elastic/start-local](https://github.com/elastic/start-local), [Elastic Stack + Docker Compose 블로그](https://www.elastic.co/blog/getting-started-with-the-elastic-stack-and-docker-compose)
- 버전: Beats 최신은 9.5.6(2026-11-02) ([endoflife.date](https://endoflife.date/beats)). ES·Kibana·Filebeat는 같은 버전으로 맞춘다.
- 첫 시험은 `start-local`로 ES를 띄우고, Filebeat만 게이트웨이 compose에 붙이는 순서를 권한다.

**실행 결과 (2026-11-21):**
- Docker Desktop 환경에서는 WSL 대신 Git Bash로 `start-local`이 그대로 돌았다. 우리 WSL 배포판에는 Docker Desktop 연동이 꺼져 있었다.
- 설치 폴더는 `D:\SJH_Data\Projects\elastic-start-local`(레포 밖). 비밀번호와 API 키는 그 폴더의 `.env`에 있다. 레포에 올리지 않는다.
- ES 9.5.6, Kibana 9.5.6. ES는 `http://localhost:9200`, Kibana는 `http://localhost:5601`, 계정은 `elastic`.
- 라이선스는 **30일 trial이고 2026-12-20에 만료된다.** 최종 발표 바로 전날이다. 만료되면 무료(Basic) 기능만 남는다. 유료 기능에 기대지 말고, 발표 전에 Basic으로 동작하는지 확인한다.

## 7. 2차 LLM이 ES를 조회하는 방법

| 방법 | 상태 |
|---|---|
| `elastic/mcp-server-elasticsearch` | 지원 중단. 보안 패치만 받음. Agent Builder MCP로 대체됨 ([저장소](https://github.com/elastic/mcp-server-elasticsearch)) |
| Agent Builder MCP(`{KIBANA_URL}/api/agent_builder/mcp`) | 9.3 이상. "해당 구독이 필요"하다고 명시돼 있고, 어느 등급인지는 확인하지 못함 ([MCP server](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/mcp-server), [Agent Builder](https://www.elastic.co/docs/explore-analyze/ai-features/elastic-agent-builder)) |
| Python에서 ES 검색 API 직접 호출 | 추가 구성 없음. 우리 2차는 로컬 Ollama라 MCP 클라이언트도 따로 필요 없음 |

초기 데모에서는 Python 직접 조회로 세션 로그를 모아 2차에 넘기는 경로를 먼저 구현했다. 11/27 사용자 지시로 ES MCP도 데모 필수 범위에 포함됐으며, 직접 검색만 되는 상태는 MCP 연동 완료로 보지 않는다.

## 8. 직접 띄워서 확인할 것 (다음 태스크)

1. `start-local`로 ES·Kibana 실행, 로그인 확인
2. 게이트웨이 `access.log` 한 줄을 Filebeat `output.console`로 먼저 출력해 필드 확인
3. ES로 보내고 Kibana Discover에서 문서 보기
4. `@timestamp`가 게이트웨이 `time`으로 들어갔는지
5. 본문·헤더 `flattened` 매핑, 필드 수 확인
6. 쿠키 지문이 세션 키로 쓸 만한지(같은 세션에서 지문이 유지되는지)

### 2번 결과 (2026-11-21)

방법: `src/docker-compose.yml`의 게이트웨이와 시험 API를 띄우고 요청 7건을 보냈다. 그 `access.log`를 Filebeat 9.5.6 컨테이너가 `filestream` + `ndjson`으로 읽어 콘솔에 출력하게 했다. 설정은 `src/ap_eye/gateway/filebeat/filebeat.console.yml`이다.

| 확인 | 결과 |
|---|---|
| 읽은 줄 | 7줄 중 7건 출력, 파싱 오류 없음 |
| 응답 본문 | `response.body.content`에 `{"id": 2, "owner": "bob", ...}`가 구조 그대로 들어감 |
| `@timestamp` | **Filebeat가 읽은 시각**(16:42:32)이고 게이트웨이 시각 `time`(16:41:47)이 아님. `timestamp` 프로세서가 필요하다 |
| `host` | 게이트웨이의 `host` 문자열이 사라지고 Filebeat가 넣는 `host.name`(Filebeat 컨테이너 이름)만 남음. 이름 충돌이다. `url.domain`으로 옮겨야 한다 |
| `client.ip` | 게이트웨이 지문(`hmac:...`)이 ECS `client.ip` 자리에 들어감. ECS에서 `client.ip`는 ip 타입이라 ES 색인 때 실패할 수 있다. `ap_eye.client`로 옮겨야 한다 |
| 요청 ID | `request_id`는 nginx가 새로 만든 값이다. 클라이언트가 보낸 `X-Request-ID`(`t-2`)는 `request.headers.x-request-id`에만 남는다. ARTEX 정답 매칭에는 이 헤더 값을 써야 한다 |

결론: 공통 포맷 자체는 문제없이 읽힌다. ES로 보내기 전에 `@timestamp`, `host`, `client` 세 군데는 반드시 고쳐야 한다.

### 3·4번 결과 (2026-11-21)

설정: `src/ap_eye/gateway/filebeat/filebeat.yml`. 게이트웨이 JSON을 `gw` 아래로 읽고, 4절 표대로 옮긴다. 최상위로 바로 풀면 `host`가 Filebeat 값과 부딪히기 때문이다.

| 확인 | 결과 |
|---|---|
| ES 저장 | 데이터 스트림 `filebeat-9.5.6`에 67건, 색인 오류 없음 |
| `@timestamp` | 게이트웨이 요청 시각과 같음 |
| ECS 필드 | `http.request.id`, `http.request.method`, `http.response.status_code`, `http.*.body.bytes`, `url.domain`, `url.path`, `url.query` 들어감 |
| ap_eye 필드 | `ap_eye.client.*`, `ap_eye.request.*`, `ap_eye.response.*`, `ap_eye.duration_ms` |
| Kibana | data view "AP-EYE 게이트웨이 로그"(`filebeat-*`, 시간 필드 `@timestamp`)로 Discover에서 확인 |

**실시간 수집 지연: 15~30초.** 처음에는 요청 60건을 보내고 10초 뒤에 세어서 "멈췄다"고 잘못 판단했다. 다시 재 보니 요청 10건이 15초까지 0건, 30초에 10건 모두 들어왔다. Filebeat는 파일 변화를 주기적으로 확인하고 모아서 보내기 때문에 생기는 지연이다(정확한 기본 주기는 확인 필요). 탐지가 5분 구간 단위라서 이 정도 지연은 문제없다.

**팀원 실행 방법:** `src/docker-compose.yml`에 `filebeat` 서비스를 `elastic` 프로필로 넣었다. 기본 `up`에는 뜨지 않는다.

```sh
# ES는 start-local로 먼저 띄운다. ES_PASSWORD는 elastic-start-local/.env의 ES_LOCAL_PASSWORD
ES_PASSWORD=... docker compose --profile elastic up -d --wait gateway test-api filebeat
```

### 5번 결과 (2026-11-21)

방법: 게이트웨이로 POST 요청을 보내 요청 본문을 바꿔 가며 넣고, `X-Request-ID`로 ES에 들어왔는지 셌다. 고치기 전과 후를 같은 요청으로 비교했다.

| 보낸 본문 | 고치기 전 | 고친 뒤 |
|---|---|---|
| 키 200개짜리 본문 30건(새 키 6000개) | 24건만 들어옴. 필드 수 7594에서 12400까지 늘다가 상한 12500에 걸려 6건 버려짐 | 30건, 필드 수 7583 그대로 |
| `{"amount": 1}` 다음 `{"amount": "abc"}` | 앞 요청 때문에 `amount`가 숫자 필드로 정해져 뒤 요청은 버려짐 | 둘 다 들어옴 |
| `5`, `"ok"`(객체가 아닌 본문) | 버려짐 | 들어옴, `content._value` 아래 |
| `[1, 2, 3]`, `[{"id": 1}, {"id": "b"}]` | 객체 배열만 들어옴 | 둘 다 들어옴, `content._value` 아래 |
| 4만 자짜리 문자열 값 | 들어옴 | 처음엔 버려짐(값 하나 32KB 상한), `ignore_above`를 넣고 들어옴 |

중요한 점: **버려진 로그는 ES에 아무 흔적이 없다.** Filebeat 로그에 `Failed to index 8 events in last 10s: events were dropped!` 한 줄이 남고, 이유는 Filebeat 컨테이너 안 `logs/filebeat-events-data-*.ndjson`에만 있다. 탐지 쪽에서는 요청이 아예 없었던 것처럼 보이므로 막아야 한다.

이유 원문(이벤트 로그):

- `Limit of total fields [12500] has been exceeded while adding new fields [104]`
- `failed to parse field [ap_eye.request.body.content.amount] of type [long] ... Preview of field's value: 'abc'`
- `object mapping for [ap_eye.request.body.content] tried to parse field [content] as object, but found a concrete value`
- (flattened 적용 후) `Flattened field [ap_eye.request.body.content] contains one immense field whose keyed encoding is longer than the allowed max length of 32766 bytes`

고친 내용(`filebeat.yml`):

1. 헤더 2개와 본문 `content` 2개를 `setup.template.append_fields`로 `flattened` 타입으로 둔다. 키가 몇 개든 필드 하나로 친다. 값은 모두 문자열(keyword)로 저장된다.
2. `setup.template.settings`에 `index.mapping.ignore_above: 1024`. `append_fields`에 `ignore_above`를 적어도 템플릿에 실리지 않아서(`filebeat export template`으로 확인) 인덱스 설정으로 넣었다. 1024자 넘는 값은 검색만 안 되고 `_source` 원문에는 남는다.
3. `script` 프로세서로 객체가 아닌 본문(숫자, 문자열, 배열)을 `{"_value": 원래 값}`으로 감싼다.
4. 이미 올라간 템플릿을 바꾸도록 `setup.template.overwrite: true`. 매핑은 새 인덱스부터 적용되므로 기존 데이터 스트림은 지우거나 롤오버해야 한다.

고친 뒤에도 되는지 확인한 것:

| 확인 | 결과 |
|---|---|
| `ap_eye.request.headers.x-request-id`로 term 검색 | 1건 찾음. 정답 매칭 방법 그대로 쓸 수 있다 |
| `ap_eye.response.body.content.owner`로 term 검색, terms 집계 | 둘 다 된다. 세션별 owner 모으기에 쓸 수 있다 |
| Filebeat 색인 실패 로그 | 0건 |

알아둘 제약: flattened 안의 값은 전부 문자열이라 숫자 범위 검색(`id > 10`)이나 숫자 정렬이 안 된다. 같은 값인지 비교하는 BOLA 판정에는 지장이 없다. 깊이 20단계 넘는 JSON은 거부된다(ES 기본값 `depth_limit`).

### 6번 결과 (2026-11-21)

방법: 게이트웨이로 쿠키·토큰만 바꿔 요청을 보내고, ES에 남은 지문을 `X-Request-ID`로 꺼내 비교했다. 게이트웨이는 `Cookie` 헤더 문자열 **전체**를 HMAC 지문 하나로 바꾼다(`log.js` `headers()`).

| 보낸 값 | 지문 | 판단 |
|---|---|---|
| `sid=AAA` 3번 | 3번 모두 `a953...` | 같은 쿠키면 유지된다 |
| `sid=AAA; _ga=1` / `sid=AAA; _ga=2` | `73ee...` / `2c5b...` | 세션 쿠키가 같아도 **다른 쿠키 하나만 바뀌면 지문이 달라진다** |
| `sid=AAA; theme=dark` / `theme=dark; sid=AAA` | `7752...` / `b589...` | 쿠키 순서만 바뀌어도 달라진다 |
| `sid=AAA;theme=dark`(공백 없음) | `2040...` | 공백만 달라도 달라진다 |
| `Bearer demo-alice` 2번 / `Bearer demo-bob` | `93d6...` 2번 / `ce70...` | 토큰 지문은 같은 토큰이면 유지, 사용자별로 갈린다 |
| IP 지문 | alice·bob 요청 모두 `e829...` | 같은 PC·NAT 뒤 사용자를 못 나눈다. 세션 키로 못 쓴다 |

결론:

1. **`Authorization` 토큰 지문은 세션 키로 쓸 수 있다.** 토큰을 새로 받기(refresh) 전까지 유지된다.
2. **쿠키 지문은 지금 형태로는 세션 키로 불안하다.** 세션 쿠키가 그대로여도 분석 쿠키, CSRF 토큰, 쿠키 순서가 바뀌면 한 세션이 여러 조각으로 갈린다. 실제 브라우저는 쿠키를 여러 개 보내는 경우가 많다.
3. 로그인 순간도 못 잇는다. 응답 `Set-Cookie`(`sid=AAA; Path=/; HttpOnly`)도 문자열 전체로 지문을 만들어서, 다음 요청의 `Cookie`(`sid=AAA`) 지문과 절대 같아지지 않는다(코드로 확인, 시험 API가 쿠키를 주지 않아 실측은 안 함).
4. IP 지문은 보조 정보로만 쓴다.

해결(#213): 게이트웨이가 쿠키를 이름별로 나눠 값마다 지문을 남긴다. 예: `cookie: {"sid": "hmac:...", "_ga": "hmac:..."}`. `Set-Cookie`는 이름=값 부분만 지문을 만들어 로그인 때 받은 쿠키와 다음 요청의 지문이 같다. 헤더가 `flattened`라서 ES 쪽은 바꿀 것이 없다.

| 보낸 쿠키 | `cookie.sid` 지문 |
|---|---|
| `sid=AAA` / `sid=AAA; _ga=1` / `sid=AAA; _ga=2` / `theme=dark; sid=AAA` / `sid=AAA;theme=dark` | 5건 모두 `4a56...` |
| `sid=BBB; _ga=1` | `7cbc...` |

ES에서 `ap_eye.request.headers.cookie.sid`를 term으로 찾으면 `sid=AAA` 세션 5건이 모두 나온다. `Set-Cookie`와 `Cookie` 지문이 같은지는 시험 API가 쿠키를 주지 않아 단위 테스트(`test_gateway_log.py`)로 확인했다.

collector(`collector/gateway.py`)의 요청자(`actor`)도 바꿨다. 인증 헤더가 없으면 `JSESSIONID`, `PHPSESSID` 또는 `session`, `sessionid`, `sess`, `sessid`, `sid`로 끝나는 세션 쿠키를 쓴다. 접미사는 이름 전체이거나 `.`, `_`, `-`로 앞부분과 구분돼야 한다. 빈 값은 건너뛰고, 세션 쿠키가 모두 비어 있으면 비로그인으로 처리한다. 세션 쿠키 이름이 없는 로그는 비어 있지 않은 쿠키를 모두 사용한다. #213 이전의 문자열 쿠키 로그도 그대로 읽는다. 세션 쿠키 이름이 이 규칙에 안 맞는 앱이 나오면 앱별 설정으로 받는다. 실제 운영 앱용 `metadata.js`는 쿠키를 아직 통째로 지문 처리한다(이번 범위 밖).

토큰 앱(#222): 로그인 응답 본문의 `{"token": "xxx"}`는 `hmac("xxx")`인데 이후 요청의 `Authorization: Bearer xxx`는 `hmac("Bearer xxx")`라서 로그인과 이후 요청이 이어지지 않았다. VulnShop(#220)에서 응답 토큰 `7778...`, 헤더 `0d71...`로 확인했다. 게이트웨이가 `Authorization` 앞의 방식 이름(`Bearer`, Django REST Framework 기본값인 `Token`, `JWT` 등 첫 단어)을 떼고 지문을 만들게 바꿨다.

| VulnShop 요청 (john_doe) | 로그인 응답 `token` | `Authorization` 지문 |
|---|---|---|
| `POST /api/auth/login` | `dfa5...` | - |
| `GET /api/users/2`, `/api/users/3`, `/api/orders/1` | - | 3건 모두 `dfa5...` |

이 변경 전 로그와 후 로그는 같은 토큰이라도 헤더 지문이 다르다. 데모 데이터는 변경 후에 새로 쌓는다.

## 조사 범위 밖

- 취약 앱별 Device·User ID 위치: 앱을 띄운 뒤 각자 확인
- vuln-bank 저장소: [Commando-X/vuln-bank](https://github.com/Commando-X/vuln-bank), docker compose로 실행. 피드백 문서의 "저장소 TBD"를 이걸로 채울 수 있다(같은 앱인지 소개 글과 대조 필요).
