"""One job, one read-only MCP capability. No model-supplied index, query or ID."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta

from mcp.server.fastmcp import FastMCP

from ap_eye.collector.gateway import CONFIG_MARK, OPAQUE_REQUEST_ID
from ap_eye.collector.masking import stage2_prefix_previews_enabled
from ap_eye.collector.session import es_search, group_session
from ap_eye.collector.session_summary import summarize_session
from ap_eye.screening.ownership import ANY_CONFIG, Ownership, load_ownership_from_env, load_ownership_from_json
from ap_eye.collector.exact_search import CollectionError

mcp = FastMCP('ap-eye-es-session')


def _load_mcp_ownership() -> Ownership | None:
    raw = os.environ.get('AP_EYE_OWNERSHIP_JSON', '').strip()
    if raw:
        return load_ownership_from_json(raw)
    return load_ownership_from_env()


def _load_mcp_evidence_config():
    raw = os.environ.get('AP_EYE_OWNERSHIP_EVIDENCE_JSON')
    if raw is None:
        return ANY_CONFIG
    marks = json.loads(raw)
    if not isinstance(marks, list) or any(
            mark is not None and (not isinstance(mark, str) or not CONFIG_MARK.fullmatch(mark)) for mark in marks):
        raise ValueError('invalid ownership evidence policy')
    return tuple(marks)


def fetch_session(request_id: str) -> dict:
    if not OPAQUE_REQUEST_ID.fullmatch(request_id):
        raise ValueError('invalid anchor')
    calls = 0
    anchor_time = None
    search = es_search('filebeat-*', strict=True)

    def bounded(body):
        nonlocal calls, anchor_time
        calls += 1
        if calls > 16 or not 1 <= body.get('size', 10) <= 500:
            raise ValueError('search budget exceeded')
        if anchor_time is not None:
            # Session expansion can look back from its first login. Clamp every query
            # to the original anchor too, so chained searches cannot widen the grant.
            body = {**body, 'query': {'bool': {'filter': [body['query'], {'range': {'@timestamp': {
                'gte': (anchor_time - timedelta(hours=6)).isoformat(),
                'lte': (anchor_time + timedelta(hours=6)).isoformat()}}}]}}}
        hits = search({**body, 'timeout': '5s'})
        if anchor_time is None and hits:
            anchor_time = datetime.fromisoformat(hits[0]['_source']['@timestamp'].replace('Z', '+00:00'))
            if anchor_time.tzinfo is None:
                raise ValueError('anchor time has no timezone')
        return hits

    try:
        events = group_session(bounded, request_id, through_anchor=True)
    except LookupError as error:
        if type(error) is not LookupError:
            raise
        return {'status': 'empty', 'search_calls': calls}
    if not any(e.get('anchor') and e.get('request_id') == request_id for e in events):
        return {'status': 'empty', 'search_calls': calls}
    budget = max(2048, min(24576, int(os.environ.get('AP_EYE_MCP_BUDGET', '24576'))))
    summary = summarize_session(events, max_bytes=budget, ownership=_load_mcp_ownership(),
                                evidence_config=_load_mcp_evidence_config(),
                                include_masked=stage2_prefix_previews_enabled())
    return {'status': 'ok', 'session': summary, 'search_calls': calls,
            'limits': {'index': 'filebeat-*', 'lookback_hours': 6, 'hits_per_search': 500}}


@mcp.tool()
def read_session() -> dict:
    """Read the current analysis's ES session in chronological order. Read-only; no arguments."""
    try:
        return fetch_session(os.environ.get('AP_EYE_MCP_ANCHOR', ''))
    except CollectionError:
        return {'status': 'unavailable', 'error_code': 'collection_failed'}
    except Exception:
        # Never return credentials, raw exceptions, or raw ES documents to the model.
        return {'status': 'unavailable'}


if __name__ == '__main__':
    mcp.run(transport='stdio')
