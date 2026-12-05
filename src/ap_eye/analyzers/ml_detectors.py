"""Allowed PyOD detector registry (#175).

Only the names listed in ``DETECTOR_NAMES`` can be built. A name or class path taken from user
configuration is never imported or executed; unknown names are rejected.
PyOD is imported lazily so importing this module never requires PyOD.
"""

from __future__ import annotations

from typing import Any

DETECTOR_NAMES = ("iforest", "hbos", "ocsvm", "pca", "copod", "ecod", "gmm", "inne", "kpca", "loda", "mcd", "qmcd",
                  "rgraph", "cblof")

# KNN and LOF are deliberately NOT in this registry. Their skops untrusted-types sets are data/hyperparameter-dependent
# (LOF wraps sklearn nearest-neighbors: brute-force fallback on tiny data gives only the PyOD class, but 60x3 data
# adds EuclideanDistance64 + KDTree). KNN's set is hyperparameter-dependent:
# metric='euclidean' adds sklearn.metrics._dist_metrics.EuclideanDistance64 while metric='manhattan' adds
# ManhattanDistance64 instead; algorithm='auto'/'kd_tree' adds sklearn.neighbors._kd_tree.KDTree while
# 'ball_tree' adds BallTree instead. One fixed allowlist tuple would either reject valid admin-trained KNN
# models or be widened to a union of types never verified together. Revisit only with a per-config allowlist.

# Also evaluated among PyOD's modules and deliberately NOT registered. Every reason below was reproduced with
# pyod 3.6.8 / sklearn 1.9.1 / skops 0.16.0 (see test_ml_bundle_security.PyodExclusionTest); other versions may differ.
# - Out of scope by construction: modules needing torch/tensorflow/pytorch-geometric/xgboost/hdbscan, ts_* time-series
#   modules, and meta/utility modules (base, combination, suod, lscp, feature_bagging, ...) that wrap other detectors.
# - abod, kde, sampling: same instability class as KNN/LOF. abod's untrusted-types set is the bare PyOD class at n=10 but
#   adds EuclideanDistance64 + KDTree at n=24/30/60 (4 features); kde's algorithm='ball_tree' swaps KDTree for
#   BallTree; sampling's metric='manhattan' swaps EuclideanDistance64 for ManhattanDistance64. One fixed allowlist
#   cannot cover them.
# - loci, rod, sos: skops footprint is stable (one PyOD class each) but the fitted model exposes no array attribute
#   carrying its trained width. loci/sos score a mismatched-width row silently; rod raises for a 4-feature model but
#   silently scores a 2-column row on a 3-feature model. Without a reliable extractor for
#   ml_bundle._TRUE_FEATURE_COUNT they would reintroduce the silent wrong-width scoring hazard HBOS had.
# - cof, sod: NOT registered because they violate the analyzer's one-row scoring contract (ml_screening.py scores
#   decision_function([observed])[0]); a valid fit/type footprint is not enough. Default cof fit succeeds but a
#   single-row call raises IndexError; default sod fit succeeds (n>20) but a single-row call raises ValueError
#   (n_neighbors=20 must be < n_samples_fit=1). Reproduced on 24x4 and 40x4 (test_ml_bundle_security.PyodExclusionTest).
# - cblof IS registered, verified for the default constructor type/scoring footprint (pyod 3.6.8 / sklearn 1.9.1 /
#   skops 0.16.0): the exact production 24x4 baseline, the 60x3 fixture and random 10/24/40/200x4 data over 6 data
#   seeds (the np.random seed that generates the rows) fit, give the single type pyod.models.cblof.CBLOF, score one
#   row finitely, and expose cluster_centers_ (8, n_features). Fit needs n>=10 rows (n=5, 8 fail). Non-default
#   settings such as n_clusters=4 failed on one random 60x4 set, so they are not claimed. NOTE: those 6 seeds vary
#   only the DATA, not CBLOF's own random_state (its KMeans seed), which defaults to None -> the same data can fit
#   differently or fail run to run (~4% of model seeds fail on 100x4; #297). Pin random_state for reproducibility;
#   train_ml_screening defaults it to 0 and the cblof security tests pin 0.
# - lmdd: skops cannot serialize the fitted model at all (it holds a live generator: "cannot pickle 'generator'").
# - mad: univariate only (ValueError for >1 feature); the window contract has 4 features.


def _iforest(params: dict):
    from pyod.models.iforest import IForest
    return IForest(**params)


def _hbos(params: dict):
    from pyod.models.hbos import HBOS
    return HBOS(**params)


def _ocsvm(params: dict):
    from pyod.models.ocsvm import OCSVM
    return OCSVM(**params)


def _pca(params: dict):
    from pyod.models.pca import PCA
    return PCA(**params)


def _copod(params: dict):
    from pyod.models.copod import COPOD
    return COPOD(**params)


def _ecod(params: dict):
    from pyod.models.ecod import ECOD
    return ECOD(**params)


def _gmm(params: dict):
    from pyod.models.gmm import GMM
    return GMM(**params)


def _inne(params: dict):
    from pyod.models.inne import INNE
    return INNE(**params)


def _kpca(params: dict):
    from pyod.models.kpca import KPCA
    return KPCA(**params)


def _loda(params: dict):
    from pyod.models.loda import LODA
    return LODA(**params)


def _mcd(params: dict):
    from pyod.models.mcd import MCD
    return MCD(**params)


def _qmcd(params: dict):
    from pyod.models.qmcd import QMCD
    return QMCD(**params)


def _rgraph(params: dict):
    from pyod.models.rgraph import RGraph
    return RGraph(**params)


def _cblof(params: dict):
    from pyod.models.cblof import CBLOF
    return CBLOF(**params)


_CONSTRUCTORS = {
    "iforest": _iforest,
    "hbos": _hbos,
    "ocsvm": _ocsvm,
    "pca": _pca,
    "copod": _copod,
    "ecod": _ecod,
    "gmm": _gmm,
    "inne": _inne,
    "kpca": _kpca,
    "loda": _loda,
    "mcd": _mcd,
    "qmcd": _qmcd,
    "rgraph": _rgraph,
    "cblof": _cblof,
}


def check_detector_name(name: Any) -> str:
    if not isinstance(name, str) or name not in _CONSTRUCTORS:
        raise ValueError(f"unknown detector {name!r}; allowed: {', '.join(DETECTOR_NAMES)}")
    return name


def create_detector(name: str, params: dict | None = None):
    """Build an unfitted PyOD detector from the hardcoded registry. May raise ImportError (PyOD missing)."""
    check_detector_name(name)
    if params is None:
        params = {}
    if not isinstance(params, dict) or not all(isinstance(key, str) for key in params):
        raise ValueError("detector params must be an object with string keys")
    return _CONSTRUCTORS[name](dict(params))
