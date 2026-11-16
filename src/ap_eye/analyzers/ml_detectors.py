"""Allowed PyOD detector registry (#175).

Only the names listed in ``DETECTOR_NAMES`` can be built. A name or class path taken from user
configuration is never imported or executed; unknown names are rejected.
PyOD is imported lazily so importing this module never requires PyOD.
"""

from __future__ import annotations

from typing import Any

DETECTOR_NAMES = ("iforest", "hbos")


def _iforest(params: dict):
    from pyod.models.iforest import IForest
    return IForest(**params)


def _hbos(params: dict):
    from pyod.models.hbos import HBOS
    return HBOS(**params)


_CONSTRUCTORS = {"iforest": _iforest, "hbos": _hbos}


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
