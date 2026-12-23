"""Model-selected MCP session lookup, before the final constrained judgment."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import hashlib
import json
import os
import sys
from time import perf_counter

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ap_eye.collector.masking import STAGE2_PREFIX_PREVIEWS_ENV
from ap_eye.model.backends.ollama import OllamaBackend
from ap_eye.model.connector import ModelResponseError, ModelUnavailable
from ap_eye.model.stage2 import prepare_input, validate_stage2_config, session_budget
from ap_eye.screening.ownership import ANY_CONFIG, Ownership

_FROM_ENV = object()


class MCPContextError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _nested_model_failure(error):
    """Find model transport failures wrapped by the stdio client's task group."""
    if isinstance(error, (ModelUnavailable, ModelResponseError)):
        return error
    # ExceptionGroup is built in only on Python 3.11+. Reading its stable
    # exceptions attribute also keeps the documented Python 3.10 path safe.
    for nested in getattr(error, 'exceptions', ()):
        failure = _nested_model_failure(nested)
        if failure is not None:
            return failure
    return None


async def _read(request_id, backend, trace, budget, *, timeout_seconds=90, ownership=_FROM_ENV,
                evidence_config=ANY_CONFIG):
    env = {key: os.environ[key] for key in ('PATH', 'PYTHONPATH', 'ES_HOST', 'ES_PASSWORD', 'ES_API_KEY',
                                          STAGE2_PREFIX_PREVIEWS_ENV)
           if key in os.environ}
    if ownership is _FROM_ENV:
        if 'AP_EYE_OWNERSHIP' in os.environ:
            env['AP_EYE_OWNERSHIP'] = os.environ['AP_EYE_OWNERSHIP']
    elif ownership is not None:
        parsed = ownership if isinstance(ownership, Ownership) else Ownership(ownership)
        env['AP_EYE_OWNERSHIP_JSON'] = json.dumps(parsed.to_dict(), ensure_ascii=False, separators=(',', ':'))
    if evidence_config is not ANY_CONFIG:
        env['AP_EYE_OWNERSHIP_EVIDENCE_JSON'] = json.dumps(evidence_config)
    env['AP_EYE_MCP_ANCHOR'] = request_id
    env['AP_EYE_MCP_BUDGET'] = str(budget)
    params = StdioServerParameters(command=sys.executable, args=['-m', 'ap_eye.collector.es_mcp'], env=env)
    # This server is local stdio, not a listening network service. The model has no command control.
    # Model loading and inference share the configured local-model deadline.
    # Keep a separate minute for the bounded read-only MCP exchange.
    with anyio.fail_after(timeout_seconds):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=60)) as session:
                initialized = await session.initialize()
                trace['protocol'] = initialized.protocolVersion
                listed = await session.list_tools()
                tool = next((t for t in listed.tools if t.name == 'read_session'), None)
                if tool is None:
                    trace['status'] = 'mcp_unavailable'
                    raise MCPContextError('mcp_unavailable')
                trace['context_model_calls'] = 1
                message = await anyio.to_thread.run_sync(lambda: backend.select_tool({
                    'type': 'function', 'function': {'name': tool.name,
                    'description': tool.description, 'parameters': tool.inputSchema}}))
                calls = message.get('tool_calls', [])
                if not calls:
                    trace['status'] = 'mcp_not_called'
                    raise MCPContextError('mcp_not_called')
                if (len(calls) != 1 or calls[0].get('function', {}).get('name') != 'read_session'
                        or calls[0]['function'].get('arguments') != {}):
                    trace['status'] = 'mcp_invalid_call'
                    raise MCPContextError('mcp_invalid_call')
                trace['tool'] = 'read_session'
                result = await session.call_tool('read_session', arguments={})
                if result.isError:
                    trace['status'] = 'mcp_unavailable'
                    raise MCPContextError('mcp_unavailable')
                data = result.structuredContent
                if data is None:
                    data = json.loads(next(c.text for c in result.content if c.type == 'text'))
                trace['search_calls'] = data.get('search_calls', 0)
                if data.get('status') != 'ok':
                    trace['status'] = ('mcp_collection_failed' if data.get('error_code') == 'collection_failed'
                                       else 'mcp_empty' if data.get('status') == 'empty' else 'mcp_unavailable')
                    raise MCPContextError(trace['status'])
                summary = data['session']
                trace.update(status='ok', result_sha256=hashlib.sha256(
                    json.dumps(summary, sort_keys=True).encode()).hexdigest(),
                    events=len(summary['events']), limits=data['limits'])
                return summary


def enrich(prepared, request_id, config, trace, *, backend=None, ownership=_FROM_ENV,
           evidence_config=ANY_CONFIG):
    started = perf_counter()
    trace.update(status='running', transport='stdio', context_model_calls=0)
    try:
        config = validate_stage2_config(config)
        backend = backend or OllamaBackend(model=config['model'], endpoint=config['endpoint'],
            timeout_seconds=config['timeout_seconds'], max_output_tokens=256, temperature=0)
        summary = asyncio.run(_read(request_id, backend, trace, session_budget(
            {'status': 'ok', 'decision': prepared['first_stage_state']}, evidence=prepared['evidence']),
            timeout_seconds=config['timeout_seconds'] + 60, ownership=ownership, evidence_config=evidence_config))
        return prepare_input({'status': 'ok', 'decision': prepared['first_stage_state']},
                             evidence=prepared['evidence'], session=summary)
    except MCPContextError as error:
        trace.update(status=error.code)
        raise
    except (ModelUnavailable, ModelResponseError) as error:
        trace.update(status=error.code)
        raise MCPContextError(error.code) from None
    except Exception as error:
        failure = _nested_model_failure(error)
        if failure is not None:
            trace.update(status=failure.code)
            raise MCPContextError(failure.code) from None
        code = trace['status'] if trace.get('status', '').startswith('mcp_') else 'mcp_unavailable'
        trace.update(status=code)
        raise MCPContextError(code) from None
    finally:
        trace['elapsed_seconds'] = round(perf_counter() - started, 3)
