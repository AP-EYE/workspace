"""Allowed PyOD detector registry (#175).

Only the names listed in ``DETECTOR_NAMES`` can be built. A name or class path taken from user
configuration is never imported or executed; unknown names are rejected.
PyOD is imported lazily so importing this module never requires PyOD.
"""

from __future__ import annotations

from typing import Any

DETECTOR_NAMES = ("iforest", "hbos", "ocsvm", "pca", "copod", "ecod")

# KNN and LOF are deliberately NOT in this registry. Their skops untrusted-types sets are data/hyperparameter-dependent
# (LOF wraps sklearn nearest-neighbors: brute-force fallback on tiny data gives only the PyOD class, but 60x3 data
# adds EuclideanDistance64 + KDTree). KNN's set is hyperparameter-dependent:
# metric='euclidean' adds sklearn.metrics._dist_metrics.EuclideanDistance64 while metric='manhattan' adds
# ManhattanDistance64 instead; algorithm='auto'/'kd_tree' adds sklearn.neighbors._kd_tree.KDTree while
# 'ball_tree' adds BallTree instead. One fixed allowlist tuple would either reject valid admin-trained KNN
# models or be widened to a union of types never verified together. Revisit only with a per-config allowlist.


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


_CONSTRUCTORS = {
    "iforest": _iforest,
    "hbos": _hbos,
    "ocsvm": _ocsvm,
    "pca": _pca,
    "copod": _copod,
    "ecod": _ecod,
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
