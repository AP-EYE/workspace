"""#289 multi-detector request-level BOLA bundles for the ops dashboard's multi-model upload/activate flow.

Trains 9 different PyOD detectors on the SAME single API (``vulnshop`` / ``GET /api/users/{id}``) from the
in-tree yangyu dataset ``docs/dataset/issue289-development-v1`` and evaluates each one, but SHIPS (keeps on
disk under ``model/<detector>.skops``) only the detectors that are serving-valid: per-request (batch-of-1)
recall == 1.0 at the frozen threshold, batch-invariant (one-at-a-time serving score == batch score, so the
calibrated threshold actually transfers), and numerically reliable (covariance not pinned at the reg floor).
Every detector's full result (including why it was NOT shipped) is recorded in ``metrics.json``. No
Postgres/gateway needed: the dataset's input rows already carry the computed request features, keyed by
``request_id`` (join against the matching ``*-truth.jsonl.gz`` only to pick scoring rows / the fp budget --
labels are NEVER fed to the model).

Threshold is set via the PRODUCTION path only (``train_request_bundle_with_report(..., split_manifest=...,
calibration_fp_budget=b)``), never hand-written. For each detector this script fits an identical (same
params/seed) detector itself on the train split to search for the smallest calibration fp budget ``b`` whose
``quantile(calibration_scores, 1-b)`` threshold is <= the minimum development-split attack score (so the
PRODUCTION bundle, calibrated the same way, catches every development attack it can). If no budget in
(0, 1) can push the threshold that low, 100% recall is not reachable with a valid budget: the bundle is
still built, at a fixed 1% fp budget, and ``recall100_reachable=false`` is recorded.

Every bundle is then marked ``threshold_validated = False`` and re-saved: the fp budget was picked using the
development split's attack labels, which is operating-point leakage against this held-in-repo dataset, not a
held-out production validation.

Reproducible: every detector's params include a fixed random_state (or have none to fix); the dataset read
order is deterministic (dict insertion order of the gzip file).

Usage (from ``src/``):
    C:/Python314/python.exe -m ap_eye.analyzers.ml_assets.request_bola_multimodel_v1.train_bundles
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

ASSET_DIR = Path(__file__).parent
DATASET_DIR = Path(__file__).resolve().parents[5] / 'docs' / 'dataset' / 'issue289-development-v1'
APP = 'vulnshop'
API_ID = 'GET /api/users/{id}'
FALLBACK_FP_BUDGET = 0.01
B_GRID = [round(0.001 * i, 3) for i in range(1, 1000)]  # 0.001 .. 0.999

DETECTORS = {
    'iforest': {'n_estimators': 100, 'random_state': 42},
    'cblof': {'n_clusters': 8, 'random_state': 0},
    'ocsvm': {},
    'hbos': {},
    'ecod': {},
    'copod': {},
    'pca': {'random_state': 42},
    'gmm': {'n_components': 1, 'covariance_type': 'full', 'random_state': 42},
    'mcd': {'random_state': 42},
}


def _read_jsonl_gz(path: Path):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        for line in stream:
            line = line.strip()
            if line:
                yield json.loads(line)


def _load_split(split: str) -> list[dict]:
    """Rows for APP/API_ID only, input+truth joined on request_id (dict insertion order = deterministic)."""
    inputs = {}
    for row in _read_jsonl_gz(DATASET_DIR / f'{split}-input.jsonl.gz'):
        if row.get('app') == APP and row.get('api_id') == API_ID:
            inputs[row['request_id']] = row
    truths = {}
    for row in _read_jsonl_gz(DATASET_DIR / f'{split}-truth.jsonl.gz'):
        rid = row.get('request_id')
        if rid in inputs:
            truths[rid] = row
    return [{'request_id': rid, 'features': row['features'], 'truth': truths.get(rid)}
            for rid, row in inputs.items()]


def _label(truth: dict | None) -> str | None:
    """'positive' (attack) / 'negative' (normal) / None (excluded), per the dataset's own truth_status."""
    if truth is None:
        return None
    status, intent = truth.get('truth_status'), truth.get('attack_intent')
    if status == 'confirmed_exposure' and intent is True:
        return 'positive'
    if status in ('allowed_owner_read', 'normal_setup_or_support') and intent is False:
        return 'negative'
    return None


def _projection(row: dict) -> dict:
    from ap_eye.analyzers.ml_request_adapter import _hash
    return {'request_key': _hash('rid:' + row['request_id']), 'api_id': API_ID, 'features': row['features']}


def _choose_fp_budget(cal_scores, t_needed: float | None) -> tuple[float, bool]:
    """Smallest b in B_GRID whose quantile(cal_scores, 1-b) is STRICTLY below t_needed.

    Serving flags with ``score > threshold`` (strict), so the threshold must be strictly below the
    lowest attack score or that attack is missed (recall < 1.0). `<=` would leave a tie uncaught.
    Returns (FALLBACK_FP_BUDGET, False) when no budget in (0, 1) can push the threshold that low.
    """
    import numpy as np

    if t_needed is not None:
        for b in B_GRID:
            q = float(np.quantile(cal_scores, 1.0 - b))
            if q < t_needed:
                return b, True
    return FALLBACK_FP_BUDGET, False


def main() -> dict:
    import numpy as np

    print(f'dataset dir: {DATASET_DIR}')
    if not DATASET_DIR.exists():
        raise FileNotFoundError(f'dataset not found at {DATASET_DIR}')

    from ap_eye.analyzers.ml_bundle import load_bundle, save_bundle
    from ap_eye.analyzers.ml_detectors import create_detector
    from ap_eye.analyzers.ml_request_adapter import request_row
    from ap_eye.analyzers.train_ml_screening import train_request_bundle_with_report

    train_rows = _load_split('train')
    cal_rows = _load_split('calibration')
    dev_rows = _load_split('development')
    print(f'rows for {APP}/{API_ID}: train={len(train_rows)} calibration={len(cal_rows)} '
          f'development={len(dev_rows)}')

    train_projections = [_projection(row) for row in train_rows]
    cal_projections = [_projection(row) for row in cal_rows]
    requests = train_projections + cal_projections
    split_manifest = {'train': [p['request_key'] for p in train_projections],
                      'calibration': [p['request_key'] for p in cal_projections]}

    train_vectors = [row for row in (request_row(r['features']) for r in train_rows) if row is not None]
    cal_vectors = [row for row in (request_row(r['features']) for r in cal_rows) if row is not None]
    dev_pos_vectors, dev_neg_vectors = [], []
    for row in dev_rows:
        label = _label(row['truth'])
        vector = request_row(row['features'])
        if label is None or vector is None:
            continue
        (dev_pos_vectors if label == 'positive' else dev_neg_vectors).append(vector)
    print(f'development labeled+scorable rows: positive(attack)={len(dev_pos_vectors)} '
          f'negative(normal)={len(dev_neg_vectors)}')

    train_arr = np.asarray(train_vectors, dtype=float)
    cal_arr = np.asarray(cal_vectors, dtype=float)
    dev_pos_arr = np.asarray(dev_pos_vectors, dtype=float)
    dev_neg_arr = np.asarray(dev_neg_vectors, dtype=float)

    model_dir = ASSET_DIR / 'model'
    model_dir.mkdir(parents=True, exist_ok=True)
    metrics = {'api_id': API_ID, 'dataset': 'issue289-development-v1', 'generated_by': 'train_bundles.py',
              'detectors': {}}

    for name, params in DETECTORS.items():
        print(f'--- {name} ---')
        try:
            probe = create_detector(name, params)
            probe.fit(train_arr)
            cal_scores = np.asarray(probe.decision_function(cal_arr), dtype=float)
            dev_pos_scores = (np.asarray(probe.decision_function(dev_pos_arr), dtype=float)
                              if len(dev_pos_vectors) else np.asarray([]))
            t_needed = float(dev_pos_scores.min()) if dev_pos_scores.size else None
            output_path = model_dir / f'{name}.skops'

            def _build_and_load(budget: float):
                bundle, report = train_request_bundle_with_report(
                    detector_name=name, api_id=API_ID, requests=requests, params=params,
                    output_path=output_path, overwrite=True, split_manifest=split_manifest,
                    calibration_fp_budget=budget)
                bundle.threshold_validated = False
                save_bundle(bundle, output_path, overwrite=True)
                loaded = load_bundle(output_path, detector_name=name)
                assert loaded.threshold_validated is False
                return loaded

            # First budget guess from the probe fit, then RE-TUNE from the loaded bundle model itself:
            # the production bundle trains on request_training_rows(train keys), which can differ slightly
            # from the probe fit, so the probe's budget does not always transfer. Recompute the budget from
            # the loaded model's own calibration + dev-attack scores and rebuild, so recall is exact.
            b, reachable = _choose_fp_budget(cal_scores, t_needed)
            loaded = _build_and_load(b)
            if reachable and len(dev_pos_vectors):
                loaded_cal = np.asarray(loaded.model.decision_function(cal_arr), dtype=float)
                loaded_pos = np.asarray(loaded.model.decision_function(dev_pos_arr), dtype=float)
                b2, reach2 = _choose_fp_budget(loaded_cal, float(loaded_pos.min()))
                if (b2, reach2) != (b, reachable):
                    b, reachable = b2, reach2
                    loaded = _build_and_load(b)
            print(f'  final fp budget b={b} recall100_reachable={reachable} t_needed={t_needed}')

            # Authoritative serving metric: the dashboard scores ONE request at a time, so evaluate each
            # dev request scored ALONE (batch-of-1) against the frozen threshold. Some detectors (ECOD/COPOD)
            # score an input relative to the ECDF of the whole batch passed in -> their batch score differs
            # from their one-at-a-time serving score, which makes a batch-calibrated threshold meaningless for
            # single-request serving. We flag that as batch_invariant=False and treat such bundles as not
            # serving-valid (never shipped), even if their batch recall/FPR look good.
            def _per_request(arr):
                return (np.asarray([float(loaded.model.decision_function(arr[i:i + 1])[0]) for i in range(len(arr))],
                                   dtype=float) if len(arr) else np.asarray([]))
            batch_pos = (np.asarray(loaded.model.decision_function(dev_pos_arr), dtype=float)
                         if len(dev_pos_vectors) else np.asarray([]))
            batch_neg = (np.asarray(loaded.model.decision_function(dev_neg_arr), dtype=float)
                         if len(dev_neg_vectors) else np.asarray([]))
            per_pos = _per_request(dev_pos_arr)
            per_neg = _per_request(dev_neg_arr)
            batch_invariant = bool((not per_pos.size or np.allclose(per_pos, batch_pos))
                                   and (not per_neg.size or np.allclose(per_neg, batch_neg)))

            def _confusion(pos_scores, neg_scores):
                tp = int(np.sum(pos_scores > loaded.threshold)); fn = int(len(pos_scores) - tp)
                fp = int(np.sum(neg_scores > loaded.threshold)); tn = int(len(neg_scores) - fp)
                return tp, fn, fp, tn

            tp, fn, fp, tn = _confusion(batch_pos, batch_neg)                 # batch (diagnostic only)
            ptp, pfn, pfp, ptn = _confusion(per_pos, per_neg)                 # per-request (serving truth)
            batch_recall = tp / (tp + fn) if (tp + fn) else None
            batch_fpr = fp / (fp + tn) if (fp + tn) else None
            serve_recall = ptp / (ptp + pfn) if (ptp + pfn) else None
            serve_fpr = pfp / (pfp + ptn) if (pfp + ptn) else None

            # Numerical reliability for covariance detectors: reject if the covariance is pinned at the
            # regularization floor / near-singular (the "good" score is then a numerical artifact).
            reliable = True
            if name in ('gmm', 'mcd'):
                det = loaded.model.detector_
                cov = (det.covariances_[0] if name == 'gmm' else det.covariance_)
                reg = float(getattr(det, 'reg_covar', 1e-6))
                eig = np.linalg.eigvalsh(np.asarray(cov, dtype=float))
                reliable = bool(eig.min() > reg * 10 and (eig.max() / max(eig.min(), 1e-300)) < 1e10)

            serving_valid = bool(reachable and batch_invariant and reliable and serve_recall == 1.0)
            bundle_bytes = output_path.stat().st_size
            print(f'  SERVE recall={serve_recall} FPR={serve_fpr} | batch recall={batch_recall} FPR={batch_fpr} '
                  f'| batch_invariant={batch_invariant} reliable={reliable} -> serving_valid={serving_valid}')

            metrics['detectors'][name] = {
                'b_fp_budget': b, 'threshold': float(loaded.threshold), 'threshold_source': loaded.threshold_source,
                'threshold_validated': bool(loaded.threshold_validated), 'recall100_reachable': bool(reachable),
                'batch_invariant': batch_invariant, 'reliable': reliable, 'serving_valid': serving_valid,
                'serve_tp': ptp, 'serve_fn': pfn, 'serve_fp': pfp, 'serve_tn': ptn,
                'serve_recall': serve_recall, 'serve_fpr': serve_fpr,
                'batch_tp': tp, 'batch_fn': fn, 'batch_fp': fp, 'batch_tn': tn,
                'batch_recall': batch_recall, 'batch_fpr': batch_fpr,
                'bundle_bytes': bundle_bytes, 'loads_ok': True,
            }
        except Exception as exc:  # noqa: BLE001 -- keep going for the remaining detectors
            print(f'  FAILED: {type(exc).__name__}: {exc}')
            metrics['detectors'][name] = {'loads_ok': False, 'error': f'{type(exc).__name__}: {exc}'}

    # Ship ONLY serving-valid bundles (per-request 100% recall, batch-invariant, numerically reliable).
    # Every detector's full result stays in metrics.json for transparency; the non-shippable .skops are
    # deleted so an admin cannot activate a model that is sub-100%, unreliable, or batch-dependent.
    shipped = sorted(n for n, m in metrics['detectors'].items() if m.get('serving_valid'))
    for name in list(metrics['detectors']):
        if name not in shipped:
            (model_dir / f'{name}.skops').unlink(missing_ok=True)
    metrics['shipped'] = shipped
    print(f'shipped (serving-valid) bundles kept on disk: {shipped}')

    metrics_path = ASSET_DIR / 'metrics.json'
    metrics_path.write_text(json.dumps(metrics, indent=2, sort_keys=True, ensure_ascii=False) + '\n',
                            encoding='utf-8')
    print(f'wrote {metrics_path}')
    return metrics


if __name__ == '__main__':
    main()
