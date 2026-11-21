"""Durable ARTEX lifecycle; admission is closed before runtime shutdown."""
from __future__ import annotations

import secrets
import threading
import time
import traceback
from pathlib import Path

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect
from ap_eye.scanner.artex import ArtexReadRun, now
from ap_eye.evidence import evidence_digest
from ap_eye.scanner.artex_runtime import DockerArtex
from . import auth
from . import request_ledger

RUNTIME_POLL_SECONDS = 2.0
CONTROL_POLL_SECONDS = .25

def save_final(conn, run_id, username, result):
    """Append immutable evidence, policy input and initial judgment records together."""
    evidence_ref, policy_ref, judgment_ref = (f'{run_id}:{kind}:1' for kind in ('evidence', 'policy', 'judgment'))
    policies = [{'api_key': f['api_key'], 'record_id': f['record_id'], 'policy': f['access_policy']}
                for f in result['findings']]
    values = [(evidence_ref, 'scan_evidence', result),
              (policy_ref, 'scan_policy', {'source': 'operator_config', 'version': 1,
                                          'adopted': False, 'entries': policies}),
              (judgment_ref, 'scan_judgment', {'scan_id': run_id, 'evidence_ref': evidence_ref,
                  'policy_ref': policy_ref, 'policy_source': 'operator_config',
                  'evidence_version': result['execution']['evidence_version'],
                  'evaluator_version': 'read-bola/1', 'evaluated_at': now(),
                  'temporal_scope': 'scan_observation',
                  'findings': [{k: f[k] for k in ('api_key', 'record_id', 'reader_account', 'verdict', 'reason')}
                               for f in result['findings']]})]
    for key, kind, payload in values:
        conn.execute('INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,%s,%s,%s)',
                     (key, kind, username, Jsonb(payload)))
    return {'evidence_ref': evidence_ref, 'policy_ref': policy_ref, 'judgment_ref': judgment_ref}


class RunManager:
    def __init__(self, dsn, *, runtime_factory=DockerArtex):
        self.dsn, self.runtime_factory = dsn, runtime_factory
        self.lock = threading.RLock()
        self.active = {}
        self.owner_connection = None
        self.shutting_down = threading.Event()

    def busy(self, conn):
        return conn.execute("SELECT id FROM ops_records WHERE kind='scan' AND payload->>'engine'='artex' "
                            "AND COALESCE((payload->>'termination_confirmed')::boolean,false)=false LIMIT 1").fetchone() is not None

    def start(self, conn, *, config, username, approval_ref, approved_at, query_keys, environ,
              max_llm_calls, context, consume):
        with self.lock:
            if self.shutting_down.is_set():
                raise ValueError('service_stopping')
            # A database lock also prevents concurrent start requests across app instances.
            with conn.transaction():
                conn.execute('SELECT pg_advisory_xact_lock(164164)')
                if self.busy(conn):
                    raise ValueError('active_run')
                run_id = secrets.token_hex(12)
                cancelled = threading.Event()
                broker = ArtexReadRun(config, run_id=run_id, approval_ref=approval_ref,
                                     approved_at=approved_at, approved_by=username,
                                     query_keys=query_keys, environ=environ)
                deadline = time.time() + broker.boundary.remaining_seconds
                payload = {**context, 'engine': 'artex', 'status': 'queued', 'state': 'open',
                           'run_id': run_id, 'approval_ref': approval_ref, 'approved_at': approved_at,
                           'deadline': deadline, 'max_llm_calls': max_llm_calls, 'result': broker.report(),
                           'cancel_requested_at': None, 'admission_closed_at': None,
                           'termination_confirmed': False, 'termination_checked_at': None,
                           'task_id': None, 'usage': {'admitted_calls': 0, 'input_tokens': None,
                                                    'output_tokens': None, 'accounting_complete': False}}
                consume()  # The approved preview is consumed in the same committed transaction.
                conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'scan',%s,%s)",
                             (run_id, username, Jsonb(payload)))
                auth.audit(conn, username, 'scan.start', 'accepted', run_id)
            worker = threading.Thread(target=self._run, args=(run_id, config, username, broker, cancelled, deadline, max_llm_calls),
                                      daemon=True, name='artex-' + run_id)
            self.active[run_id] = (cancelled, broker, worker)
            try:
                worker.start()
            except Exception:
                broker.revoke()
                self.update(run_id, {'status': 'failed', 'termination_confirmed': True,
                                     'termination_checked_at': now(), 'error': 'thread_start_failed'})
                self.active.pop(run_id, None)
                raise
            return {'id': run_id, **payload}

    def update(self, run_id, changes):
        with connect(self.dsn) as conn:
            # Preserve simultaneous cancel requests and analyst action-state changes.
            conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id=%s AND kind='scan'",
                         (Jsonb(changes), run_id))

    def _run(self, run_id, config, username, broker, cancelled, deadline, max_calls):
        runtime = None
        status, reason = 'failed', 'runtime_unavailable'
        usage = {'admitted_calls': None, 'input_tokens': None, 'output_tokens': None, 'accounting_complete': False}
        try:
            broker.on_evidence = lambda result: self.update(run_id, {'result': result})
            broker.boundary.on_request_event = lambda event: request_ledger.append(
                self.dsn, run_id, username, event)
            runtime = self.runtime_factory(run_id, cancelled, deadline)
            self.update(run_id, {'status': 'running'})
            task_id = runtime.prepare(config, max_calls, broker)
            self.update(run_id, {'task_id': task_id})
            next_snapshot = 0.0
            task_status = worker_status = None
            while not cancelled.is_set() and time.time() < deadline:
                if time.monotonic() >= next_snapshot:
                    snapshot = runtime.snapshot()
                    usage = snapshot['usage']
                    broker.execution['llm_used'] = usage['admitted_calls'] > 0 if usage.get('admitted_calls') is not None else None
                    self.update(run_id, {**snapshot, 'result': broker.report()})
                    task_status, worker_status = snapshot.get('task_status'), snapshot.get('worker_status')
                    next_snapshot = time.monotonic() + RUNTIME_POLL_SECONDS
                # This run's objective is the approved observations, not ARTEX's
                # later planning/settlement. Keep its native state as diagnostics.
                if broker.complete:
                    status, reason = 'completed', 'required_observations_collected'
                    break
                if task_status in {'failed', 'paused', 'timeout'}:
                    status = 'timed_out' if task_status == 'timeout' else 'failed'
                    reason = 'artex_task_' + task_status
                    break
                if worker_status == 'failed':
                    reason = 'artex_worker_failed'
                    break
                if task_status == 'done' or worker_status == 'done':
                    reason = 'artex_ended_before_required_observations'
                    break
                if broker.closed.is_set():
                    reason = 'broker_unavailable'
                    break
                if usage.get('limit_denials', 0):
                    reason = 'model_call_budget_exceeded'
                    break
                cancelled.wait(min(CONTROL_POLL_SECONDS, max(0, deadline - time.time())))
        except Exception as error:
            # No exception text: target configuration or upstream errors can contain secrets.
            reason = 'runtime_or_evidence_failure'
            try:
                self.update(run_id, {'failure_type': type(error).__name__, 'failure_location': [
                    {'file': Path(f.filename).name, 'line': f.lineno, 'function': f.name}
                    for f in traceback.extract_tb(error.__traceback__)]})
            except Exception:
                pass  # A storage outage must not skip admission revocation and native cleanup.
        finally:
            if cancelled.is_set():
                status, reason = ('interrupted', 'service_shutdown') if self.shutting_down.is_set() else ('cancelled', 'operator_cancelled')
            elif time.time() >= deadline:
                status, reason = 'timed_out', 'time_budget_exceeded'
            broker.revoke()
            try:
                self.update(run_id, {'status': 'stopping', 'stop_reason': reason, 'admission_closed_at': now()})
            except Exception:
                pass
            try:
                confirmed = runtime.close() if runtime else True
            except Exception:
                confirmed = False
            broker.drain()
            if runtime:
                usage = dict(runtime.usage)
            if cancelled.is_set():
                status, reason = ('interrupted', 'service_shutdown') if self.shutting_down.is_set() else ('cancelled', 'operator_cancelled')
            broker.execution['llm_used'] = usage['admitted_calls'] > 0 if usage.get('admitted_calls') is not None else None
            result = broker.report(terminal=True)
            try:
                with connect(self.dsn) as conn, conn.transaction():
                    refs = save_final(conn, run_id, username, result)
                    conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id=%s AND kind='scan'",
                                 (Jsonb({**refs, 'status': status if confirmed else 'termination_unconfirmed',
                                         'stop_reason': reason, 'result': result, 'usage': usage,
                                         'termination_confirmed': confirmed, 'termination_checked_at': now()}), run_id))
                    auth.audit(conn, username, 'scan.finish', status if confirmed else 'termination_unconfirmed', run_id)
            finally:
                with self.lock:
                    self.active.pop(run_id, None)

    def cancel(self, conn, run_id, username):
        row = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind='scan' AND payload->>'engine'='artex'", (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        with self.lock:
            active = self.active.get(run_id)
            if active:
                # Close the target gate before acknowledging cancellation; cleanup is asynchronous.
                active[1].revoke()
                active[0].set()
                conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id=%s", (Jsonb({
                    'cancel_requested_at': row['payload'].get('cancel_requested_at') or now(),
                    'admission_closed_at': row['payload'].get('admission_closed_at') or now()}), run_id))
                auth.audit(conn, username, 'scan.cancel', 'requested', run_id)
        return conn.execute('SELECT payload FROM ops_records WHERE id=%s', (run_id,)).fetchone()['payload']

    def recover(self):
        """Called before serving: old approvals never reconstruct a broker or resume work."""
        if self.owner_connection is None:
            owner = connect(self.dsn)
            if not owner.execute('SELECT pg_try_advisory_lock(164165) AS acquired').fetchone()['acquired']:
                owner.close()
                raise RuntimeError('Another ops service owns the ARTEX lifecycle')
            self.owner_connection = owner
        with connect(self.dsn) as conn:
            rows = conn.execute("SELECT id,username,payload FROM ops_records WHERE kind='scan' AND payload->>'engine'='artex' "
                                "AND COALESCE((payload->>'termination_confirmed')::boolean,false)=false").fetchall()
            for row in rows:
                try:
                    recovered = self.runtime_factory.recover(row['id'])
                except Exception:
                    recovered = {'confirmed': False, 'usage': None}
                confirmed = recovered['confirmed'] if isinstance(recovered, dict) else recovered
                changes = {'status': 'interrupted' if confirmed else 'termination_unconfirmed',
                           'stop_reason': 'service_restarted', 'admission_closed_at': now(),
                           'termination_confirmed': confirmed, 'termination_checked_at': now()}
                if isinstance(recovered, dict):
                    changes['usage'] = recovered['usage'] or {
                        **row['payload']['usage'], 'admitted_calls': None,
                        'last_known_admitted_calls': row['payload']['usage'].get('admitted_calls'),
                        'accounting_complete': False}
                with conn.transaction():
                    if row['payload'].get('result') and not row['payload'].get('evidence_ref'):
                        result = row['payload']['result']
                        calls = changes.get('usage', {}).get('admitted_calls')
                        if calls is not None:
                            result['execution']['llm_used'] = calls > 0
                        result['execution']['completed_at'] = now()
                        result['evidence_digest'] = evidence_digest(result)
                        changes.update(save_final(conn, row['id'], row['username'], result))
                        changes['result'] = result
                    conn.execute('UPDATE ops_records SET payload=payload || %s WHERE id=%s', (Jsonb(changes), row['id']))
                auth.audit(conn, row['username'], 'scan.recover', changes['status'], row['id'])

    def close(self):
        self.shutting_down.set()
        with self.lock:
            active = list(self.active.values())
            for stopped, broker, _ in active:
                broker.revoke()
                stopped.set()
        for _, _, worker in active:
            worker.join(timeout=15)
        if self.owner_connection is not None and not any(worker.is_alive() for _, _, worker in active):
            self.owner_connection.close()
            self.owner_connection = None
