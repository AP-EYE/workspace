"""#214 기본(default) request-level BOLA 탐지 모델을 raw 게이트웨이 로그에서 재현 학습한다.

이 폴더(raw/, labels/)의 데이터로만 돌아가는 오프라인 스크립트다. 실제 서버/운영 DB에 트래픽을
적재하지 않고, 이 폴더 밑에 model/vulnshop-b1-request-v2-final.skops를 (재)생성만 한다.

실행 전제: 로컬 postgres 테스트 DB가 떠 있어야 한다(src/ 밑에서 `docker compose up -d --wait`,
또는 AP_EYE_TEST_DATABASE_URL로 다른 DSN 지정). normalize_events()가 API 경로 정규화 등에 DB
연결을 요구하기 때문이다(연결만 쓰고, 이 DB에 어떤 행도 쓰지 않는다).

사용법:
    cd src && python -m ap_eye.analyzers.ml_assets.vulnshop_request_bola_v1.train_default_bundle

재현성: random_state=42로 고정했다. 원래 실험(이 폴더가 나온 출처)은 random_state=None이라
실행마다 수치가 조금씩 달랐는데, 이 스크립트는 시드를 고정해서 다시 돌려도 같은 모델이 나오게 했다.

자세한 배경(어떤 데이터인지, 전체 캠페인 결과)은 ../../../../../docs/214-request-ml-benchmark.md 참고.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ASSET_DIR = Path(__file__).parent
DEFAULT_DSN = 'postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye_test'
API_ID = 'GET /api/users/{id}'
RANDOM_STATE = 42
THRESHOLD_GRID = [round(-0.4 + 0.001 * i, 3) for i in range(801)]


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def _projections_by_request_id(conn, log_path: Path, ownership) -> dict:
    """raw access.log 한 파일을 읽어 request_id -> projection(dict) 매핑을 만든다."""
    from ap_eye.analyzers.ml_request_adapter import _hash
    from ap_eye.collector.gateway import read_gateway_log
    from ap_eye.ops.operations import request_projections

    lines = log_path.read_text(encoding='utf-8').splitlines()
    events, counts = read_gateway_log(lines)
    print(f'  {log_path.name}: {len(lines)} lines -> {len(events)} events {counts}')
    projections = request_projections(conn, events, ownership=ownership, identity={}, sequence=[])
    print(f'  {log_path.name}: {len(projections)} projections')
    # request_projections keys each row by request_key = _hash('rid:' + request_id); rebuild that
    # same hash per raw event to look a projection up by the original request_id.
    key_to_projection = {p['request_key']: p for p in projections}
    by_request_id = {}
    for event in events:
        rid = event.get('request_id')
        if not rid:
            continue
        key = _hash('rid:' + rid)
        if key in key_to_projection:
            by_request_id[rid] = key_to_projection[key]
    return by_request_id


def _decision_scores(bundle, by_request_id: dict, labels: list[dict]) -> tuple[list[float], list[float], int]:
    """라벨 있는 요청들만 모델에 넣어 raw decision score를 한 번에 뽑는다(공격/정상 따로).

    모델 입력에는 feature 벡터만 들어간다 — confirmed_bola/confirmed_self_read 라벨은 scoring
    대상을 고르는 용도로만 쓰고, 어떤 형태로도 모델 입력에 들어가지 않는다.
    """
    from ap_eye.analyzers.ml_request_adapter import request_row, unscorable_reason

    attack_rows, normal_rows, skipped = [], [], 0
    for row in labels:
        projection = by_request_id.get(row['request_id'])
        if projection is None:
            skipped += 1
            continue
        features = projection.get('features')
        if unscorable_reason(features) is not None:
            skipped += 1
            continue
        vector = request_row(features)
        if row['confirmed_bola']:
            attack_rows.append(vector)
        elif row['confirmed_self_read']:
            normal_rows.append(vector)
    attack_scores = list(bundle.model.decision_function(attack_rows)) if attack_rows else []
    normal_scores = list(bundle.model.decision_function(normal_rows)) if normal_rows else []
    return attack_scores, normal_scores, skipped


def main(dsn: str | None = None) -> Path:
    dsn = dsn or os.environ.get('AP_EYE_TEST_DATABASE_URL', DEFAULT_DSN)
    from ap_eye.analyzers.ml_bundle import calibrated_threshold_source, save_bundle
    from ap_eye.analyzers.train_ml_screening import train_request_bundle_with_report
    from ap_eye.inventory.store import connect
    from ap_eye.screening.ownership import Ownership

    ownership = Ownership(json.loads((ASSET_DIR / 'ownership.json').read_text(encoding='utf-8')))
    output_path = ASSET_DIR / 'model' / 'vulnshop-b1-request-v2-final.skops'
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print('1/4 학습 트래픽 projection 계산 중 (raw/training_access.jsonl)')
    with connect(dsn) as conn:
        train_by_rid = _projections_by_request_id(conn, ASSET_DIR / 'raw' / 'training_access.jsonl', ownership)
    # raw log에는 /health, POST /api/auth/login 같은 비대상 요청도 섞여 있다. 학습은 단일 API
    # 전제(training is single-API)라 대상 API 요청만 추려서 넘긴다.
    train_projections = [p for p in train_by_rid.values() if p.get('api_id') == API_ID]
    print(f'   학습 projection {len(train_projections)}건 (전체 {len(train_by_rid)}건 중 {API_ID} 매칭)')

    print('2/4 모델 학습 중 (IsolationForest, pyod, random_state 고정)')
    bundle, report = train_request_bundle_with_report(
        detector_name='iforest', api_id=API_ID, requests=train_projections,
        params={'contamination': 0.1, 'random_state': RANDOM_STATE},
        output_path=output_path, overwrite=True)
    print('   ', json.dumps(report, ensure_ascii=False))

    print('3/4 threshold 보정 중 (raw/calibration_access.jsonl, 그리드 서치)')
    with connect(dsn) as conn:
        cal_by_rid = _projections_by_request_id(conn, ASSET_DIR / 'raw' / 'calibration_access.jsonl', ownership)
    cal_labels = _read_jsonl(ASSET_DIR / 'labels' / 'calibration_labels.jsonl')
    attack_scores, normal_scores, skipped = _decision_scores(bundle, cal_by_rid, cal_labels)
    print(f'   공격 {len(attack_scores)}건, 정상 {len(normal_scores)}건, 매칭 실패 {skipped}건')
    min_attack_score = min(attack_scores) if attack_scores else None
    best_threshold, best_fpr = None, None
    for t in THRESHOLD_GRID:
        if min_attack_score is None or min_attack_score <= t:
            continue  # recall 100%를 못 만족하는 threshold는 건너뜀
        fp = sum(1 for s in normal_scores if s > t)
        best_threshold, best_fpr = t, fp / len(normal_scores) if normal_scores else 0.0
    if best_threshold is None:
        print('경고: 어떤 threshold로도 recall 100%를 못 맞춤 — 기본 번들을 만들지 않음', file=sys.stderr)
        output_path.unlink(missing_ok=True)
        sys.exit(1)
    cal_n = len(normal_scores)
    threshold_source = calibrated_threshold_source(round(best_fpr, 4), cal_n)
    print(f'   threshold={best_threshold}  calib FPR={best_fpr:.4f} (n={cal_n})')

    print('4/4 독립 held-out 검증 중 (raw/heldout_access.jsonl)')
    with connect(dsn) as conn:
        held_by_rid = _projections_by_request_id(conn, ASSET_DIR / 'raw' / 'heldout_access.jsonl', ownership)
    held_labels = _read_jsonl(ASSET_DIR / 'labels' / 'heldout_labels.jsonl')
    held_attack, held_normal, held_skipped = _decision_scores(bundle, held_by_rid, held_labels)
    held_tp = sum(1 for s in held_attack if s > best_threshold)
    held_fp = sum(1 for s in held_normal if s > best_threshold)
    held_recall = held_tp / len(held_attack) if held_attack else None
    held_fpr = held_fp / len(held_normal) if held_normal else None
    print(f'   held-out recall={held_recall} fpr={held_fpr} '
          f'(attack={len(held_attack)} normal={len(held_normal)} skipped={held_skipped})')

    bundle.model.threshold_ = float(best_threshold)
    bundle.threshold = float(best_threshold)
    bundle.threshold_source = threshold_source
    bundle.threshold_validated = True
    save_bundle(bundle, output_path, overwrite=True)
    print(f'완료: {output_path}')
    return output_path


if __name__ == '__main__':
    main()
