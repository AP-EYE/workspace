# 재현 방법

## 환경

`src/` 디렉터리에서 실행 (저장소: `C:/Users/imcas/workspace-corpus`). Python 표준 라이브러리만 사용(unittest, hashlib, zipfile, urllib.request). 외부 패키지 불필요.

## 코드 테스트

```
cd C:/Users/imcas/workspace-corpus/src
python -m unittest -q ap_eye.tests.test_api_corpus_adapters ap_eye.tests.test_api_corpus_rules ap_eye.tests.test_api_corpus_verify
```
2026-11-13 기준 14개 테스트 통과.

## 자료 추출 재실행

출력 폴더는 매번 **비어 있는 새 경로**여야 한다(기존 파일 보존을 위해 `build_*_corpus`가 비어 있지 않은 폴더를 거부).

```
python -m ap_eye.research.api_corpus build-fur     --out <새 폴더> --key-file <저장소 밖 키 파일>
python -m ap_eye.research.api_corpus build-atrdf   --out <새 폴더> --key-file <같은 키 파일>
python -m ap_eye.research.api_corpus build-atrdf-val --out <새 폴더> --key-file <같은 키 파일>
python -m ap_eye.research.api_corpus build-restcov --out <새 폴더> --key-file <같은 키 파일>
```

같은 키 파일과 같은 원본(해시 고정)이면 `event_id`/`principal_key`가 결정적으로 재현된다. 키 파일이 없으면 최초 실행 시 자동 생성되며, 이후 실행에서는 반드시 같은 파일을 재사용해야 principal 지문이 일치한다.

## 검증

```python
from pathlib import Path
from ap_eye.research.api_corpus.verify import verify_run
verify_run(Path("<해당 run 폴더>"))
```
체크섬 6종, 이벤트/정답 1:1, 금지 필드 부재, source_rows = retained + excluded 일치를 확인한다. 실패하면 `ValueError`를 던진다.

## 평가 재실행

```python
from pathlib import Path
from ap_eye.research.api_corpus.evaluate import evaluate_request_rule
evaluate_request_rule(Path("<run 폴더>"), Path("docs/research/api-corpus/rules.frozen.json"))
```

## 팀원 재현 시 주의

- HMAC 키 파일은 Git에 커밋하지 않고 각자 로컬에 생성/보관한다(파일이 다르면 `principal_key` 지문값이 달라지지만 통계적 결론에는 영향 없음).
- 원본 데이터(FUR CSV, ATRDF 7z, RESTCov ZIP)는 저장소에 포함하지 않으므로 §01 URL에서 각자 받아야 한다. 재배포 라이선스 미확인이므로 저장소나 PR에 원본을 올리지 않는다.
