"""Ollama backend: a local model over the Ollama HTTP API (stdlib only, no extra dependency).

Local-first by design (architecture 5): the summary never leaves the machine. If Ollama is not
running, the model is missing, or the call times out, ``generate`` raises ``ModelUnavailable`` so
the connector degrades to "분석 불가" instead of breaking the run.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..connector import (ModelCallReply, ModelResponseError, ModelUnavailable,
                         safe_model_usage, validate_local_endpoint)

# Shared by tool selection and judgment so Ollama keeps one loaded context. #312: an 8192 window let
# ~7.8k-token session prompts leave only a few hundred output tokens and the reply was cut off.
NUM_CTX = 16384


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
        return self._generate(system, user)

    def generate_structured(self, system: str, user: str, schema: dict) -> str:
        return self._generate(system, user, schema=schema)

    def generate_structured_result(self, system: str, user: str, schema: dict) -> ModelCallReply:
        return self._generate_result(system, user, schema=schema)

    def select_tool(self, tool: dict) -> dict:
        """One bounded native tool-selection call. Never execute model-provided commands."""
        endpoint = validate_local_endpoint(self.endpoint)
        payload = {'model': self.model, 'stream': False, 'think': False, 'tools': [tool],
            'messages': [{'role': 'system', 'content': 'Retrieve the current analysis session using the provided read-only tool. Call it exactly once with no arguments. Do not judge authorization yet.'},
                         {'role': 'user', 'content': 'Read the ES session for this analysis.'}],
            # Share the judgment runner's context size; alternating sizes reloads
            # the local model and can exhaust the bounded tool-selection timeout.
            'options': {'temperature': 0, 'num_predict': 256, 'num_ctx': NUM_CTX}}
        request = urllib.request.Request(f'{endpoint}/api/chat', data=json.dumps(payload).encode(),
            headers={'Content-Type': 'application/json'}, method='POST')
        body = self._open(request, self.timeout_seconds)
        self._content(body)  # Reject transport errors and truncation, even for tool calls.
        return body.get('message', {})

    def _generate(self, system: str, user: str, *, schema: dict | None = None) -> str:
        return self._generate_result(system, user, schema=schema).text

    def _generate_result(self, system: str, user: str, *, schema: dict | None = None) -> ModelCallReply:
        # Validate at the network boundary too, including directly supplied configs.
        endpoint = validate_local_endpoint(self.endpoint)
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "options": {"temperature": self.temperature, "num_predict": self.max_output_tokens},
        }
        if schema is not None:
            payload['format'] = schema
            payload['think'] = False
            payload['options']['num_ctx'] = NUM_CTX
        request = urllib.request.Request(
            f"{endpoint}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        body = self._open(request, self.timeout_seconds)
        text = self._content(body)
        return ModelCallReply(text=text, usage=safe_model_usage({
            'input_tokens': body.get('prompt_eval_count') if isinstance(body, dict) else None,
            'output_tokens': body.get('eval_count') if isinstance(body, dict) else None,
        }))

    @staticmethod
    def _open(request: urllib.request.Request, timeout: float) -> dict:
        """Send one request without proxies or redirects; map failures to fixed codes."""
        # Never inherit environment/system proxies or follow a model-server redirect.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            # 서버는 떠 있고 HTTP로 거절함(예: 모델 미설치 404, 내부 오류 500). 리다이렉트는 따르지 않는다
            code = "model_unreachable" if 300 <= error.code < 400 else "model_error"
            raise ModelUnavailable(f"Ollama HTTP {error.code}", code=code) from error
        except TimeoutError as error:
            raise ModelUnavailable("Ollama timed out", code="model_timeout") from error
        except urllib.error.URLError as error:
            code = "model_timeout" if isinstance(error.reason, TimeoutError) else "model_unreachable"
            raise ModelUnavailable("Ollama unreachable", code=code) from error
        except OSError as error:
            raise ModelUnavailable("Ollama unreachable", code="model_unreachable") from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ModelUnavailable("Ollama returned invalid JSON", code="invalid_model_response") from error

    @staticmethod
    def _content(body: dict) -> str:
        """Pull the text out of an Ollama reply, rejecting errors and *truncated* replies.

        A reply cut off by the token limit (``done_reason == "length"``) or not finished
        (``done`` is False) is not a valid explanation, so it must not be returned as success.
        """
        if not isinstance(body, dict):
            raise ModelUnavailable("Ollama reply is not an object", code="invalid_model_response")
        if "error" in body:
            raise ModelUnavailable("Ollama returned an error", code="model_error")
        reason = body.get("done_reason")
        if body.get("done") is False or reason == "length":
            raise ModelResponseError(f"model response was truncated (done_reason={reason})",
                                     code="response_truncated")
        message = body.get("message")
        return message.get("content", "") if isinstance(message, dict) else ""
