"""Server-owned model selection; web target configurations cannot select credentials."""
from dataclasses import dataclass, field
import os
import re

from scopeweaver_lab.model import model_lock


@dataclass(frozen=True)
class ModelSettings:
    provider: str
    model: str
    context_tokens: int
    max_output_tokens: int
    api_key: str = field(default='', repr=False, compare=False)

    @classmethod
    def from_environment(cls, *, require_key=False):
        provider = os.environ.get('AP_EYE_ARTEX_MODEL_PROVIDER', 'local')
        if provider == 'local':
            pin = model_lock()['server']
            return cls(provider, pin['alias'], pin['context_tokens'], pin['max_output_tokens'])
        if provider != 'openrouter':
            raise ValueError('Unsupported ARTEX model provider')
        model = os.environ.get('AP_EYE_ARTEX_MODEL', '')
        if not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,160}', model) or '/' not in model:
            raise ValueError('Configure AP_EYE_ARTEX_MODEL explicitly')
        try:
            tokens = int(os.environ.get('AP_EYE_ARTEX_MAX_OUTPUT_TOKENS', '1536'))
            if not 128 <= tokens <= 8192:
                raise ValueError()
        except ValueError:
            raise ValueError('Invalid ARTEX output token limit') from None
        key = os.environ.get('OPENROUTER_API_KEY', '')
        if require_key and (not key or any(c.isspace() for c in key)):
            raise ValueError('Configure OPENROUTER_API_KEY on the server')
        return cls(provider, model, 16384, tokens, key)

    def public(self):
        return {'provider': self.provider, 'model': self.model,
                'external_api': self.provider != 'local', 'max_output_tokens': self.max_output_tokens}

    def worker_config(self):
        return {'provider': 'openai', 'alias': self.model, 'base_url': 'http://127.0.0.1:11434/v1',
                'context_tokens': self.context_tokens, 'max_output_tokens': self.max_output_tokens}
