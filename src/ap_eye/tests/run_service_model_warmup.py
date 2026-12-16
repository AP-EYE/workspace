"""Load and verify the integrated service's local model before starting the full stack."""
from __future__ import annotations

import json
import os
from pathlib import Path

from ap_eye.model.backends.azure_openai import BACKEND as AZURE_BACKEND
from ap_eye.model.backends.ollama import NUM_CTX, OllamaBackend
from ap_eye.model.connector import ModelResponseError, ModelUnavailable
from ap_eye.model.stage2 import load_stage2_config

TOOL = {
    'type': 'function',
    'function': {
        'name': 'read_session',
        'description': 'Read the current analysis session from the local Elasticsearch MCP tool.',
        'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },
}


def warm(config=None, backend=None) -> dict:
    config = load_stage2_config() if config is None else config
    if config['backend'] == AZURE_BACKEND:
        return {'status': 'skipped', 'backend': AZURE_BACKEND}
    backend = backend or OllamaBackend(
        model=config['model'], endpoint=config['endpoint'], timeout_seconds=config['timeout_seconds'],
        max_output_tokens=256, temperature=0,
    )
    message = backend.select_tool(TOOL)
    calls = message.get('tool_calls', [])
    if (len(calls) != 1 or calls[0].get('function', {}).get('name') != 'read_session'
            or calls[0]['function'].get('arguments') != {}):
        raise RuntimeError('Local model warm-up did not select read_session exactly once')
    return {'status': 'ok', 'backend': 'ollama', 'model': config['model'],
            'context_tokens': NUM_CTX, 'tool': 'read_session'}


def main():
    try:
        result = warm()
    except (ModelUnavailable, ModelResponseError) as error:
        raise SystemExit(f'Local model warm-up failed: {error.code}') from None
    gate = os.environ.get('AP_EYE_STAGE2_WORKER_GATE', '').strip()
    if gate:
        Path(gate).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
