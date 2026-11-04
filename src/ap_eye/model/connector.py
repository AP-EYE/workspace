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
from urllib.parse import urlsplit, urlunsplit

from .contract import build_summary, make_result, render_prompt

_CONFIG_PATH = Path(__file__).with_name("config.json")

#: Only loopback endpoints are allowed, so the summary cannot leave this machine via a misconfigured
#: address or proxy (데이터 외부 반출 방지). An external backend would be a different `backend` type.
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def validate_local_endpoint(endpoint: str) -> str:
    """Allow only HTTP(S) loopback origins, pinning localhost without DNS."""
    if (not isinstance(endpoint, str) or not endpoint
            or any(character.isspace() or ord(character) < 32 or character == "\\" for character in endpoint)):
        raise ValueError("endpoint must be a local HTTP(S) origin")
    parsed = urlsplit(endpoint)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname not in _LOOPBACK_HOSTS
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ValueError("endpoint must be an HTTP(S) loopback origin without credentials, path or query")
    port = parsed.port
    if (port is not None and not 1 <= port <= 65535) or parsed.netloc.endswith(":"):
        raise ValueError("endpoint has an invalid port")
    host = "[::1]" if parsed.hostname == "::1" else "127.0.0.1"
    authority = host + (f":{port}" if port is not None else "")
    return urlunsplit((parsed.scheme, authority, "", "", ""))


class ModelUnavailable(Exception):
    """The model is not configured, disabled, unreachable or timed out.

    ``code`` is one of the ``unavailable`` codes in ``contract.ERROR_CODES``.
    """

    def __init__(self, message: str = "", *, code: str = "model_unreachable") -> None:
        super().__init__(message)
        self.code = code


class ModelResponseError(ValueError):
    """The model answered, but the answer cannot be used (e.g. cut off by the token limit)."""

    def __init__(self, message: str = "", *, code: str = "backend_error") -> None:
        super().__init__(message)
        self.code = code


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
    validate_local_endpoint(config["endpoint"])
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


def _model_identity(backend: object | None, config: dict | None) -> tuple[str | None, str | None]:
    """Model name and version for the result; ``None`` becomes ``unknown`` in ``make_result``.

    The version is never looked up over the network (the model server gets exactly one request
    per explanation). An operator may record it in ``config.model_version`` (e.g. the ID shown by
    ``ollama list``); otherwise it is ``unknown``.
    """
    name = getattr(backend, "model", None) or getattr(backend, "name", None)
    if name is None and config:
        name = config.get("model")
    version = config.get("model_version") if config else None
    return name, version if isinstance(version, str) and version else None


def analyze_anomaly(anomaly: dict, *, analysis_id: str | int | None = None,
                    backend: ModelBackend | None = None, config: dict | None = None,
                    backend_factory: Callable[[dict], ModelBackend] = default_backend) -> dict:
    """Explain one anomaly with the model. Never raises; returns a #107-shaped result dict.

    ``analysis_id`` is the evaluation record ID (#107 3절); it is echoed back unchanged so the
    caller can attach the explanation to that evaluation.
    """
    def result(status: str, **fields) -> dict:
        return make_result(status, analysis_id=analysis_id, **fields)

    if analysis_id is not None and (isinstance(analysis_id, bool) or not isinstance(analysis_id, (str, int))):
        analysis_id = None
        return result("error", error_code="invalid_input")
    # 설정 오류(파일 없음·필수 항목 누락·원격 endpoint)도 예외가 아니라 "분석 불가"로 (point 3)
    if config is None:
        try:
            config = load_config()
        except Exception:  # noqa: BLE001 - a bad config must not crash the pipeline
            return result("unavailable", error_code="config_invalid")
    scope = config.get("data_scope", "summary")
    model_name, model_version = _model_identity(None, config)
    # 자료 부족/비활성 구간은 설명하지 않음 — 실제 이상 징후와 구분 (point 5)
    first_pass = anomaly.get("status") if isinstance(anomaly, dict) else None
    if first_pass in ("insufficient_baseline", "insufficient_data", "disabled"):
        return result("skipped", error_code=f"skipped_{first_pass}", model=model_name, model_version=model_version,
                      transfer_policy=scope)
    try:
        summary = build_summary(anomaly, data_scope=scope)
    except ValueError:
        return result("error", error_code="invalid_input", model=model_name, model_version=model_version,
                      transfer_policy=scope)
    # 이상도 아니고 발동 규칙도 없으면 설명할 것이 없음 (point 5)
    if not (anomaly.get("alert") or anomaly.get("anomalous")) and not summary["suspected_rules"]:
        return result("skipped", error_code="skipped_no_alert", model=model_name, model_version=model_version,
                      transfer_policy=scope)
    try:
        backend = backend or backend_factory(config)
    except ModelUnavailable as reason:
        return result("unavailable", error_code=reason.code, model=model_name, model_version=model_version,
                      transfer_policy=scope)
    except ValueError:  # e.g. a directly supplied config with a non-loopback endpoint
        return result("error", error_code="config_invalid", model=model_name, model_version=model_version,
                      transfer_policy=scope)
    except Exception:  # noqa: BLE001 - backend construction must not crash the pipeline
        return result("error", error_code="backend_error", model=model_name, model_version=model_version,
                      transfer_policy=scope)
    system, user = render_prompt(summary)
    try:
        text = backend.generate(system, user)
    except ModelUnavailable as reason:
        name, version = _model_identity(backend, config)
        return result("unavailable", error_code=reason.code, model=name, model_version=version,
                      transfer_policy=scope)
    except ModelResponseError as reason:
        name, version = _model_identity(backend, config)
        return result("error", error_code=reason.code, model=name, model_version=version,
                      transfer_policy=scope)
    except Exception:  # noqa: BLE001 - any model failure becomes an error result
        name, version = _model_identity(backend, config)
        return result("error", error_code="backend_error", model=name, model_version=version,
                      transfer_policy=scope)
    name, version = _model_identity(backend, config)
    if not isinstance(text, str) or not text.strip():
        return result("error", error_code="empty_response", model=name, model_version=version,
                      transfer_policy=scope)
    return result("ok", explanation=text.strip(), model=name, model_version=version, transfer_policy=scope)
