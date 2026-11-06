"""Common model connector (architecture 5): explain traffic anomalies with one model.

The connector sends only an allowlisted numeric summary (no raw bodies, auth or object ids),
keeps the model's explanation separate from the BOLA verdict, and degrades to "분석 불가"
when no model is available. The default backend is local (Ollama).
"""

from .connector import ModelResponseError, ModelUnavailable, analyze_anomaly, default_backend, load_config
from .contract import ERROR_CODES, build_summary, make_result, render_prompt, separate_fields

__all__ = [
    "analyze_anomaly",
    "build_summary",
    "default_backend",
    "load_config",
    "make_result",
    "render_prompt",
    "separate_fields",
    "ModelUnavailable",
    "ModelResponseError",
    "ERROR_CODES",
]
