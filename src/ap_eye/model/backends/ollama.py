"""Ollama backend: a local model over the Ollama HTTP API (stdlib only, no extra dependency).

Local-first by design (architecture 5): the summary never leaves the machine. If Ollama is not
running, the model is missing, or the call times out, ``generate`` raises ``ModelUnavailable`` so
the connector degrades to "분석 불가" instead of breaking the run.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..connector import ModelUnavailable, validate_local_endpoint


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class OllamaBackend:
    """Call a local Ollama chat model. One request, no streaming, bounded by a timeout."""

    def __init__(self, *, model: str, endpoint: str = "http://localhost:11434",
                 timeout_seconds: float = 60, temperature: float = 0.2,
                 max_output_tokens: int = 300) -> None:
        self.model = model
        self.endpoint = validate_local_endpoint(endpoint)
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.name = f"ollama:{model}"

    def generate(self, system: str, user: str) -> str:
        # Validate at the network boundary too, including directly supplied configs.
        endpoint = validate_local_endpoint(self.endpoint)
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "options": {"temperature": self.temperature, "num_predict": self.max_output_tokens},
        }
        request = urllib.request.Request(
            f"{endpoint}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # Never inherit environment/system proxies or follow a model-server redirect.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ModelUnavailable(f"Ollama unreachable at {self.endpoint}: {error}") from error
        except json.JSONDecodeError as error:
            raise ModelUnavailable(f"Ollama returned invalid JSON: {error}") from error
        return self._content(body)

    @staticmethod
    def _content(body: dict) -> str:
        """Pull the text out of an Ollama reply, rejecting errors and *truncated* replies.

        A reply cut off by the token limit (``done_reason == "length"``) or not finished
        (``done`` is False) is not a valid explanation, so it must not be returned as success.
        """
        if "error" in body:
            raise ModelUnavailable(f"Ollama error: {body['error']}")
        reason = body.get("done_reason")
        if body.get("done") is False or reason == "length":
            raise ValueError(f"model response was truncated (done_reason={reason})")
        return body.get("message", {}).get("content", "")
