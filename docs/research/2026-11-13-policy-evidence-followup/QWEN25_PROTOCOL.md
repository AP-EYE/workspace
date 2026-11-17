# Qwen2.5-Coder-7B-Instruct 실제 실행 계획

사용자 추가 요청에 따라 Ollama 태그 `qwen2.5-coder:7b`의 공식 모델을 실제 호출한다.
기존 저장 답변 30건의 검증기 비교가 #153의 중심이며, 아래 두 실행은 별도 보조 실험이다.
기존 Qwen3 결과와 모든 사전 고정 입력은 변경하지 않는다. 이번 선택은 원 실험과 연결하기 위한
기준 모델 지정이며 최종 제품 모델 채택이 아니다.

## 모델·환경

- 공식 출처: https://ollama.com/library/qwen2.5-coder:7b
- registry manifest SHA-256: `dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364`.
- GGUF SHA-256: `60e05f2100071479f596b964f89f510f057ce397ea22f2833a0cfe029bfc2463`, 4,683,074,048 bytes.
- 양자화 Q4_K_M, 모델 계열 Qwen2.5-Coder-7B-Instruct. 원 #151에는 digest/양자화/Ollama 버전이 없어 동일 모델 파일임을 소급 확정할 수 없다.
- 기존 llama.cpp 이미지 `sha256:3944f77ce0553ebd2d5466871fa73d1de998b981be5442424e18157013fe62fd`, build `b12030-a91eab67d`, Intel Core Ultra 5 225H CPU, threads 8, parallel 1.
- 첫 로딩은 기본 CPU weight repacking 설정에서 컨테이너의 8 GiB 한도에 도달해 생성 전에 종료됐다(`qwen25-startup-attempt-1.json`, 모델 호출 0회). 이후 두 실행은 `--no-repack --load-mode mmap --fit off`로 RAM의 원 가중치를 공유하고 문맥 자동 축소를 막는다. Qwen3 실행과 이 runtime 옵션도 다르므로 모델 우열로 해석하지 않는다.
- 모델 크기보다 C: 여유가 작아 Docker tmpfs에 다운로드한다. 기존 파일 삭제·모델 교체 없이 전체 다운로드와 저장 후 SHA-256을 각각 검증한다. 컨테이너 메모리 한도 8 GiB, 추가 swap 금지, loopback `127.0.0.1:18084`만 노출한다.
- registry의 원 manifest/config/system/Go template과 실제 llama.cpp의 GGUF Jinja template을 기록한다. 현재 모델의 기본 system 대신 원 실험의 system 메시지를 명시적으로 보낸다.
- Ollama가 아닌 llama.cpp를 사용한다. 원 실험 하드웨어·runtime·기본 샘플러·템플릿·digest 정보가 없어 **동일 조건 재현이라고 주장하지 않는다**. API 옵션의 대응과 실제 runtime 기본값을 기록한다.

## C. 원 입력 15개 신규 실행

- 고정 원본 `184773b71fb53dbf9d32681694d7d3aac764bba8`의 `tune_check.py`와 `draft_policy.py`를 대조한다.
- `baseline.context()`로 원 후보/소스/순서(link 3, tune 6, holdout 6)를 재구성한다. 예전 holdout도 이번에는 이미 본 입력이므로 독립 평가가 아니다.
- system/user 메시지는 원본 그대로다. 원 설정 temperature 0, seed 150, num_ctx 16384, num_predict 350을 유지한다.
- llama.cpp 대응: 서버 ctx 16384, 요청 temperature 0, seed 150, max_tokens 350, stream false. 원본에 명시하지 않은 샘플러 값을 임의로 원 설정이라고 보충하지 않으며 실제 기본값은 `/props`로 보존한다.
- 원 Ollama 요청 재구성본과 실제 llama.cpp 요청을 각각 기록한다. 답을 생성하기 전에 두 메시지가 같음을 검사한다.
- 동일 새 답에 원 검증기, 토큰 검증, 제한된 AST 검증, #151의 수정된 원 검증기를 적용한다. 원 연결 규칙 전후 점수, 항상 제한/보류 기준선, 사실의 정답·오류·보류·정답 자체가 모호한 경우를 구분한다.
- 원 저장 Qwen 답변과 라벨/사실 답의 차이를 기록한다. 환경 차이 때문에 모델 성능 향상이나 퇴보로 일반화하지 않는다.

## D. 기존 합성 10개 신규 실행

- `fresh_cases.py`의 기존 calibration 2 + evaluation 8개를 그대로 사용하고 calibration은 점수에서 제외한다.
- Qwen3 때와 system/user 메시지, 사실 정답, 파서, 검증기, 사례 순서를 그대로 유지한다. Q5는 기존 합성 계획대로 명시적 거부 분기만 묻는 추가 문장이 있으며 원 입력 평가와 구분한다.
- 서버 ctx 4096, temperature 0, seed 153, max_tokens 512, top_p 1, repeat_penalty 1, stream false.
- Qwen3 전용 `enable_thinking=false`는 비추론 모델 Qwen2.5 요청에서 제외한다. 모델별 필수 채팅 템플릿 차이를 기록하며 동일한 메시지를 동일 토큰열이라고 부르지 않는다.
- Qwen3 결과는 이미 보았지만 이번 실행 전에 Qwen2.5 답은 보지 않았다. 사례·정답·프롬프트·검증기를 조정하거나 실패 답을 재생성하지 않는다. 같은 작성자의 합성 사례이므로 모델 우열의 독립 근거가 아니다.

## 공통 기록과 종료

각 실행은 새 폴더만 사용한다. 첫 생성 전에 전체 입력/코드/정답/설정 해시를 고정하고 매 호출 전 확인한다.
원 요청/응답, 렌더링된 프롬프트와 해시, 모델/runtime/템플릿 해시, 토큰 수, latency, 종료 사유를 기록한다.
요청 timeout 600초, 자동 재시도 없음. 한도 도달(`length`)과 파싱 실패도 버리지 않는다. API 실패는 부분 결과와 함께 남긴다.
추가 모델 호출 없이 답을 다시 채점해 결과/해시를 검증한다. 인용 의미 검토는 생성 뒤 별도 Codex 초안으로 구분한다.
전체 라벨과 다섯 사실, 인용의 출처·의미, FP/FN 및 보류율을 따로 보고하며 `security_outcome=null`을 유지한다.

참고: [사용한 llama.cpp 서버 API](https://github.com/ggml-org/llama.cpp/blob/a91eab67d/tools/server/README.md).
