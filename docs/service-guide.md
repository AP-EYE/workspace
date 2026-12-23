# 실제 요청으로 통합 서비스 실행하기

## 데모 필수 범위와 현재 상태

2026-11-27 사용자 지시에 따라 **ES MCP와 실제 IP 평판 조회도 데모 필수 범위**에 포함해요. 아래 기본 통합 실행 검증만으로 전체 데모가 완료됐다고 보지 않아요.

1. [ES MCP 연동 #256](https://github.com/AP-EYE/workspace/issues/256): 2차 모델이 MCP 도구를 실제 호출해 ES 로그를 추가 조회하고 판단에 사용하는 것까지 확인해요. 현재 Python 직접 검색은 MCP 연동 완료로 세지 않아요.
2. [IP 평판 조회 #257](https://github.com/AP-EYE/workspace/issues/257): 실제 평판 출처의 조회 결과를 피처와 화면에 반영해요. IP 지문·공인/사설 구분이나 예시 점수 표시만으로 완료 처리하지 않아요.
3. 두 항목의 로컬 구현을 추가했어요. 실제 모델의 MCP 조회와 로컬 IP 목록 대조를 통합 실행에 포함해요. 근거는 [연동 확인 기록](research/2026-11-27-mcp-ip-reputation.md)에 남겨요.

## 기본 통합 환경 실행

레포 루트에서 실행해요. Python 3.10 이상, Git과 Linux 컨테이너 모드의 Docker Desktop이 필요해요. Python 패키지를 PC에 따로 설치할 필요는 없어요.

```powershell
python scripts/service.py up
```

처음에는 VulnShop 소스와 컨테이너 이미지, 약 1.4GB의 `qwen3:1.7b` 모델을 받아요. 실행기는 이미지를 모두 만든 뒤 PostgreSQL, 운영 화면, Ollama만 먼저 켜서 16K 컨텍스트 모델을 적재하고, 그 다음 Elasticsearch를 포함한 나머지 서비스를 켜요. 16K는 유지하되 KV 캐시는 `q8_0`으로 저장해 기본 `f16`보다 메모리 사용을 줄이고, 통합 데모의 Elasticsearch 힙은 256MB로 제한해요. Docker 메모리를 8GB 이상 배정해요. 모델은 CPU로 실행하므로 최초 확인에 수 분 걸릴 수 있어요. 소스는 `sr33jih/vulnshop`의 `1da4c184a4b47dc3c0e01c8723d86ed64efe32d0`에 고정해요.

1. 운영 화면은 http://127.0.0.1:52183/traffic 에서 열어요. 최초 아이디와 비밀번호는 `.runtime/service/login.txt`에서 확인해요. 계정과 비밀번호는 처음 한 번만 준비하고 재시작 때 바꾸지 않아요.
2. 쇼핑몰 화면은 http://127.0.0.1:58084 에서 열어요. 기본 시험 계정은 `john_doe / password123`이에요. 브라우저의 API 요청도 게이트웨이를 거쳐 자동 수집돼요. 직접 API를 호출하려면 http://127.0.0.1:58083 을 사용해요.
3. 1차 의심이 생기면 해당 요청 ID로 ES 세션을 찾아요. 가명 처리한 정찰, 로그인, 본인·타인 객체 조회 흐름을 32KB 이내로 줄여 로컬 LLM에 전달해요. 화면의 분석 상세에서 모델 결과와 세션 요약을 확인해요.
4. MCP 모드에서는 조회 결과 없음과 연결 실패를 구분해 표시해요. 수집 상태를 확인한 뒤 화면의 다시 분석을 눌러요. MCP를 끈 Python 직접 조회 모드에서는 5초 간격으로 최대 2분 재확인해요. 어느 모드든 세션 없는 판단으로 조용히 대체하지 않아요.

## 실행과 종료

```powershell
python scripts/service.py status
python scripts/service.py verify
python scripts/service.py restart
python scripts/service.py stop
python scripts/service.py logs
```

`up`과 `verify`는 실제 VulnShop 시드 계정으로 상품 조회, 로그인, 본인 프로필, 타인 프로필 조회를 보내요. ES 기준 요청, 2차 모델 호출과 로그인한 화면 API의 저장 결과까지 확인해야 성공해요. 요청은 이 Compose 내부의 VulnShop에만 보내요.

`up`과 `restart`는 이 통합 서비스 Compose 프로젝트의 컨테이너만 멈춘 뒤 모델 선적재 순서로 다시 켜요. 다른 Compose 프로젝트의 컨테이너는 멈추지 않아요. `stop`은 이 프로젝트 컨테이너만 정지해요. 다시 켤 때는 `up`을 실행해요. 계정, 규칙, 인벤토리와 분석 결과는 PostgreSQL 볼륨에, 로그·Filebeat 읽기 위치·ES 데이터와 모델은 각각의 볼륨에 남아요. `.runtime/service/settings.json`에는 최초 관리자 비밀번호와 지문 키가 있으므로 Git에 올리지 않고 같은 PC에 보관해요. 화면에서 비밀번호를 바꿨다면 `login.txt`는 최초 안내 값이에요.

모델 워밍업과 전체 서비스의 healthy 확인이 끝나기 전에는 기존 대기 작업도 처리하지 않아요. Filebeat가 막 시작돼 기준 요청의 첫 색인이 늦으면 MCP가 고정된 조회 권한과 16회 검색 상한 안에서 최대 20초 기다려요. MCP 도구 선택 중 로컬 모델이 시간 초과되거나 내부 오류를 반환하면 `mcp_unavailable`로 뭉개지 않고 `model_timeout`, `model_error` 같은 실제 모델 오류를 남겨요. `logs`와 화면의 분석 상세에서 원인을 확인해요.

마지막 성공 결과의 분석 ID, 모델 호출 수와 확인 시각은 `.runtime/service/last-check.json`에 남아요. PR 자동 검사는 작은 테스트와 기본 로그 수집을 확인해요. 워크플로가 기본 브랜치에 머지된 뒤 GitHub Actions의 `AP-EYE CI`를 수동 실행하면 실제 VulnShop과 로컬 LLM의 연결 및 재시작 검사도 진행해요.

## 요청 단위 ML(/2) 연결 확인

통합 환경의 게이트웨이는 `nginx.evidence.conf`(요청 증거)를 쓰고, `ops`는 `AP_EYE_ML_MODE=request`로 실행돼요. 다른 환경의 기본값은 그대로 `window`예요. 기본으로 켜진 요청 단위 모델은 없어요. 모델이 없으면 구간은 보류(`unavailable`)로 남고 정상으로 처리되지 않아요.

`python scripts/service.py verify-ml`(`up`·`verify`도 마지막에 실행)은 시험용 모델을 이 환경의 시험 범위에만 올려 규칙을 통과하는 요청 1건을 실제 게이트웨이로 보내고, 저장된 점수·모델·커버리지·요청 ID를 읽어 확인해요. 검사별 모델 ID와 직전 선택은 DB에 기록하며, 중단된 검사를 다음 실행에서 확인한 경우에만 그 모델을 복구해요. 끝나면 이전 모델 선택을 되돌리고 시험 모델을 지워요. 합성 데이터로 만든 시험 모델이라 탐지 품질을 뜻하지 않아요.

게이트웨이는 `AP_EYE_OWNERSHIP`을 파일 경로가 아니라 JSON 문자열로 받아요. `scripts/service.py`가 `src/examples/ownership-vulnshop.json`을 검증해 환경 변수로 넘기며, 출력하지 않아요.

## 현재 판정 범위

통합 환경에는 연결을 빠르게 확인하는 `15초에 서로 다른 객체 2개 이상 조회` 규칙을 처음 한 번 넣어요. 운영 트래픽으로 검증한 기준이 아니며, BOLA 확정을 뜻하지 않아요. 규칙 화면에서 수정한 값은 재시작해도 보존해요. 확인 시나리오가 더 이상 그 규칙에 맞지 않으면 `verify`는 완료를 기다리다 실패할 수 있어요.

ML 화면의 기본 모델도 합성 데이터로 만든 연결 확인용 모델이에요. 실제 트래픽 학습 모델을 업로드하고 활성화하기 전까지 탐지율·오탐률을 실측 성능으로 제시하지 않아요.

실제 정상 조회로 학습·활성화하고 별도 데이터로 평가하는 실험은 [정상 로그 ML 평가](research/2026-11-27-vulnshop-ml-evaluation/README.md)에 정리했어요. 실험 모델의 성능 한계와 구간·요청별 지표를 확인한 뒤 사용해요.

VulnShop의 타인 객체 반환은 확인하지만, 수집 세션만으로 공개·공유 권한까지 단정할 수는 없어요. 독립된 권한 정책 근거가 없으면 2차 결과는 보류가 될 수 있어요. 모델이 형식·근거 검증에 실패하면 실패 상태와 재시도 버튼을 표시해요.

## 환경 충돌과 외부 제공

이 환경의 Compose 프로젝트는 `ap-eye-service`이며 기존 개발 DB와 분리해요. 기존 간단 데모와 같은 포트를 쓰므로 그 데모가 켜져 있으면 먼저 해당 데모만 정지해요. 내부 네트워크 기본값은 `10.251.229.0/24`예요. 다른 네트워크와 겹치면 `AP_EYE_SERVICE_SUBNET`을 비어 있는 사설 대역으로 지정한 뒤 최초 실행해요. Windows가 TCP 범위를 예약해 기본 호스트 포트 58083(게이트웨이)·58084(쇼핑몰)에 바인딩하지 못하면 `AP_EYE_SERVICE_GATEWAY_PORT`와 `AP_EYE_SERVICE_WEB_PORT`로 이 환경의 호스트 포트만 바꿔요(예: `58283`, `58284`). 값은 1024~65535이고 서로 달라야 해요. 컨테이너 내부 포트와 기존 간단 데모의 58083은 그대로예요. `up`이 선택한 주소를 출력하며 자격 증명은 출력하지 않아요. `up`·`verify` 등 모든 명령에서 같은 값을 지정해야 해요. (`scripts/demo_bola_traffic.py`는 58083 고정이므로 포트를 바꿨다면 사용하지 않아요.) 기존 VulnShop 체크아웃을 쓰려면 `AP_EYE_VULNSHOP_DIR`로 위 커밋의 경로를 지정해요.

현재 접속 주소는 실행한 PC의 로컬 주소예요. 팀 외부에 제공할 서버와 도메인은 아직 정하지 않았어요. 외부 서버에는 대시보드 앞 HTTPS와 운영 비밀값, 백업·복구, 로그 보존 기간과 자원 제한을 별도로 설정하고, 취약 앱을 외부에 노출하지 않은 상태에서 배포해요. 운영용 포트를 여는 작업은 이 실행기에 포함하지 않아요.

근거: [VulnShop 고정 소스](https://github.com/sr33jih/vulnshop/tree/1da4c184a4b47dc3c0e01c8723d86ed64efe32d0), [Ollama Docker 안내](https://docs.ollama.com/docker), [모델 크기](https://ollama.com/library/qwen3:1.7b).

구현 참고: 생성 단계는 제공한 근거를 각각 설명한 뒤 판단하게 제한해요. 로컬 디코더가 지원하는 Draft-07 `items` 배열을 사용하며, 저장할 때의 근거·판정 검증은 유지해요. [디코더의 JSON Schema 지원 범위](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md#json-schemas--gbnf)를 참고해요.
