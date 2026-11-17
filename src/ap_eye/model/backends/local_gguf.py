"""Local GGUF backend: one fixed GGUF file read on the CPU through ``llama_cpp.Llama``.

No server, no network, no download. The file path is given explicitly; a missing file or a
missing ``llama_cpp`` module becomes ``ModelUnavailable`` (never a fallback to another model).
The generated text is an explanation only, not an authorization verdict.
"""

from __future__ import annotations

import re
import math
from pathlib import Path
from typing import Any, Callable

from ..connector import ModelResponseError, ModelUnavailable

#: Hard cap on generated tokens (same ceiling as ``config.json``'s max_output_tokens).
MAX_TOKENS_LIMIT = 600
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


class LocalGGUFBackend:
    """Explain with a local GGUF model. Loads lazily on the first ``generate``; ``close()`` frees it."""

    def __init__(self, model_path: str | Path, *, max_tokens: int = 300, temperature: float = 0.2,
                 n_ctx: int = 2048, n_threads: int | None = None, no_think: bool = True,
                 llama_factory: Callable[..., Any] | None = None) -> None:
        if "://" in str(model_path) or str(model_path).startswith(("\\\\", "//")):
            raise ValueError("model_path must be a local file path")
        path = Path(model_path)
        if path.suffix.lower() != ".gguf":
            raise ValueError("model_path must be a .gguf file")
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or not 1 <= max_tokens <= MAX_TOKENS_LIMIT:
            raise ValueError(f"max_tokens must be an integer from 1 to {MAX_TOKENS_LIMIT}")
        if type(n_ctx) is not int or not 256 <= n_ctx <= 8192:
            raise ValueError("n_ctx must be an integer from 256 to 8192")
        if n_threads is not None and (type(n_threads) is not int or not 1 <= n_threads <= 256):
            raise ValueError("n_threads must be a positive bounded integer")
        if type(temperature) not in (int, float) or not math.isfinite(temperature) or not 0 <= temperature <= 2:
            raise ValueError("temperature must be finite and between 0 and 2")
        self.model_path = path
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.n_ctx = n_ctx
        self.n_threads = n_threads
        self.no_think = no_think  # Qwen3 soft switch: no <think> block eating the token budget
        self.model = path.stem
        self.name = f"local-gguf:{path.stem}"
        self._factory = llama_factory
        self._llm: Any = None
        self._closed = False

    def _load(self) -> Any:
        if self._closed:
            raise ModelUnavailable("backend is closed", code="model_unreachable")
        if self._llm is not None:
            return self._llm
        if not self.model_path.is_file():
            raise ModelUnavailable("GGUF file not found", code="model_unreachable")
        factory = self._factory
        if factory is None:
            try:
                from llama_cpp import Llama as factory
            except ImportError as error:
                raise ModelUnavailable("llama_cpp is not installed", code="model_unreachable") from error
        try:
            # CPU only (n_gpu_layers=0); Llama(model_path=...) reads the file and never downloads.
            self._llm = factory(model_path=str(self.model_path), n_ctx=self.n_ctx, n_gpu_layers=0,
                                n_threads=self.n_threads, verbose=False)
        except Exception as error:  # noqa: BLE001 - load failure is "model unavailable", not a crash
            raise ModelUnavailable("GGUF model failed to load", code="model_error") from error
        return self._llm

    def generate(self, system: str, user: str) -> str:
        llm = self._load()
        try:
            body = llm.create_chat_completion(
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user + ("\n/no_think" if self.no_think else "")}],
                max_tokens=self.max_tokens, temperature=self.temperature)
        except Exception as error:  # noqa: BLE001
            raise ModelUnavailable("GGUF generation failed", code="model_error") from error
        try:
            choice = body["choices"][0]
            finish, content = choice.get("finish_reason"), choice["message"]["content"]
        except (KeyError, IndexError, TypeError, AttributeError) as error:
            raise ModelUnavailable("unexpected GGUF reply", code="invalid_model_response") from error
        if finish == "length":
            raise ModelResponseError("model response was truncated (finish_reason=length)",
                                     code="response_truncated")
        return _THINK.sub("", content).strip() if isinstance(content, str) else ""

    def close(self) -> None:
        """Release the model. Safe to call twice; the backend cannot be reused afterwards."""
        llm, self._llm, self._closed = self._llm, None, True
        if llm is not None and hasattr(llm, "close"):
            llm.close()

    def __enter__(self) -> "LocalGGUFBackend":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
