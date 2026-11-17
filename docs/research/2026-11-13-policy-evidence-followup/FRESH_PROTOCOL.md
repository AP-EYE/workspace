# 로컬 모델 신규 실행 계획과 고정 조건

사용자 추가 지시(2026-11-13): 로컬 모델을 실제로 호출한다.
저장 답변 재평가를 신규 실행으로 대체하지 않고 두 실험을 별도 보존한다.

## 실행 환경

- 기존 Ollama 모델 저장소에 남아 있는 Qwen3 8B GGUF를 읽기 전용으로 사용한다. 새 모델 다운로드 없음.
- 모델 SHA-256: `a3de86cd1c132c822487ededd47a324c50491393e6565cd14bafa40d0b8e686f` (5,225,374,496 bytes).
- 이미 설치된 `ghcr.io/ggml-org/llama.cpp` 이미지 digest:
  `sha256:3944f77ce0553ebd2d5466871fa73d1de998b981be5442424e18157013fe62fd`.
- runtime: llama.cpp `0.8.0-dev`, build 12030, commit `a91eab67d`; CPU, threads 8, ctx 4096, parallel 1.
- 요청: temperature 0, seed 153, max_tokens 512, top_p 1, repeat_penalty 1,
  `chat_template_kwargs.enable_thinking=false`, stream false. timeout 180초/건. 자동 재시도 없음.
- 로컬 loopback API만 호출한다. 인증정보·실사용자 데이터·비공개 앱 소스를 보내지 않는다.
- 모델/백엔드가 원 PR과 다르므로 Qwen2.5/EXAONE 대비 모델 우열이나 성능 향상으로 해석하지 않는다.

## 사례와 동결

`fresh_cases.py`의 calibration 2개와 evaluation 8개를 첫 생성 호출 전에 함께 고정한다.
calibration은 API·파서 동작 확인용이며 평가 점수에서 제외한다. evaluation은 이 실행 전에 모델 답을
보지 않은 합성 사례이지만, 검증기와 사례를 같은 작성자가 설계했으므로 독립 벤치마크라고 부르지 않는다.

정상 공개, 정상 공유, 사용자 관계 필터, 문서 생성 빈 결과, 캐시 선반환, 클라이언트 덮어쓰기,
명시적 거부, 호출하지 않은 다른 파일/동일 줄 번호를 포함한다. 정답/정책 설명은 모델 입력에서 제외한다.
모델에는 원 PR의 다섯 질문을 유지하되, 새 세트에서는 Q5를 **명시적인 권한 거부 분기**로 한정한다는
한 문장을 추가한다. 모든 새 사례의 사실 정답 5개는 이 명확해진 정의에 따른다.

원 parser/decide, 원문 토큰 검증만 보완한 exact, 범위를 제한한 AST 검증 bounded_gate를
같은 새 답변에 적용한다. 연결 규칙은 적용하지 않는다. 이 도구들의 파일 해시도 호출 전에 동결한다.
Q5 정의 변화가 bounded_gate의 기존 filter=unknown 처리까지 바꾸지는 않으며, 그 보수성은 그대로 남긴다.
모델 출력 확인 후 프롬프트/검증기/정답을 조정하지 않는다. 실행 실패 또는 출력 한도 도달도 남긴다.

## 기록·평가

- 실행 식별자, 모델/이미지 digest, runtime 정보, 원 요청/응답, 요청 해시, 입력·설정·정답·검증기 해시,
  토큰 수, latency, finish_reason을 새 디렉터리에 기록한다. 출력 폴더가 존재하면 거부한다.
- 평가용 라벨은 3개 open, 4개 restricted, 1개 unclear이다. 캐시 사례의 unclear는 필요한 맥락 부재다.
  3×3 혼동행렬과, 확정 정답 7개에 대한 정답·오류·보류를 따로 보고한다.
- 사실 답 40개를 정답과 비교한다. Q2/Q3의 조건 존재와 전체 경로 강제는 별개다.
- 출처 검증은 자동 측정한다. 인용 의미는 호출 후 별도 소스 검토 주석으로 남기며 자동 판정과 혼합하지 않는다.
- normal public/shared를 BOLA로 판정하지 않는다. `security_outcome=null`을 유지한다.

참고: [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/a91eab67d/tools/server/README.md),
[Docker 실행](https://github.com/ggml-org/llama.cpp/blob/a91eab67d/docs/docker.md).
