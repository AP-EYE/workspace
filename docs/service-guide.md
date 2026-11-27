# 실제 요청으로 통합 서비스 실행하기

레포 루트에서 실행해요. Python 3.10 이상, Git과 Linux 컨테이너 모드의 Docker Desktop이 필요해요. Python 패키지를 PC에 따로 설치할 필요는 없어요.

```powershell
python scripts/service.py up
```

처음에는 VulnShop 소스와 컨테이너 이미지, 약 1.4GB의 `qwen3:1.7b` 모델을 받아요. Docker 메모리를 8GB 이상 배정해요. 모델은 CPU로 실행하므로 최초 확인에 수 분 걸릴 수 있어요. 소스는 `sr33jih/vulnshop`의 `1da4c184a4b47dc3c0e01c8723d86ed64efe32d0`에 고정해요.

1. 운영 화면은 http://127.0.0.1:52183/traffic 에서 열어요. 최초 아이디와 비밀번호는 `.runtime/service/login.txt`에서 확인해요. 계정과 비밀번호는 처음 한 번만 준비하고 재시작 때 바꾸지 않아요.
2. API 요청은 http://127.0.0.1:58083 으로 보내요. 게이트웨이를 거친 요청을 자동 수집해 API 목록, IP·UA와 응답 소유자 피처에 반영해요.
3. 1차 의심이 생기면 해당 요청 ID로 ES 세션을 찾아요. 가명 처리한 정찰, 로그인, 본인·타인 객체 조회 흐름을 32KB 이내로 줄여 로컬 LLM에 전달해요. 화면의 분석 상세에서 모델 결과와 세션 요약을 확인해요.
4. ES 적재가 늦으면 5초 간격으로 다시 확인하고, 재시도 기한은 2분이에요. 끝내 찾지 못하면 실패로 남기고, 세션 없는 판단으로 대체하지 않아요. 수집을 복구한 뒤 화면의 다시 분석을 눌러요.

## 실행과 종료

```powershell
python scripts/service.py status
python scripts/service.py verify
python scripts/service.py restart
python scripts/service.py stop
python scripts/service.py logs
```

`up`과 `verify`는 실제 VulnShop 시드 계정으로 상품 조회, 로그인, 본인 프로필, 타인 프로필 조회를 보내요. ES 기준 요청, 2차 모델 호출과 로그인한 화면 API의 저장 결과까지 확인해야 성공해요. 요청은 이 Compose 내부의 VulnShop에만 보내요.

`stop`은 컨테이너만 정지해요. 다시 켤 때는 `up`을 실행해요. 계정, 규칙, 인벤토리와 분석 결과는 PostgreSQL 볼륨에, 로그·Filebeat 읽기 위치·ES 데이터와 모델은 각각의 볼륨에 남아요. `.runtime/service/settings.json`에는 최초 관리자 비밀번호와 지문 키가 있으므로 Git에 올리지 않고 같은 PC에 보관해요. 화면에서 비밀번호를 바꿨다면 `login.txt`는 최초 안내 값이에요.

마지막 성공 결과의 분석 ID, 모델 호출 수와 확인 시각은 `.runtime/service/last-check.json`에 남아요. PR 자동 검사는 작은 테스트와 기본 로그 수집을 확인해요. 워크플로가 기본 브랜치에 머지된 뒤 GitHub Actions의 `AP-EYE CI`를 수동 실행하면 실제 VulnShop과 로컬 LLM의 연결 및 재시작 검사도 진행해요.

## 현재 판정 범위

통합 환경에는 연결을 빠르게 확인하는 `15초에 서로 다른 객체 2개 이상 조회` 규칙을 처음 한 번 넣어요. 운영 트래픽으로 검증한 기준이 아니며, BOLA 확정을 뜻하지 않아요. 규칙 화면에서 수정한 값은 재시작해도 보존해요. 확인 시나리오가 더 이상 그 규칙에 맞지 않으면 `verify`는 완료를 기다리다 실패할 수 있어요.

ML 화면의 기본 모델도 합성 데이터로 만든 연결 확인용 모델이에요. 실제 트래픽 학습 모델을 업로드하고 활성화하기 전까지 탐지율·오탐률을 실측 성능으로 제시하지 않아요.

VulnShop의 타인 객체 반환은 확인하지만, 수집 세션만으로 공개·공유 권한까지 단정할 수는 없어요. 독립된 권한 정책 근거가 없으면 2차 결과는 보류가 될 수 있어요. 모델이 형식·근거 검증에 실패하면 실패 상태와 재시도 버튼을 표시해요.

## 환경 충돌과 외부 제공

이 환경의 Compose 프로젝트는 `ap-eye-service`이며 기존 개발 DB와 분리해요. 기존 간단 데모와 같은 포트를 쓰므로 그 데모가 켜져 있으면 먼저 해당 데모만 정지해요. 내부 네트워크 기본값은 `10.251.229.0/24`예요. 다른 네트워크와 겹치면 `AP_EYE_SERVICE_SUBNET`을 비어 있는 사설 대역으로 지정한 뒤 최초 실행해요. 기존 VulnShop 체크아웃을 쓰려면 `AP_EYE_VULNSHOP_DIR`로 위 커밋의 경로를 지정해요.

현재 접속 주소는 실행한 PC의 로컬 주소예요. 팀 외부에 제공할 서버와 도메인은 아직 정하지 않았어요. 외부 서버에는 대시보드 앞 HTTPS와 운영 비밀값, 백업·복구, 로그 보존 기간과 자원 제한을 별도로 설정하고, 취약 앱을 외부에 노출하지 않은 상태에서 배포해요. 운영용 포트를 여는 작업은 이 실행기에 포함하지 않아요.

근거: [VulnShop 고정 소스](https://github.com/sr33jih/vulnshop/tree/1da4c184a4b47dc3c0e01c8723d86ed64efe32d0), [Ollama Docker 안내](https://docs.ollama.com/docker), [모델 크기](https://ollama.com/library/qwen3:1.7b).

구현 참고: 생성 단계는 제공한 근거를 각각 설명한 뒤 판단하게 제한해요. 로컬 디코더가 지원하는 Draft-07 `items` 배열을 사용하며, 저장할 때의 근거·판정 검증은 유지해요. [디코더의 JSON Schema 지원 범위](https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md#json-schemas--gbnf)를 참고해요.
