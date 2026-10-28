"""Execution boundary: checked before every scan request, outside any scanner tool."""

from .boundary import MAX_SCAN_REQUESTS, SCOPE_METHODS, guarded_read, read_record

__all__ = ["MAX_SCAN_REQUESTS", "SCOPE_METHODS", "guarded_read", "read_record"]
