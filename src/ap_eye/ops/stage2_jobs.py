"""Durable, revision-bound local LLM queue. One worker per DB/environment (#176).

The existing JSONB record store holds input snapshots, attempts and results.
Ingestion only enqueues; inference never holds an ingestion transaction open.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from time import perf_counter, time
from urllib.error import URLError
from http.client import HTTPException

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect
from ap_eye.collector.exact_search import CollectionError
from ap_eye.model.contract import STAGE2_RESULT_VERSION, Stage2ContractError
from ap_eye.model.routing import ROUTING_VERSION, route_first_stage
from ap_eye.model.backends.azure_openai import BACKEND as AZURE_BACKEND
from ap_eye.model.stage2 import (ANALYZER_VERSION, AUTHORIZATION_EVIDENCE_VERSION, GENERATED_SOURCE_REFS,
                                 analyze_stage2, first_stage_state, load_stage2_config,
                                 local_authorization_evidence, prepare_routed_input)
from ap_eye.screening.ownership import Ownership, load_ownership_from_env
from . import auth, ownership_settings
from .analysis_progress import Trace

LOG = logging.getLogger(__name__)
KIND = 'stage2_job'
# Jobs written by this routing generation carry this tag. Rows without it were queued before #238 and are
# matched only by the exact legacy signature below; they are never rewritten.
SIGNATURE_VERSION = 3
V2_REQUEUE_REASON = 'signature_v2_requeue_required'
LEGACY_SIGNATURE_KEYS = ('result', 'first_stage', 'input_digest', 'rules_digest', 'rules_revision', 'environment', 'batch_id')
_FROM_ENV = object()
# Fields that only the sequential routing writes. If any is present the routing content is not what a legacy job saw.
ROUTING_FIELDS = ('rule_result', 'ml_result', 'first_stage_selector', 'window_verified')
_HEX64 = re.compile(r'[0-9a-f]{64}')
TERMINAL = ('completed', 'failed', 'skipped', 'held', 'interrupted', 'superseded')


def _canonical_numbers(value):
    """JSONB stores -0.0 as 0.0; hash the same value before and after persistence."""
    if isinstance(value, float) and value == 0.0:
        return 0.0
    if isinstance(value, dict):
        return {key: _canonical_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical_numbers(item) for item in value]
    return value


def digest(value) -> str:
    return hashlib.sha256(json.dumps(_canonical_numbers(value), sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def source_signature(payload: dict) -> str:
    # Includes original screening result, the ML result (so a changed score, verdict or model provenance
    # is a new source revision), the selector, the routing inputs and revisions, but not mutable triage state.
    value = {key: payload.get(key) for key in ('result', 'first_stage', 'rule_result', 'ml_result', 'first_stage_selector',
                                               'window_verified', 'input_digest', 'rules_digest', 'rules_revision',
                                                'environment', 'batch_id', 'ownership')}
    if payload.get('anchor_request_id'):
        value['anchor_request_id'] = payload['anchor_request_id']
    return digest({**value, 'routing_version': ROUTING_VERSION})


def legacy_source_signature(payload: dict) -> str:
    """The exact pre-#238 signature (no routing fields, no -0.0 canonicalization), for matching old jobs only."""
    value = {key: payload.get(key) for key in LEGACY_SIGNATURE_KEYS}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'),
                                     allow_nan=False).encode('utf-8')).hexdigest()


def _legacy_shaped(payload: dict) -> bool:
    # Key ABSENCE, not None: the pre-#238 writer never emitted these keys, so an explicit null is new-shaped.
    return not any(key in payload for key in ROUTING_FIELDS)


def matches_source(job: dict, payload: dict) -> bool:
    """True when a stored job belongs to this analysis revision: by the current signature, or, for a job queued
    before version tagging, by the strictly recognized legacy signature of an analysis whose routing fields
    are still absent (so nothing the legacy job did not see has changed)."""
    signature = job.get('source_signature')
    if job.get('signature_version') == SIGNATURE_VERSION:
        return signature == source_signature(payload)
    if 'signature_version' in job or not isinstance(signature, str) or not _HEX64.fullmatch(signature):
        return False
    return _legacy_shaped(payload) and signature == legacy_source_signature(payload)


def _v2_status_matches(job: dict, payload: dict) -> bool:
    """Compare the frozen v2 fields for status only, never for execution or input reuse."""
    version = job.get('signature_version')
    if type(version) is not int or version != 2:
        return False
    fields = {key: payload.get(key) for key in LEGACY_SIGNATURE_KEYS + ROUTING_FIELDS}
    if payload.get('anchor_request_id'):
        fields['anchor_request_id'] = payload['anchor_request_id']
    return job.get('source_signature') == digest({**fields, 'routing_version': 'ap-eye.first-stage-routing/3'})


def routing_inputs(payload: dict) -> tuple[object, object, dict]:
    """(rule branch, ML branch, route), derived only from stored results. The rule branch is the stored
    ``rule_result`` and nothing else: ``result`` may be a SemIf (or historical) display result and a client-looking
    ``first_stage`` is ignored, so a missing rule branch is insufficient rather than a rule hit."""
    rule = payload.get('rule_result')
    ml = payload.get('ml_result')
    result = payload.get('result')
    detail = result.get('detail') if isinstance(result, dict) else None
    semif_owner_hit = (payload.get('first_stage_selector') == 'semif' and isinstance(detail, dict)
                       and detail.get('owner_rule_triggered') is True)
    return rule, ml, route_first_stage(rule, ml, window_verified=payload.get('window_verified') is True,
                                       semif_owner_hit=semif_owner_hit, screen=payload.get('screen'))


def _rows(conn, analysis_id):
    return conn.execute("SELECT id,payload,at FROM ops_records WHERE kind=%s AND payload->>'analysis_id'=%s "
                        "ORDER BY (payload->>'attempt')::integer DESC,at DESC,id DESC", (KIND, analysis_id)).fetchall()


def public(row) -> dict:
    value = row['payload']
    return {'id': row['id'], **{key: value.get(key) for key in (
        'analysis_id', 'state', 'first_stage_state', 'attempt', 'reason', 'result',
        'model_calls', 'elapsed_seconds', 'analysis_elapsed_seconds', 'worker_elapsed_seconds',
        'model_call_telemetry', 'source_signature', 'input_digest',
        'analyzer_version', 'validation_error', 'decision_gate', 'mcp', 'context_model_calls',
        'authorization_evidence', 'authorization_evidence_version')},
        **({'ownership': value['ownership_snapshot']['provenance']}
           if isinstance(value.get('ownership_snapshot'), dict) else {}),
        'saved_at': row['at'].isoformat(),
        **({'session': value['input']['session']} if (value.get('input') or {}).get('session') else {})}


def current(conn, analysis_id: str, payload: dict) -> dict | None:
    rows = _rows(conn, analysis_id)
    current_row = next((row for row in rows if matches_source(row['payload'], payload)), None)
    if current_row:
        return public(current_row)
    # v2 did not bind policy provenance. Only expose the queue transition, not old contents.
    for row in rows:
        job = row['payload']
        blocked = job.get('state') == 'failed' and job.get('reason') == V2_REQUEUE_REASON
        if (job.get('state') == 'pending' or blocked) and _v2_status_matches(job, payload):
            status = {key: job.get(key) for key in ('analysis_id', 'state', 'attempt', 'model_calls')}
            return public({**row, 'payload': {**status, 'reason': V2_REQUEUE_REASON}})
    return None


def _ref(item):
    return item.get('source_ref') if isinstance(item, dict) else None


def _provenance(info: dict) -> dict:
    return {key: info[key] for key in ('source', 'version', 'revision')
            if isinstance(info, dict) and info.get(key) is not None}


def _ownership_snapshot(conn, payload: dict, provider, previous: dict | None) -> dict:
    """Freeze the exact reviewed ownership rules used by this analysis revision."""
    if previous and isinstance(previous.get('ownership_snapshot'), dict):
        return previous['ownership_snapshot']
    expected = payload.get('ownership')
    # Analyses saved before ownership provenance was recorded cannot be
    # reconstructed against today's rules. Keep retries available, but freeze
    # an empty policy so a newer configuration is never applied retroactively.
    if expected is None and (provider is _FROM_ENV or hasattr(provider, 'resolve_provenance')
                             or hasattr(provider, 'resolve')):
        return {'provenance': {'source': 'none'}, 'config': None}
    if provider is _FROM_ENV:
        resolved = load_ownership_from_env()
        info = ({'source': 'env', 'version': None, 'revision': resolved.revision}
                if resolved is not None else {'source': 'none'})
    elif hasattr(provider, 'resolve_provenance'):
        resolved, info = provider.resolve_provenance(conn, expected)
    elif hasattr(provider, 'resolve'):
        resolved, info = provider.resolve(conn)
    else:
        resolved = provider if isinstance(provider, Ownership) or provider is None else Ownership(provider)
        info = (expected if isinstance(expected, dict) else
                {'source': 'env', 'version': None, 'revision': resolved.revision}
                if resolved is not None else {'source': 'none'})
    parsed = resolved if isinstance(resolved, Ownership) or resolved is None else Ownership(resolved)
    provenance = _provenance(info)
    if parsed is None:
        if provenance != {'source': 'none'}:
            raise ValueError('ownership provenance does not match empty rules')
    else:
        if provenance.get('revision') != parsed.revision:
            raise ValueError('ownership provenance does not match reviewed rules')
    if isinstance(expected, dict) and _provenance(expected) != provenance:
        raise ValueError('analysis ownership provenance changed before enqueue')
    return {'provenance': provenance, 'config': parsed.to_dict() if parsed is not None else None}


def _snapshot_ownership(snapshot: dict | None):
    if not isinstance(snapshot, dict) or set(snapshot) != {'provenance', 'config'}:
        raise ValueError('invalid ownership snapshot')
    config = snapshot['config']
    parsed = None if config is None else Ownership(config)
    revision = (snapshot.get('provenance') or {}).get('revision')
    if parsed is None:
        if snapshot.get('provenance') != {'source': 'none'}:
            raise ValueError('invalid empty ownership snapshot')
    elif revision != parsed.revision:
        raise ValueError('ownership snapshot revision mismatch')
    return parsed


def enqueue(conn, analysis_id: str, payload: dict, username: str, *, retry=False,
            evidence=None, session=None, config=None, ownership=_FROM_ENV) -> dict:
    """Idempotent per input/config; retry creates history without replacing results.

    Optional reviewed evidence is supplied only by a server-side adapter. The
    HTTP API accepts no model inputs, policy assertions or config overrides.
    """
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('stage2:' + analysis_id,))
        signature = source_signature(payload)
        rows = _rows(conn, analysis_id)
        previous = None
        if evidence is None or session is None:
            previous = next((r['payload'] for r in rows if matches_source(r['payload'], payload)
                             and r['payload'].get('input') is not None), None)
        if evidence is None:
            # A retry keeps the same reviewed sources; a changed source revision
            # never inherits old case evidence implicitly.
            # Auto-generated rule/ML observations are rebuilt from the current source below.
            evidence = [item for item in previous['input']['evidence']
                        if item['source_ref'] not in GENERATED_SOURCE_REFS] if previous else ()
        # A pre-#332 summary may include gateway evidence from another revision.
        if (session is None and previous is not None and previous.get('analyzer_version') == ANALYZER_VERSION
                and os.environ.get('AP_EYE_ES_MCP') != '1'):
            session = previous['input'].get('session')
        ownership_snapshot = _ownership_snapshot(conn, payload, ownership, previous)
        if config is None:
            try:
                config = load_stage2_config()
            except Exception:
                config = {'invalid': True}
        if not retry:
            # A job queued before #238 for this unchanged analysis is the current attempt only if it also ran
            # with this stage2 config and these reviewed sources; otherwise a new attempt is created and the
            # legacy row is left untouched. Its stored result and input are never rewritten.
            reviewed = [item for item in evidence if _ref(item) not in GENERATED_SOURCE_REFS]
            legacy = next((r for r in rows if 'signature_version' not in r['payload']
                           and matches_source(r['payload'], payload) and r['payload'].get('config') == config
                           and (r['payload'].get('input') is None
                                or (r['payload']['input'].get('session') == session
                                    and reviewed == [
                                        item for item in r['payload']['input']['evidence']
                                        if _ref(item) not in GENERATED_SOURCE_REFS]))), None)
            if legacy:
                return public(legacy)
        rule, ml, route = routing_inputs(payload)
        try:
            prepared = prepare_routed_input(rule, ml, route, evidence=evidence, session=session,
                                               semif=payload.get('result'), screen=payload.get('screen'))
        except ValueError as error:
            # Persist a terminal attempt alongside the first-stage record.
            prepared = None
            first_state = first_stage_state(rule)
            job_state = 'failed'
            reason = error.code if isinstance(error, Stage2ContractError) else 'invalid_input'
        else:
            first_state = prepared['first_stage_state']
            if first_state == 'suspect':
                job_state, reason = 'pending', None
            elif first_state == 'insufficient':
                # A missing, failed or malformed branch is not clear, but without a positive signal
                # it must not schedule a speculative model call.
                job_state, reason = 'held', route['reason']
            else:
                job_state, reason = 'skipped', 'first_stage_' + first_state
        input_key = prepared if prepared is not None else {'error': reason}
        authorization_evidence = local_authorization_evidence(prepared.get('session') if prepared else None)
        fingerprint = digest({'source': signature, 'input': input_key, 'config': config,
                              'ownership': ownership_snapshot,
                              'result_version': STAGE2_RESULT_VERSION, 'analyzer_version': ANALYZER_VERSION})
        matching = [r for r in rows if r['payload'].get('fingerprint') == fingerprint]
        if matching and (not retry or matching[0]['payload']['state'] in ('pending', 'running')):
            return public(matching[0])
        attempt = max((r['payload'].get('attempt', 0) for r in rows), default=0) + 1
        key = 'stage2:' + digest([analysis_id, fingerprint, attempt])
        value = {'analysis_id': analysis_id, 'source_signature': signature, 'signature_version': SIGNATURE_VERSION,
                 'fingerprint': fingerprint,
                 'environment': payload.get('environment', 'observed'), 'input': prepared,
                 'input_digest': digest(prepared) if prepared is not None else None, 'config': config, 'attempt': attempt,
                  'ownership_snapshot': ownership_snapshot,
                  'authorization_evidence': authorization_evidence,
                  'authorization_evidence_version': AUTHORIZATION_EVIDENCE_VERSION,
                 'first_stage_state': first_state, 'state': job_state, 'reason': reason,
                 'result': None, 'model_calls': 0, 'elapsed_seconds': 0,
                 'analysis_elapsed_seconds': 0, 'worker_elapsed_seconds': 0,
                 'model_call_telemetry': [],
                 'analyzer_version': ANALYZER_VERSION, 'validation_error': None}
        if job_state == 'pending' and os.environ.get('AP_EYE_SESSION_ENRICHMENT') == '1':
            value['session_request_id'] = payload.get('anchor_request_id')
            value['session_required'] = True
            value['session_deadline'] = time() + 120
        row = conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,%s,%s,%s) RETURNING id,payload,at",
                           (key, KIND, username, Jsonb(value))).fetchone()
        auth.audit(conn, username, 'analysis.stage2.enqueue', value['state'], analysis_id, {'job_id': key})
        return public(row)


def _source_payload(conn, job):
    row = conn.execute("SELECT payload FROM ops_records WHERE kind='analysis' AND id=%s",
                       (job['analysis_id'],)).fetchone()
    return row['payload'] if row else None


def _source(conn, job):
    payload = _source_payload(conn, job)
    return payload is not None and matches_source(job, payload)


def process_one(conn, environment: str, *, backend=None, ownership=_FROM_ENV, progress=None) -> bool:
    """Called by the lock-owning worker; backend injection is for integration tests."""
    with conn.transaction():
        row = conn.execute("SELECT id,username,payload FROM ops_records WHERE kind=%s "
                           "AND payload->>'environment'=%s AND payload->>'state'='pending' "
                           "AND COALESCE((payload->>'retry_after')::double precision,0)<=%s "
                           "ORDER BY at,id FOR UPDATE SKIP LOCKED LIMIT 1", (KIND, environment, time())).fetchone()
        if not row:
            return False
        job, key = row['payload'], row['id']
        payload = _source_payload(conn, job)
        if payload is not None and _v2_status_matches(job, payload):
            job.update(state='failed', reason=V2_REQUEUE_REASON)
            conn.execute('UPDATE ops_records SET payload=%s,at=now() WHERE id=%s', (Jsonb(job), key))
            auth.audit(conn, row['username'], 'analysis.stage2.complete', 'failed', job['analysis_id'],
                       {'job_id': key, 'reason': V2_REQUEUE_REASON})
            return True
        job['state'] = 'running' if payload is not None and matches_source(job, payload) else 'superseded'
        conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(job), key))
    if job['state'] == 'superseded':
        return True
    trace = Trace(progress, job['analysis_id'], job_id=key, owner=row['username'],
                  replay=payload['batch_id'] if payload.get('origin') == 'log_replay' else None)
    if job.get('session_required') and not job['input'].get('session'):
        from .session_context import enrich
        trace.start('session')
        try:
            if not job.get('session_request_id'):
                raise ValueError('analysis has no gateway request ID')
            # A switch change during the wait must not change either the rules or their accepted marks.
            snapshot = job.get('ownership_snapshot')
            if snapshot is None:  # Historical jobs have no reviewed policy.
                kwargs = {'ownership': None, 'evidence_config': ()}
            else:
                kwargs = {'ownership': _snapshot_ownership(snapshot),
                          'evidence_config': ownership_settings.evidence_marks(snapshot['provenance'])}
            # Azure gets the final categorical summary only. Session lookup remains local.
            if os.environ.get('AP_EYE_ES_MCP') == '1' and job['config'].get('backend') != AZURE_BACKEND:
                from .mcp_context import enrich as mcp_enrich
                job['mcp'] = {}
                job['input'] = mcp_enrich(job['input'], job['session_request_id'], job['config'], job['mcp'], **kwargs)
                job['context_model_calls'] = job['mcp']['context_model_calls']
            else:
                job['input'] = enrich(job['input'], job['session_request_id'], **kwargs)
            job['input_digest'] = digest(job['input'])
            job['authorization_evidence'] = local_authorization_evidence(job['input'].get('session'))
            job['authorization_evidence_version'] = AUTHORIZATION_EVIDENCE_VERSION
            job['fingerprint'] = digest({'source': job['source_signature'], 'input': job['input'], 'config': job['config'],
                                         'ownership': job.get('ownership_snapshot'),
                                         'result_version': STAGE2_RESULT_VERSION, 'analyzer_version': ANALYZER_VERSION})
            job['reason'] = None
            # Keep the successful tool audit even if the final model call is interrupted.
            with conn.transaction():
                if not _source(conn, job):
                    job['state'] = 'superseded'
                conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(job), key))
            if job['state'] == 'superseded':
                return True
        except CollectionError:
            job.update(state='failed', reason='session_collection_failed')
            with conn.transaction():
                if not _source(conn, job):
                    job['state'] = 'superseded'
                conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(job), key))
            return True
        except (LookupError, OSError, URLError, HTTPException):
            job['state'] = 'pending' if time() < job['session_deadline'] else 'failed'
            job['reason'] = 'session_waiting' if job['state'] == 'pending' else 'session_unavailable'
            job['retry_after'] = time() + 5
            with conn.transaction():
                if not _source(conn, job):
                    job['state'] = 'superseded'
                conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(job), key))
            return True
        except (ValueError, KeyError) as error:
            from .mcp_context import MCPContextError
            job.update(state='failed', reason=error.code if isinstance(error, MCPContextError) else 'session_invalid')
            job['context_model_calls'] = job.get('mcp', {}).get('context_model_calls', 0)
            with conn.transaction():
                if not _source(conn, job):
                    job['state'] = 'superseded'
                conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(job), key))
            return True
        except Exception:
            trace.finish('failed')
            raise
        finally:
            if job['state'] != 'running':
                trace.finish(job['state'])
    started = perf_counter()
    try:
        outcome = analyze_stage2(job['input'], analysis_id=job['analysis_id'], backend=backend,
                                 config=job['config'], on_stage=trace.start)
        with conn.transaction():
            # Lock the source briefly so a revision cannot race final publication.
            conn.execute("SELECT id FROM ops_records WHERE kind='analysis' AND id=%s FOR UPDATE",
                         (job['analysis_id'],))
            job.update(outcome)
            job['worker_elapsed_seconds'] = perf_counter() - started
            if not _source(conn, job):
                job['state'] = 'superseded'
            elif outcome['result']['status'] == 'ok':
                job['state'] = 'completed'
            elif outcome['result'].get('error_code') == 'decision_disagreement':
                job.update(state='held', reason='decision_disagreement')
            else:
                job['state'] = 'failed'
            conn.execute('UPDATE ops_records SET payload=%s,at=now() WHERE id=%s', (Jsonb(job), key))
            auth.audit(conn, row['username'], 'analysis.stage2.complete', job['state'], job['analysis_id'],
                       {'job_id': key, 'model_calls': job['model_calls'], 'error_code': job['result']['error_code']})
    except Exception:
        trace.finish('failed')
        raise
    trace.finish(job['state'])
    return True


def recover(conn, environment: str) -> None:
    # Only after taking the session-level worker lock: live work is never stolen.
    conn.execute("UPDATE ops_records SET payload=payload || %s WHERE kind=%s "
                 "AND payload->>'environment'=%s AND payload->>'state'='running'",
                 (Jsonb({'state': 'interrupted', 'reason': 'worker_interrupted'}), KIND, environment))


def run_worker(dsn, stopped, *, environment='observed', backend=None, interval=1.0, ownership=_FROM_ENV,
               progress=None):
    lock_key = 'stage2-worker:' + environment
    while not stopped.is_set():
        try:
            with connect(dsn) as conn:
                locked = conn.execute('SELECT pg_try_advisory_lock(hashtext(%s)) AS locked', (lock_key,)).fetchone()['locked']
                if not locked:
                    stopped.wait(interval)
                    continue
                recover(conn, environment)
                while not stopped.is_set():
                    if not process_one(conn, environment, backend=backend, ownership=ownership, progress=progress):
                        stopped.wait(interval)
        except Exception:
            # Fixed log text, never DB/config/model response text. A broken DB
            # connection releases the worker lock; running jobs recover visibly.
            LOG.error('stage2 worker unavailable; retrying database connection')
            stopped.wait(interval)
