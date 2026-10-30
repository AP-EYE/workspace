"""Execution boundary: checked before every scan request, outside any scanner tool."""

from .boundary import ScanBoundary, ScopeDenied

__all__ = ["ScanBoundary", "ScopeDenied"]
