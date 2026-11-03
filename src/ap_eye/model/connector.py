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


def analyze_anomaly(anomaly: dict, *, backend: ModelBackend | None = None,
                    config: dict | None = None,
                    backend_factory: Callable[[dict], ModelBackend] = default_backend) -> dict:
    """Explain one anomaly with the model. Never raises; returns a connector result dict."""
    # 설정 오류(파일 없음·필수 항목 누락·원격 endpoint)도 예외가 아니라 "분석 불가"로 (point 3)
    if config is None:
        try:
            config = load_config()
        except Exception as failure:  # noqa: BLE001 - a bad config must not crash the pipeline
            return make_result("unavailable", error=f"설정을 읽을 수 없음: {type(failure).__name__}: {failure}")
    scope = config.get("data_scope", "summary")
    # 자료 부족/비활성 구간은 설명하지 않음 — 실제 이상 징후와 구분 (point 5)
    first_pass = anomaly.get("status") if isinstance(anomaly, dict) else None
    if first_pass in ("insufficient_baseline", "insufficient_data", "disabled"):
        return make_result("skipped", transfer_policy=scope,
                           error=f"1차 분석 {first_pass}: 자료 부족/비활성이라 설명 생략")
    try:
        summary = build_summary(anomaly, data_scope=scope)
    except ValueError as error:
        return make_result("error", transfer_policy=scope, error=f"invalid anomaly: {error}")
    # 이상도 아니고 발동 규칙도 없으면 설명할 것이 없음 (point 5)
    if not (anomaly.get("alert") or anomaly.get("anomalous")) and not summary["suspected_rules"]:
        return make_result("skipped", transfer_policy=scope, error="이상 징후 아님(발동 규칙 없음) — 설명 생략")
    try:
        backend = backend or backend_factory(config)
    except ModelUnavailable as reason:
        return make_result("unavailable", transfer_policy=scope, error=str(reason) or "model not connected")
    except Exception as failure:  # noqa: BLE001 - backend construction must not crash the pipeline
        return make_result("error", transfer_policy=scope, error=f"{type(failure).__name__}: {failure}")
    system, user = render_prompt(summary)
    try:
        text = backend.generate(system, user)
    except ModelUnavailable as reason:
        return make_result("unavailable", model=backend.name, transfer_policy=scope,
                           error=str(reason) or "model unreachable")
    except Exception as failure:  # noqa: BLE001 - any model failure becomes an error result
        return make_result("error", model=backend.name, transfer_policy=scope,
                           error=f"{type(failure).__name__}: {failure}")
    if not isinstance(text, str) or not text.strip():
        return make_result("error", model=backend.name, transfer_policy=scope,
                           error="model returned an empty response")
    return make_result("ok", model=backend.name, explanation=text.strip(), transfer_policy=scope)
