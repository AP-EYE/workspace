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

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import urlsplit, urlunsplit

from .contract import DATA_SCOPES, ERROR_CODES, build_summary, clean_explanation, make_result, render_prompt

_CONFIG_PATH = Path(__file__).with_name("config.json")

#: Only loopback endpoints are allowed, so the summary cannot leave this machine via a misconfigured
#: address or proxy (데이터 외부 반출 방지). An external backend would be a different `backend` type.
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}

_MAX_RECORDED_TOKENS = 1_000_000_000
_USAGE_KEYS = ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens")


@dataclass(frozen=True)
class ModelCallReply:
    """One model reply plus an immutable, numeric-only usage snapshot.

    Backends keep returning strings through their existing methods. Stage2 may use
    an optional result method to collect only these reviewed counters; provider
    envelopes, request identifiers and response text are never part of telemetry.
    """

    text: str
    usage: tuple[tuple[str, int], ...] = ()


def safe_model_usage(values: dict | None) -> tuple[tuple[str, int], ...]:
    """Return a deterministic whitelist of plausible token counters."""
    if not isinstance(values, dict):
        return ()
    result = []
    for key in _USAGE_KEYS:
        value = values.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_RECORDED_TOKENS:
            result.append((key, value))
    return tuple(result)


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
    return validate_config(json.loads(Path(path or _CONFIG_PATH).read_text(encoding="utf-8")))


def validate_config(config: dict) -> dict:
    """Check a connector config. Used for the file and for configs callers pass in directly."""
    if not isinstance(config, dict):
        raise ValueError("config must be an object")
    if config.get("backend") not in ("ollama",):
        raise ValueError("config.backend must be 'ollama' for now")
    if config.get("data_scope") not in DATA_SCOPES:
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
    ``ollama list``). It is used only when the backend runs that same configured model, so an
    injected backend for another model never inherits it.
    """
    config = config or {}
    name = getattr(backend, "model", None) or getattr(backend, "name", None) or config.get("model")
    version = config.get("model_version")
    if not isinstance(version, str) or not version or name != config.get("model"):
        version = None
    return name, version


def _code(reason: Exception, status: str, default: str) -> str:
    """Use the exception's code only if it is a documented code for this status."""
    code = getattr(reason, "code", None)
    return code if code in ERROR_CODES[status] else default


def analyze_anomaly(anomaly: dict, *, analysis_id: str | int | None = None,
                    backend: ModelBackend | None = None, config: dict | None = None,
                    backend_factory: Callable[[dict], ModelBackend] = default_backend) -> dict:
    """Explain one anomaly with the model. Never raises; returns a #107-shaped result dict.

    ``analysis_id`` is the evaluation record ID (#107 3절); it is echoed back unchanged so the
    caller can attach the explanation to that evaluation.
    """
    valid_id = analysis_id is None or (isinstance(analysis_id, (str, int)) and not isinstance(analysis_id, bool))
    # 결과마다 같은 값(모델·버전·전송 범위)을 한곳에서 채운다
    context = {"model": None, "model_version": None, "transfer_policy": None}

    def result(status: str, error_code: str | None = None, explanation: str | None = None) -> dict:
        return make_result(status, analysis_id=analysis_id if valid_id else None,
                           explanation=explanation, error_code=error_code, **context)

    # 설정 오류(파일 없음·필수 항목 누락·원격 endpoint·잘못된 범위)는 파일로 읽든 직접 넘기든
    # 같은 검사를 거쳐 "분석 불가"(unavailable/config_invalid)로 남긴다
    try:
        config = load_config() if config is None else validate_config(config)
    except Exception:  # noqa: BLE001 - a bad config must not crash the pipeline
        return result("unavailable", "config_invalid")
    context["model"], context["model_version"] = _model_identity(backend, config)
    if not valid_id:
        return result("error", "invalid_input")
    scope = config["data_scope"]
    context["transfer_policy"] = scope
    # 자료 부족/비활성 구간은 설명하지 않음 — 실제 이상 징후와 구분 (point 5)
    first_pass = anomaly.get("status") if isinstance(anomaly, dict) else None
    if first_pass in ("insufficient_baseline", "insufficient_data", "disabled"):
        return result("skipped", f"skipped_{first_pass}")
    try:
        summary = build_summary(anomaly, data_scope=scope)
    except ValueError:
        return result("error", "invalid_input")
    # 보낼 관측값·기준값이 없으면 모델이 근거 없이 지어내므로 부르지 않는다
    if not summary["suspected_rules"]:
        alert = anomaly.get("alert") or anomaly.get("anomalous")
        return result("skipped", "skipped_no_signals" if alert else "skipped_no_alert")
    try:
        backend = backend or backend_factory(config)
    except ModelUnavailable as reason:
        return result("unavailable", _code(reason, "unavailable", "model_unreachable"))
    except Exception:  # noqa: BLE001 - backend construction must not crash the pipeline
        return result("error", "backend_error")
    context["model"], context["model_version"] = _model_identity(backend, config)
    try:
        system, user = render_prompt(summary)
    except Exception:  # noqa: BLE001 - 설명할 수 없는 값이 와도 예외 대신 결과로 남긴다 (#143 리뷰)
        return result("error", "invalid_input")
    try:
        text = backend.generate(system, user)
    except ModelUnavailable as reason:
        return result("unavailable", _code(reason, "unavailable", "model_unreachable"))
    except ModelResponseError as reason:
        return result("error", _code(reason, "error", "backend_error"))
    except Exception:  # noqa: BLE001 - any model failure becomes an error result
        return result("error", "backend_error")
    text = clean_explanation(text) if isinstance(text, str) else ""
    if not text:
        return result("error", "empty_response")
    return result("ok", explanation=text)
