"""Azure OpenAI Responses transport for the categorical stage2 prompt."""

import json
import os
import re
from urllib import error, request

from ..connector import ModelCallReply, ModelResponseError, ModelUnavailable, safe_model_usage
from .ollama import _NoRedirect

BACKEND = 'azure_openai'
API_KEY_ENV = 'AP_EYE_STAGE2_AZURE_API_KEY'
_ENDPOINT = re.compile(r'https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.'
                       r'(?:openai\.azure\.com|services\.ai\.azure\.com)/?')
_DEPLOYMENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
_MAX_ENVELOPE_BYTES = 512 * 1024


def validate_azure_endpoint(endpoint: str) -> str:
    if not isinstance(endpoint, str) or not _ENDPOINT.fullmatch(endpoint):
        raise ValueError('expected an Azure OpenAI HTTPS resource origin')
    return endpoint.rstrip('/')


def validate_azure_deployment(value: str) -> None:
    if not isinstance(value, str) or not _DEPLOYMENT.fullmatch(value):
        raise ValueError('expected an Azure OpenAI deployment name')


class AzureOpenAIBackend:
    def __init__(self, *, model, endpoint, timeout_seconds, temperature, max_output_tokens):
        validate_azure_deployment(model)
        self.model = model
        self.endpoint = validate_azure_endpoint(endpoint)
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens

    def generate_structured(self, system: str, user: str, schema: dict) -> str:
        return self.generate_structured_result(system, user, schema).text

    def generate_structured_result(self, system: str, user: str, schema: dict) -> ModelCallReply:
        endpoint = validate_azure_endpoint(self.endpoint)
        key = os.environ.get(API_KEY_ENV, '').strip()
        if not key or any(not 33 <= ord(character) <= 126 for character in key):
            raise ModelUnavailable(code='config_invalid')
        payload = {
            'model': self.model,
            'input': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
            'text': {'format': {'type': 'json_schema', 'name': 'ap_eye_stage2', 'strict': True, 'schema': schema}},
            'max_output_tokens': self.max_output_tokens,
            'temperature': self.temperature,
            'store': False,
        }
        call = request.Request(f'{endpoint}/openai/v1/responses',
                               data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                               headers={'Content-Type': 'application/json', 'api-key': key}, method='POST')
        opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(call, timeout=self.timeout_seconds) as response:
                raw = response.read(_MAX_ENVELOPE_BYTES + 1)
        except error.HTTPError as exc:
            code = 'model_unreachable' if 300 <= exc.code < 400 else 'model_error'
            raise ModelUnavailable(code=code) from None
        except (TimeoutError, error.URLError) as exc:
            timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, 'reason', None), TimeoutError)
            raise ModelUnavailable(code='model_timeout' if timed_out else 'model_unreachable') from None
        except OSError:
            raise ModelUnavailable(code='model_unreachable') from None
        if len(raw) > _MAX_ENVELOPE_BYTES:
            raise ModelResponseError(code='stage2_response_too_large')
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise ModelUnavailable(code='invalid_model_response') from None
        text = _response_text(body)
        usage = body.get('usage') if isinstance(body, dict) else None
        input_details = usage.get('input_tokens_details') if isinstance(usage, dict) else None
        output_details = usage.get('output_tokens_details') if isinstance(usage, dict) else None
        return ModelCallReply(text=text, usage=safe_model_usage({
            'input_tokens': usage.get('input_tokens') if isinstance(usage, dict) else None,
            'output_tokens': usage.get('output_tokens') if isinstance(usage, dict) else None,
            'cached_input_tokens': input_details.get('cached_tokens') if isinstance(input_details, dict) else None,
            'reasoning_tokens': output_details.get('reasoning_tokens') if isinstance(output_details, dict) else None,
        }))


def _response_text(body: dict) -> str:
    if not isinstance(body, dict):
        raise ModelUnavailable(code='invalid_model_response')
    if body.get('status') == 'incomplete':
        details = body.get('incomplete_details')
        if isinstance(details, dict) and details.get('reason') == 'max_output_tokens':
            raise ModelResponseError(code='response_truncated')
        raise ModelResponseError(code='backend_error')
    if body.get('status') != 'completed' or body.get('error'):
        raise ModelUnavailable(code='model_error')
    output = body.get('output')
    if not isinstance(output, list) or len(output) != 1 or not isinstance(output[0], dict):
        raise ModelUnavailable(code='invalid_model_response')
    message = output[0]
    content = message.get('content')
    if (message.get('type') != 'message' or message.get('role') != 'assistant'
            or message.get('status') != 'completed' or not isinstance(content, list)
            or len(content) != 1 or not isinstance(content[0], dict)):
        raise ModelUnavailable(code='invalid_model_response')
    part = content[0]
    if part.get('type') == 'refusal':
        raise ModelResponseError(code='backend_error')
    if part.get('type') != 'output_text' or not isinstance(part.get('text'), str):
        raise ModelUnavailable(code='invalid_model_response')
    return part['text']
