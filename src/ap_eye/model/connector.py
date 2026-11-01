"""Common model connector: pick one backend, send only the summary, never raise.

``analyze_anomaly`` turns a traffic anomaly into a model *explanation*. It mirrors the analyzer
contract's failure model: a backend that is not connected, times out or errors becomes an
``unavailable``/``error`` result with ``explanation=None``, so first-pass analysis and the active
scan keep working when no model is available.

The backend is injectable, so tests run without a live model. ``default_backend`` builds one from
``config.json`` (Ollama for now); other backends (a free hosted API, etc.) can be added later
without changing callers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Protocol

from .contract import build_summary, make_result, render_prompt

_CONFIG_PATH = Path(__file__).with_name("config.json")


class ModelUnavailable(Exception):
    """The model is not configured, disabled, unreachable or timed out."""


class ModelBackend(Protocol):
    """A model slot: a name and a text-in/text-out call. Raise ModelUnavailable when unreachable."""

    name: str

    def generate(self, system: str, user: str) -> str: ...


def load_config(path: str | Path | None = None) -> dict:
    """Read and validate the connector config (which backend, model, endpoint, data scope)."""
    config = json.loads(Path(path or _CONFIG_PATH).read_text(encoding="utf-8"))
    if config.get("backend") not in ("ollama",):
        raise ValueError("config.backend must be 'ollama' for now")
    if config.get("data_scope") not in ("summary",):
        raise ValueError("config.data_scope must be 'summary'")
    for key in ("model", "endpoint"):
        if not isinstance(config.get(key), str) or not config[key]:
            raise ValueError(f"config.{key} must be a non-empty string")
    timeout = config.get("timeout_seconds")
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        raise ValueError("config.timeout_seconds must be a positive number")
    return config


def default_backend(config: dict | None = None) -> ModelBackend:
    """Build the configured backend. Import stays local so tests need no backend dependency."""
    config = config or load_config()
    from .backends.ollama import OllamaBackend
    return OllamaBackend(model=config["model"], endpoint=config["endpoint"],
                         timeout_seconds=config["timeout_seconds"],
                         temperature=config.get("temperature", 0.2),
                         max_output_tokens=config.get("max_output_tokens", 300))


def analyze_anomaly(anomaly: dict, *, backend: ModelBackend | None = None,
                    config: dict | None = None,
                    backend_factory: Callable[[dict], ModelBackend] = default_backend) -> dict:
    """Explain one anomaly with the model. Never raises; returns a connector result dict."""
    config = config or load_config()
    data_scope = config["data_scope"]
    try:
        summary = build_summary(anomaly, data_scope=data_scope)
    except ValueError as error:
        return make_result("error", error=f"invalid anomaly: {error}")
    try:
        backend = backend or backend_factory(config)
    except ModelUnavailable as reason:
        return make_result("unavailable", sent=summary, error=str(reason) or "model not connected")
    except Exception as failure:  # noqa: BLE001 - backend construction must not crash the pipeline
        return make_result("error", sent=summary, error=f"{type(failure).__name__}: {failure}")
    system, user = render_prompt(summary)
    try:
        text = backend.generate(system, user)
    except ModelUnavailable as reason:
        return make_result("unavailable", model=backend.name, sent=summary,
                           error=str(reason) or "model unreachable")
    except Exception as failure:  # noqa: BLE001 - any model failure becomes an error result
        return make_result("error", model=backend.name, sent=summary,
                           error=f"{type(failure).__name__}: {failure}")
    if not isinstance(text, str) or not text.strip():
        return make_result("error", model=backend.name, sent=summary,
                           error="model returned an empty response")
    return make_result("ok", model=backend.name, explanation=text.strip(), sent=summary)
