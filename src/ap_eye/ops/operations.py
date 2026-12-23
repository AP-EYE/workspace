"""Connect reviewed inventory, collector, rule and bounded-scan APIs to authenticated ops."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from ap_eye.analyzers.behavior_rules import evaluate_events, observed_variables
from ap_eye.analyzers.contract import build_event_input, validate_input
from ap_eye.analyzers.rule_config import load_rules, rule_info, validate_rules
from ap_eye.analyzers.security_features import summarize_security
from ap_eye.collector.gateway import OPAQUE_REQUEST_ID, read_gateway_log
from ap_eye.inventory.openapi import import_spec, parse_spec, read_spec
from ap_eye.inventory.store import list_apis
from ap_eye.analyzers.path_query_conflict import FIELD as CONFLICT_FIELD, event_flag, load_routes as load_path_query_routes
from ap_eye.inventory.traffic import normalize_path, record_traffic, spec_templates
from ap_eye.model import analyze_anomaly
from ap_eye.scan import scan_target
from ap_eye.guard import ScanBoundary, ScopeDenied
from ap_eye.scanner.candidates import discover, build_plan
from ap_eye.targets import parse_config
from ap_eye.query_evidence import QueryKeys
from ap_eye.screening.ownership import ANY_CONFIG, other_evidence_config as _other_config
from . import auth, ml_models, ownership_settings
from ap_eye.model.routing import sequential_first_stage
from .live_analysis import evaluate_import, resolve_ml_mode, retained_input_start, route_window, window_screen
from .analysis_progress import Progress
from .traffic_chart import read_local, summarize
from . import stage2_jobs
from . import finding_summary


def cancelled_result(boundary) -> dict:
    return {'requests_sent': boundary.requests_sent, 'findings': [],
            'execution': {}, 'incomplete': True, 'reason': 'run_cancelled'}


def honor_cancel(result: dict, boundary) -> dict:
    """A cancel accepted while the last request was in flight must not end as a completed run."""
    return cancelled_result(boundary) if boundary.cancelled else result


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TextInput(Body):
    text: str = Field(min_length=1, max_length=2_000_000)


class LogReplayInput(TextInput):
    upload: str | None = Field(default=None, pattern=r'^upload-[0-9a-f]{32}$')


class GatewayInput(TextInput):
    source_name: str = Field(default="", max_length=200)
    confirmed_real: bool = False


class ReplayInput(Body):
    api_id: str = Field(min_length=1, max_length=2048)
    actor: str = Field(min_length=1, max_length=128)
    observed_start: str = Field(min_length=1, max_length=80)
    config: dict
    rules_revision: str | None = None


class IngestRecover(Body):
    recovery_token: str = Field(min_length=64, max_length=64)
    acknowledge_lost_requests: bool = False


class RuleSave(Body):
    verification_id: str

class RuleApply(Body):
    config: dict
    rules_revision: str | None

class OwnershipSuggest(Body):
    """#286: rank owner fields from an uploaded log.js log (`text`) or, without it, the server's gateway log."""
    text: str | None = Field(default=None, min_length=1, max_length=2_000_000)
    config: dict | None = None  # login rules for the login-match signal; default: saved, else AP_EYE_OWNERSHIP


class OwnershipSave(Body):
    config: dict
    revision: str | None  # the saved version the person started from (None: nothing saved yet)


class OwnershipCheck(Body):
    config: dict


class OwnershipSwitch(Body):
    enabled: bool  # #288: use the newest saved version in the first stage (off by default)


class RuleBackupRequest(Body):
    rules_revision: str | None

class RuleImport(Body):
    config: dict


class MlModelUpload(Body):
    name: str
    detector_name: Literal['iforest', 'hbos', 'ocsvm', 'pca', 'copod', 'ecod', 'gmm', 'inne', 'kpca', 'loda', 'mcd', 'qmcd', 'rgraph', 'cblof']
    bundle_b64: str


class MlModelRevision(Body):
    active_revision: str | None


class ScanPlan(Body):
    config: dict
    engine: Literal['configured', 'artex'] = 'configured'
    max_llm_calls: int = Field(default=20, ge=1, le=1000)


class CandidateScope(Body):
    scope: dict


class CandidatePlan(CandidateScope):
    selections: list[dict]


class ScanCancel(Body):
    plan_id: str


class ScanRun(Body):
    plan_id: str
    approved: bool = False
    background: bool = False


class Rejudge(Body):
    historical_config: dict
    policy_id: str = Field(min_length=1, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')
    policy_version: int = Field(ge=1)
    source_ref: str = Field(min_length=1, max_length=256)
    adopt: bool = False


class Action(Body):
    state: str


def put(conn, kind: str, user: dict, payload: dict, record_id: str | None = None) -> str:
    key = record_id or secrets.token_hex(16)
    conn.execute("INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,%s,%s,%s)",
                 (key, kind, user["username"], Jsonb(payload)))
    return key


def records(conn, kind: str) -> list[dict]:
    return [{**row, "at": row["at"].astimezone(timezone.utc).isoformat()}
            for row in conn.execute("SELECT id, username, payload, at FROM ops_records WHERE kind=%s ORDER BY at DESC, id DESC LIMIT 50", (kind,))]


def latest(conn, kind: str) -> dict | None:
    rows = records(conn, kind)
    return rows[0] if rows else None


def traffic_scope(test_source: str | None = None, prefix: str = '') -> str:
    payload = prefix + 'payload'
    return (f"{payload}->>'environment'='test'" if test_source else
            f"{payload}->>'confirmed_real'='true' AND COALESCE({payload}->>'environment','observed') <> 'test'")


def real_traffic(conn, *, test_source: str | None = None) -> dict | None:
    row = conn.execute("SELECT id, username, payload, at FROM ops_records WHERE kind='traffic' AND "
                       + traffic_scope(test_source) + " AND length(trim(payload->>'source_name')) > 0 ORDER BY at DESC, id DESC LIMIT 1").fetchone()
    return {**row, 'at': row['at'].astimezone(timezone.utc).isoformat()} if row else None


def dashboard_analyses(conn, *, test_source: str | None = None) -> tuple[list[dict], dict]:
    """Current traffic and its matching jobs, read together before the UI list is limited.

    A window without a job is still visible. A job from an older routing generation
    belongs to history, not to the current worklist. Retries are newest first.
    """
    environment = 'test' if test_source else 'observed'
    rows = conn.execute(f"""
        SELECT a.id, a.username, a.at, a.payload, j.id AS job_id, j.at AS job_at, j.payload AS job
        FROM ops_records a
        JOIN ops_records t ON t.id = a.payload->>'batch_id' AND t.kind = 'traffic'
        LEFT JOIN ops_records j ON j.kind = 'stage2_job' AND j.payload->>'analysis_id' = a.id
          AND j.payload->>'environment' = %s AND j.payload->'signature_version' = %s
        WHERE a.kind = 'analysis' AND {traffic_scope(test_source, 't.')}
          AND length(trim(t.payload->>'source_name')) > 0
          AND COALESCE(a.payload->>'environment', 'observed') = %s
          AND a.payload->>'origin' IS DISTINCT FROM 'log_replay'
        ORDER BY a.at DESC, a.id DESC, (j.payload->>'attempt')::integer DESC, j.at DESC, j.id DESC
    """, (environment, Jsonb(stage2_jobs.SIGNATURE_VERSION), environment))
    analyses, jobs = [], {}
    for row in rows:
        key, payload, job = row['id'], row['payload'], row['job']
        # Keep the traffic window even when every attempt belongs to an old configuration.
        if key not in jobs:
            analyses.append({'id': key, 'username': row['username'], 'payload': payload,
                             'at': row['at'].astimezone(timezone.utc).isoformat()})
            jobs[key] = None
        if jobs[key] is None and job is not None and stage2_jobs.matches_source(job, payload):
            jobs[key] = stage2_jobs.public({'id': row['job_id'], 'at': row['job_at'], 'payload': job})
    return analyses, jobs


def dashboard_list(analyses, jobs, selected_ids):
    """Keep the latest 50 and up to 100 additional current decisions, prioritizing flagged windows (#312)."""
    selected = set(selected_ids)
    rows = [row for row in analyses if row['id'] in selected]
    priority = {'BOLA': 0, 'waiting': 1, 'failed': 2, '보류': 3, '정상': 4}
    extra = []
    for row in rows[50:]:
        job = jobs[row['id']]
        status = finding_summary.stage2_status(job)
        if status:
            extra.append((priority[status], row))
    extra.sort(key=lambda item: item[0])
    return rows[:50] + [row for _, row in extra[:100]]


def geo_flows(analyses: list[dict], jobs: dict, scans=()) -> dict:
    """Source country -> this server, preserving missing 2nd-stage decisions."""
    from ap_eye.collector.geoip import PROVIDER
    selected, _, _ = finding_summary.select_traffic(analyses, jobs)
    totals = finding_summary.summarize(analyses, jobs, scans)
    flows, unknown = {}, 0
    for row, job in selected:
        payload = row['payload']
        geo = payload.get('geo') or {}
        unknown += geo.get('unknown', 0) if type(geo.get('unknown')) is int else 0
        countries = geo.get('countries') if isinstance(geo.get('countries'), dict) else {}
        if not countries:
            continue
        decision = finding_summary.decision(job)
        suspect = (payload.get('result') or {}).get('alert') is True
        held = decision is None and job and job.get('state') == 'held' and job.get('reason') != 'decision_disagreement'
        for country, count in countries.items():
            flow = flows.setdefault(country, {'country': country, 'requests': 0, 'windows': 0, 'suspect': 0,
                                              'bola': 0, 'normal': 0, 'hold': 0, 'held': 0,
                                              'undecided': 0, 'apis': set()})
            flow['requests'] += count
            flow['windows'] += 1
            flow['suspect'] += suspect
            flow['bola'] += decision == 'BOLA'
            flow['normal'] += decision == '정상'
            flow['hold'] += decision == '보류'
            flow['held'] += bool(held)
            flow['undecided'] += decision is None and not held
            flow['apis'].add(payload.get('api_id'))
    def level(flow):
        for key in ('bola', 'suspect', 'hold', 'held', 'undecided', 'normal'):
            if flow[key]:
                return key
        return 'undecided'

    rows = sorted(({**flow, 'level': level(flow), 'apis': sorted(a for a in flow['apis'] if a)}
                   for flow in flows.values()),
                  key=lambda flow: (-flow['bola'], -flow['suspect'], -flow['hold'], -flow['held'],
                                    -flow['undecided'], -flow['requests']))
    return {'provider': PROVIDER, 'credit': 'IP Geolocation by DB-IP (CC BY 4.0)', 'windows': len(selected),
            'unknown_requests': unknown, 'flows': rows, 'findings': totals}


def explanations(conn, analyses: list[dict]) -> dict:
    """LLM explanations saved for the listed analyses, keyed by analysis ID (#99)."""
    rows = conn.execute("SELECT payload, at FROM ops_records WHERE kind='explanation' AND id = ANY(%s)",
                        ([f"explain-{row['id']}" for row in analyses],))
    return {row['payload']['analysis_id']: {**row['payload'], 'saved_at': row['at'].astimezone(timezone.utc).isoformat()}
            for row in rows}


def lookup(conn, key: str, kind: str, user: dict) -> dict:
    row = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind=%s AND username=%s AND at > now() - interval '10 minutes'",
                       (key, kind, user["username"])).fetchone()
    if not row:
        raise HTTPException(409, "미리보기가 만료됐습니다. 다시 확인하세요")
    return row["payload"]


def rule_config(conn) -> dict:
    """Active saved config, falling back to the shipped default when it no longer validates."""
    saved = latest(conn, "rules")
    if saved:
        try:
            return validate_rules(saved["payload"]["config"])
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            pass
    return load_rules()


def rule_snapshot(conn) -> tuple[dict, str | None]:
    saved = latest(conn, 'rules')
    if saved:
        try:
            return validate_rules(saved['payload']['config']), saved['id']
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            pass
    return load_rules(), None


def fingerprint(value: object) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:24]


UNMAPPED = '/unmapped'  # mask_unregistered_paths() puts this path on requests to APIs missing from the spec


def inventory_signature(conn) -> str:
    return fingerprint(sorted((row['method'], row['path']) for row in list_apis(conn) if 'openapi' in row['sources']))


def ownership_file() -> dict | None:
    """The JSON object in the AP_EYE_OWNERSHIP file, or None when the variable is unset."""
    path = os.environ.get('AP_EYE_OWNERSHIP', '').strip()
    if not path:
        return None
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ownership_config():
    """#233: AP_EYE_OWNERSHIP names a JSON file with the response owner and login pointers
    (format in screening/ownership.py). None when unset: events then carry no owner keys."""
    config = ownership_file()
    if config is None:
        return None
    from ap_eye.screening.ownership import Ownership
    return Ownership(config)


IDENTITY_LIMIT = 1000  # requester -> user links kept between auto-ingest reads (pseudonyms only)


def screening_config() -> dict | None:
    """#312: AP_EYE_PREFILTER (reviewed path lists) and AP_EYE_JEV_POLICY + TYPESAFE_API_KEY. None when neither is set.

    The returned dict also carries the per-source memory (``users``, ``history``) that callers copy per read.
    """
    from ap_eye.screening.jev import Projection, load_jev_from_env
    from ap_eye.screening.prefilter import load_prefilter_from_env
    prefilter, jev = load_prefilter_from_env(), load_jev_from_env()
    if prefilter is None and jev is None:
        return None
    return {"prefilter": prefilter, "jev": jev, "projection": Projection(), "users": {}, "history": {}}


def run_jev(row, event, history, requester, projection, policy, client) -> None:
    from ap_eye.screening.jev import NO_POLICY, build_payload
    rule = policy.policy_for(event["path"])
    if rule != NO_POLICY:
        row["jev_rule"] = rule["rule"]
    try:
        payload = build_payload(event, history, rule, requester, projection,
                                "up to three past requests of this requester; no future events")
        answer = client.screen(payload)
        row["jev"] = answer["choice"]
        row["jev_p"] = {key: round(float(value), 3) for key, value in answer["probabilities"].items()}
    except Exception as error:  # Network, budget or contract failure keeps the request for review.
        logging.getLogger(__name__).warning("Jev screening failed: %s", type(error).__name__)
        row["jev"] = "error"


def screen_event(row: dict, event: dict, screening: dict, pending_jev: dict) -> None:
    """Apply the prefilter and capture the causal context for a possible later Jev call."""
    from ap_eye.screening.jev import HISTORY
    reason = (screening["prefilter"].drop_reason(event, owner_is_other=row.get("owner_is_other"))
              if screening["prefilter"] is not None else None)
    row["prefilter"] = reason or "pass"
    history = screening["history"].setdefault(row["actor"], [])
    if reason is None and screening["jev"] is not None:
        if event["method"] != "GET":
            row["jev"] = "not_run"  # read BOLA scope; kept for stage 2 like any non-normal answer
        else:
            pending_jev[id(row)] = partial(run_jev, row, event, list(history),
                                           screening["users"].get(row["actor"]), screening["projection"],
                                           *screening["jev"])
    history[:] = [*history, event][-HISTORY:]
    screening["history"][row["actor"]] = screening["history"].pop(row["actor"])  # most recent requester last
SEQUENCE_LIMIT = 5000  # raw object numbers kept in memory for the sequential flag (#234), never stored


def normalize_events(conn, events: list[dict], *, ownership=None, identity: dict | None = None,
                     rule_paths: list[str] | None = None, sequence: list | None = None,
                     projected: list | None = None, screening: dict | None = None,
                     pending_jev: dict | None = None, evidence_config=ANY_CONFIG) -> tuple[list[dict], int]:
    """Discard headers/bodies/query; ambiguous or absent object IDs remain null.

    Routes listed in analyzers/path_query_routes.json (none by default) get a derived `path_query_conflict`
    flag (1/0/-1) computed from the raw path/query here and then discarded with them.

    Request origin (#188, #234): the gateway's IP and User-Agent fingerprints are hashed again like
    the actor, and only their kinds are copied. Unknown values are "" and "unknown", never null.
    The rule analyzer contract accepts only its own keys; build_event_input and live_analysis drop
    the origin for rules and keep it for the common screening features.

    Response owners (#233): with an `ownership` configuration, the response body is read here, before
    it is discarded, and each event gets `owners` (fingerprinted owner IDs, [] when unknown),
    `owner_status`, `owner_is_other` (1/0/-1) and `owner_config` (#288: the first characters of the
    configuration's revision, so the post-apply check counts only reads made with it). A login response
    (even an anonymous request) or an authenticated self lookup links its credential fingerprint to the
    user ID in `identity`, which callers keep between reads. Only that request and later reads use it.
    `rule_paths` are the original paths for matching the configured routes
    when `events` had unregistered paths masked; they are never stored.

    Gateway evidence (#317 review): the integrated service's gateway derives owners and logins itself, with the
    rules it had when the request passed, and marks each line with them (`evidence.config`). A line logged before
    a switch change and read after it would otherwise get the new `owner_config`. `evidence_config` holds the
    marks the rules in use put on such lines (`ownership_settings.Active` info `evidence`: their config_mark, and
    None for the gateway's own AP_EYE_OWNERSHIP). An evidence line with another mark links no login, and its
    owners are not used: `owners` [], `owner_status` "other_config", `owner_is_other` -1 and `owner_config` the
    line's own mark, so neither the first stage nor the post-apply check counts it. Lines without gateway evidence
    are derived here from the body with the rules in use and are not affected.

    Sequential object access (#189, #234): every event gets `record_sequential` (1/0/-1), computed here
    from the raw object numbers before the auto-ingest path hashes record_id. The rule looks at the
    previous 300 seconds, so `sequence` carries the raw numbers of the last WARMUP_SECONDS between
    reads. It lives only in the caller's memory and is never stored: after a restart the first
    requests are -1 (unknown), as the feature definition decided.

    Per-request ML (``ap-eye.ml-request-features/2``): when ``projected`` is a list, the SAME derivation that just
    produced these rule rows (same actor pseudonym, API template, causal ``record_sequential`` and login-linked
    ``owner_is_other``, same ``identity``/``sequence`` state) is appended to it as one safe projection per
    identified-actor request. There is no second, independent computation: rule events and ML projections cannot
    disagree about ownership or enumeration order.

    Request screening (#312): with ``screening`` (see ``screening_config``), each event gets ``prefilter``
    ("pass" or the drop reason). Passing GETs can supply an in-memory Jev call in ``pending_jev``
    for analysis after rule/ML routing. It captures the body, the previous requests and the requester
    identity at this event. Those values never enter the normalized rows.
    """
    from ap_eye.screening.features import request_object_id
    templates = spec_templates([row for row in list_apis(conn) if "openapi" in row["sources"]])
    if screening is not None:
        from ap_eye.screening.jev import Projection
        screening["projection"] = Projection(screening["projection"].salt, templates)
        if pending_jev is None:
            pending_jev = {}
    routes = load_path_query_routes()
    if ownership is not None:
        from ap_eye.screening.ownership import login_identity, response_owners, self_identity
        identity = {} if identity is None else identity
    safe, sources, anonymous = [], [], 0
    for index, event in enumerate(events):
        if ownership is not None:
            route = rule_paths[index] if rule_paths is not None else event["path"]
            other_config = _other_config(event, evidence_config)
            # Gateway login/self evidence made with other rules is never used.
            login = None if other_config else login_identity(event, ownership.login_rule(event["method"], route))
            login = login or self_identity(
                event, ownership.self_rule(event["method"], route), evidence_config=evidence_config)
            if login is not None:
                identity.pop(fingerprint(login[0]), None)  # newest login last, so trimming keeps it
                identity[fingerprint(login[0])] = fingerprint(login[1])
                if screening is not None:
                    screening["users"].pop(fingerprint(login[0]), None)
                    screening["users"][fingerprint(login[0])] = login[1]  # raw, memory only, for Jev
        if not event["actor"]:
            anonymous += 1
            continue
        path = normalize_path(event["path"], templates, event["method"])
        owner_rule = ownership.owner_rule(event["method"], route) if ownership is not None else None
        # Same object ID rule as collector_events (#318): path variable, else a reviewed owner query key. Not for
        # a masked path (UNMAPPED): its query would give the unregistered API's object to the shared bucket.
        # Checked twice (#333 review): a changed path, and the sentinel itself in case a literal /unmapped
        # request also has an owner rule. Either way the ID is left out, never guessed.
        query_key = (owner_rule.query if owner_rule is not None and route == event["path"] != UNMAPPED
                     else None)
        object_id = request_object_id(event, path, query_key)
        actor = fingerprint(event["actor"])
        row = {"timestamp": event["time"], "api_id": f"{event['method']} {path}",
               "actor": actor, "record_id": object_id, "status": event["status"],
               "ip": fingerprint(event["client_ip"]) if event.get("client_ip") else "",
               "ip_kind": event.get("client_ip_kind") or "unknown",
               "ip_reputation": event.get("ip_reputation", {}),
               "geo": event.get("geo", {}),
               "ua": fingerprint(event["user_agent"]) if event.get("user_agent") else "",
               "ua_kind": event.get("user_agent_kind") or "unknown"}
        # Only gateway-generated opaque IDs are persisted for the ES session handoff.
        if isinstance(event.get("request_id"), str) and OPAQUE_REQUEST_ID.fullmatch(event["request_id"]):
            row["request_id"] = event["request_id"]
        conflict = event_flag(row["api_id"], event, routes)  # opted-in routes only; a flag, never the query
        if conflict is not None:
            row[CONFLICT_FIELD] = conflict
        if ownership is not None:
            if other_config and owner_rule is not None and owner_rule.query is None:  # owners from the gateway
                row["owners"], row["owner_status"], row["owner_is_other"] = [], "other_config", -1
                row["owner_config"] = event["evidence"].get("config")  # the rules that made them, not the ones in use
            else:
                owners, status = response_owners(event, owner_rule)
                row["owners"] = sorted({fingerprint(owner) for owner in owners})
                row["owner_status"] = status
                own = identity.get(actor)
                row["owner_is_other"] = (int(any(owner != own for owner in row["owners"]))
                                         if row["owners"] and own is not None else -1)
                row["owner_config"] = ownership_settings.config_mark(ownership.revision)  # #288: which rules made these
        if screening is not None:
            screen_event(row, {**event, "path": rule_paths[index] if rule_paths is not None else event["path"]},
                         screening, pending_jev)
        safe.append(row)
        sources.append(event)
    if ownership is not None:
        for stale in list(identity)[:-IDENTITY_LIMIT]:
            del identity[stale]
    if screening is not None:
        for name in ("users", "history"):
            for stale in list(screening[name])[:-IDENTITY_LIMIT]:
                del screening[name][stale]
    from ap_eye.screening.features import NUMERIC_ID, WARMUP_SECONDS, sequential_flags, stamp
    earlier = [dict(item) for item in (sequence or [])]  # copies: their flags were set in an earlier read
    sequential_flags(earlier + safe, [item["record_id"] for item in earlier] + [row["record_id"] for row in safe])
    if sequence is not None and safe:
        horizon = max(stamp(row["timestamp"]) for row in safe) - timedelta(seconds=WARMUP_SECONDS)
        recent = [item for item in sequence if stamp(item["timestamp"]) > horizon]
        # Only numbers the flag can use (#246 review): UUIDs would only push numbers out of the limit.
        recent += [{key: row[key] for key in ("timestamp", "actor", "api_id", "record_id")}
                   for row in safe if row["record_id"] is not None and NUMERIC_ID.fullmatch(row["record_id"])
                   and stamp(row["timestamp"]) > horizon]
        sequence[:] = recent[-SEQUENCE_LIMIT:]
    if projected is not None:
        from ap_eye.analyzers.ml_request_adapter import project_requests
        projected.extend(project_requests([
            {"event": event, "api_id": row["api_id"], "actor": row["actor"], "record_id": row["record_id"],
             "record_sequential": row["record_sequential"], "owner_is_other": row.get("owner_is_other", -1)}
            for event, row in zip(sources, safe)]))
    return safe, anonymous


def request_projections(conn, events: list[dict], *, ownership=None, identity: dict | None = None,
                        sequence: list | None = None, rule_paths: list[str] | None = None) -> list[dict]:
    """One non-sensitive /2 projection per identified-actor request (thin wrapper over ``normalize_events``).

    Callers that also need the rule rows must pass ``projected=`` to ``normalize_events`` instead of calling this
    separately, so both come from one stateful derivation. Anonymous requests have no actor and are excluded
    (counted in ``anonymous``; they cannot be rule-cleared). Historical normalized events cannot be turned into
    projections: their metadata is already gone.
    """
    projected: list[dict] = []
    normalize_events(conn, events, ownership=ownership, identity=identity, sequence=sequence, rule_paths=rule_paths,
                     projected=projected)
    return projected


def chart_events(conn, events: list[dict]) -> list[dict]:
    templates = spec_templates([row for row in list_apis(conn) if 'openapi' in row['sources']])
    return [{'timestamp': event['time'], 'api_id': f"{event['method']} {normalize_path(event['path'], templates, event['method'])}",
             'status': event['status']} for event in events]


def mask_unregistered_paths(conn, events: list[dict]) -> list[dict]:
    templates = spec_templates(row for row in list_apis(conn) if 'openapi' in row['sources'])
    return [event if any(method == event['method'] and pattern.fullmatch(event['path'])
                         for pattern, _, method in templates)
            else {**event, 'path': UNMAPPED} for event in events]


def mount(app: FastAPI, db, require, *, test_source: str | None = None) -> None:
    scan_lock = threading.Lock()
    active_scans = {}
    active_lock = threading.Lock()
    explain_lock = threading.Lock()
    query_plan_lock = threading.Lock()
    query_plans = {}
    query_keys = QueryKeys.from_environment()
    context = {'environment': 'test', 'source_name': test_source} if test_source else {'environment': 'observed'}

    def expire_query_plan(key):
        with query_plan_lock:
            query_plans.pop(key, None)

    def clear_query_plans():
        with query_plan_lock:
            for stored in query_plans.values():
                stored[3].cancel()
            query_plans.clear()

    app.state.clear_query_plans = clear_query_plans

    def save(conn, kind, user, payload):
        return put(conn, kind, user, {**payload, **context})

    def current_traffic(conn):
        return real_traffic(conn, test_source=test_source)
    configured_path = os.environ.get('AP_EYE_GATEWAY_LOG')
    demo_path = Path(__file__).resolve().parents[2] / '.runtime/gateway/access.log'
    gateway_path = Path(configured_path).resolve() if configured_path else None
    if gateway_path == demo_path.resolve():
        gateway_path = None  # This known log belongs to compose's built-in test-api.
    # #233: read once here, so a wrong AP_EYE_OWNERSHIP file fails at startup, not on the first import.
    # Editing or moving the file later does not stop ingestion; restart to apply a change to the file (#244 review).
    # #288: the manual import, the auto-ingest worker (server.py) and their evaluations ask `active_ownership`
    # for every import and read instead, so a saved version applies without a restart while the switch is on.
    from ap_eye.screening.ownership import Ownership
    ownership_source = ownership_file()  # also shown on the owner field page (#286)
    app.state.ownership = Ownership(ownership_source) if ownership_source is not None else None  # the file's rules
    active_ownership = ownership_settings.Active(context, ownership_source,
                                                 os.environ.get('AP_EYE_OWNERSHIP_SHARE', '').strip() or None)
    app.state.active_ownership = active_ownership
    auto_enabled = os.environ.get('AP_EYE_AUTO_INGEST') == '1'
    auto_source = os.environ.get('AP_EYE_TRAFFIC_SOURCE', '').strip() if auto_enabled else ''
    replay_lock = threading.Lock()

    def read_ingest_status(conn, batch_id=None):
        from .auto_ingest import _cursor_id
        if auto_enabled and gateway_path is not None:
            row = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' AND id=%s",
                               (_cursor_id(gateway_path, context['environment']),)).fetchone()
        else:
            row = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' "
                               "AND payload->>'environment'=%s ORDER BY at DESC, id DESC LIMIT 1",
                               (context['environment'],)).fetchone()
        if not row:
            return {'state': 'unconfigured' if not auto_enabled else 'waiting',
                    'received': 0, 'parsed': 0, 'failed': 0, 'last_seen': None}
        payload = row['payload']
        visible = {key: payload.get(key) for key in ('state', 'source_name', 'received', 'parsed',
                   'failed', 'last_seen', 'checked_at', 'reason')}
        if batch_id is not None:
            visible['security_stale'] = bool(auto_enabled and (
                payload.get('discarded_batch_id') == batch_id or
                (payload.get('state') == 'gap' and payload.get('batch_id') == batch_id)))
        if visible['state'] == 'gap' and auto_enabled and gateway_path is not None:
            try:
                from .auto_ingest import recovery_token
                visible['recovery_token'] = recovery_token(gateway_path)
            except OSError:
                pass
        if payload.get('state') in {'running', 'waiting'}:
            checked = payload.get('checked_at')
            if not auto_enabled or payload.get('source_name') != auto_source:
                visible['state'] = 'stopped'
            elif not checked or (datetime.now(timezone.utc) - datetime.fromisoformat(checked)).total_seconds() > 10:
                visible['state'] = 'stalled'
        return visible

    @app.get('/api/traffic/ingest-status')
    def ingest_status(_user=Depends(require('viewer')), conn=Depends(db)):
        return read_ingest_status(conn)

    @app.get('/api/traffic/security')
    def security_status(_user=Depends(require('viewer')), conn=Depends(db)):
        batch = current_traffic(conn)
        stale = read_ingest_status(conn, batch['id'] if batch else None).get('security_stale', False)
        return {'security': None if not batch or stale else batch['payload'].get('security'),
                'stale': stale}

    @app.post('/api/traffic/ingest-recover')
    def ingest_recover(body: IngestRecover, user=Depends(require('admin')), conn=Depends(db)):
        if not auto_enabled or gateway_path is None or not body.acknowledge_lost_requests:
            raise HTTPException(400, '누락 요청을 확인하고 운영 수집원을 설정해야 복구할 수 있습니다')
        from .auto_ingest import recover_gap
        try:
            with conn.transaction():
                result = recover_gap(conn, gateway_path, context['environment'], body.recovery_token)
                auth.audit(conn, user['username'], 'gateway.ingest_recover', 'ok', detail={'state': result['state']})
            return result
        except (ValueError, OSError):
            raise HTTPException(409, '로그가 바뀌었거나 완전한 줄에서 끝나지 않습니다. 확인 후 다시 시도하세요') from None

    @app.get('/api/traffic/geo')
    def traffic_geo(_user=Depends(require('viewer')), conn=Depends(db)):
        analyses, jobs = dashboard_analyses(conn, test_source=test_source)
        return geo_flows(analyses, jobs, records(conn, 'scan'))

    @app.get('/api/traffic/chart')
    def traffic_chart(minutes: int = 60, source: str = 'auto', _user=Depends(require('viewer')), conn=Depends(db)):
        if minutes not in {0, 60, 360, 1440} or source not in {'auto', 'local', 'imported'}:
            raise HTTPException(400, '표시 범위를 확인하세요')
        use_local = source == 'local' or (source == 'auto' and gateway_path is not None and gateway_path.is_file())
        if use_local:
            if gateway_path is None:
                return {'available': False, 'source': 'local', 'reason': '실제 트래픽 미연결: 실제 API 로그 경로가 설정되지 않았습니다'}
            try:
                events, counts = read_local(gateway_path)
                result = summarize(chart_events(conn, events), minutes)
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(result['latest_at'])).total_seconds() if result.get('available') else None
                return {**result, **context, 'source': 'local', 'parsed': counts['parsed'], 'failed': counts['failed'],
                        'observation_stale': age is not None and age > 120,
                        'truncated': counts['truncated'], 'refreshed_at': datetime.now(timezone.utc).isoformat()}
            except (OSError, UnicodeError, ValueError):
                return {'available': False, 'source': 'local', 'reason': '로컬 게이트웨이 로그를 읽을 수 없습니다'}
        batch = current_traffic(conn)
        if not batch or 'chart_events' not in batch['payload']:
            return {'available': False, 'source': 'imported', 'reason': '실제 트래픽 미연결: 실제 API 로그가 반영되면 표시됩니다'}
        result = summarize(batch['payload']['chart_events'], minutes)
        return {**result, **context, 'source': 'imported', 'imported_at': batch['at'],
                'parsed': batch['payload']['parsed'], 'failed': batch['payload']['failed'], 'truncated': False,
                'stale': batch['payload'].get('inventory_signature') != inventory_signature(conn)}

    app.state.progress = Progress()

    @app.get('/api/traffic/progress')
    def analysis_progress(replay: str | None = None, user=Depends(require('viewer'))):
        return app.state.progress.snapshot(user, replay)

    @app.get("/api/operations")
    def overview(_user=Depends(require("viewer")), conn=Depends(db)):
        batch = current_traffic(conn)
        stale = bool(batch and batch["payload"].get("inventory_signature") != inventory_signature(conn))
        groups = {}
        if batch and not stale:
            for event in batch["payload"]["events"]:
                key = (event["api_id"], event["actor"])
                group = groups.setdefault(key, {"api_id": key[0], "actor": key[1], "requests": 0})
                group["requests"] += 1
        rule_history = records(conn, "rules")
        active_rule = rule_history[0] if rule_history else None
        try:
            active_config = validate_rules(active_rule['payload']['config']) if active_rule else load_rules()
            active_revision = active_rule['id'] if active_rule else None
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            # A legacy saved config (e.g. old baseline/limit keys) must not crash the dashboard.
            active_config, active_revision = load_rules(), None
        analyses, jobs = dashboard_analyses(conn, test_source=test_source)
        ingest = read_ingest_status(conn, batch['id'] if batch else None)
        traffic = ({**batch, "payload": {k: v for k, v in batch["payload"].items()
                                       if k not in {"events", "chart_events"}}, "stale": stale,
                    "security_stale": ingest.get('security_stale', False)} if batch else None)
        if traffic and traffic['security_stale']:
            # Preserve the historical DB row, but do not present its previous
            # generation's alert count as the current collector snapshot.
            traffic['payload']['security'] = None
        scans = records(conn, 'scan')
        findings = finding_summary.summarize(analyses, jobs, scans)
        selected_ids = findings['selected_analysis_ids']
        stage2_totals = finding_summary.stage2_totals(jobs[key] for key in selected_ids)
        analyses = dashboard_list(analyses, jobs, selected_ids)
        return {"environment": context['environment'], "source_name": test_source,
                "log_replay": bool(test_source),
                "log_replay_hosted": bool(test_source and os.environ.get('AP_EYE_JEV_POLICY', '').strip()),
                "ingest": ingest,
                "local_gateway_available": gateway_path is not None and gateway_path.is_file(),
                "input": {"spec": latest(conn, "spec"), "traffic": traffic},
                "groups": list(groups.values()), "rules": active_config,
                "rules_revision": active_revision,
                "rule_history": rule_history,
                "analyses": analyses, "explanations": explanations(conn, analyses),
                "stage2": {row['id']: jobs[row['id']] for row in analyses},
                "stage2_totals": stage2_totals,
                "scans": scans,
                "findings": findings,
                "analyzers": [{"name": "baseline-rules", "status": "available", "meaning": "정규화 이벤트 규칙 분석"},
                              {"name": "조직 ML 분석기", "status": "unavailable", "meaning": "연결된 실제 분석기 없음"}]}

    @app.post("/api/inputs/spec")
    def spec(body: TextInput, user=Depends(require("analyst")), conn=Depends(db)):
        try:
            document = parse_spec(body.text)
            operations, failures = read_spec(document)
            # A partial/empty spec must not silently remove previously imported APIs.
            if failures or not operations:
                raise ValueError("incomplete spec")
            with conn.transaction():
                import_spec(conn, document)
                result = {"apis": len(operations), "failures": len(failures)}
                save(conn, "spec", user, result)
                auth.audit(conn, user["username"], "spec.import", "ok", detail=result)
            return result
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise HTTPException(400, "완전한 OpenAPI·Swagger 명세가 필요합니다. 기존 명세는 유지됩니다") from None

    @app.post("/api/inputs/gateway")
    def gateway(body: GatewayInput, user=Depends(require("analyst")), conn=Depends(db)):
        # Uploads have no authenticated source identity; identical bytes can be
        # re-imported idempotently, but an edited upload is a separate source.
        source_id = 'upload:' + hashlib.sha256(body.text.encode('utf-8')).hexdigest()
        return import_gateway(body, user, conn, source_id)

    @app.post('/api/traffic/log-replays')
    def replay_log(body: LogReplayInput, user=Depends(require('analyst')), conn=Depends(db)):
        if not test_source:
            raise HTTPException(403, '로그 다시 분석은 시험 환경에서 사용할 수 있습니다')
        events, counts = read_gateway_log(body.text.splitlines())
        if counts['failed'] or not 1 <= len(events) <= 5000:
            raise HTTPException(400, '완전한 게이트웨이 로그 1~5000건을 선택하세요')
        if not replay_lock.acquire(blocking=False):
            raise HTTPException(409, '다른 로그를 분석 중입니다')
        try:
            with conn.transaction():
                projected, pending_jev = [], {}
                ownership, applied = active_ownership.resolve(conn)  # #288: the same rules as an import now
                safe_events = mask_unregistered_paths(conn, events)
                rows, anonymous = normalize_events(
                    conn, safe_events, ownership=ownership, projected=projected,
                    rule_paths=[event['path'] for event in events],
                    screening=screening_config(), pending_jev=pending_jev, evidence_config=applied['evidence'],
                )
                if not rows:
                    raise HTTPException(400, '요청자를 확인할 수 있는 로그가 없습니다')
                batch_id = secrets.token_hex(16)
                for row in rows:
                    if row['record_id'] is not None:
                        row['record_id'] = hashlib.sha256(
                            (batch_id + '\0' + row['api_id'] + '\0' + row['record_id']).encode()).hexdigest()
                batch = {**context, **counts, 'source_id': 'log-replay:' + batch_id,
                         'anonymous': anonymous, 'events': rows, 'ml_requests': projected,
                         'ownership': ownership_settings.provenance(applied)}
                rules, revision = rule_snapshot(conn)
                evaluated = evaluate_import(conn, batch_id, batch, user['username'], rules, revision,
                                            origin='log_replay', ownership=ownership, pending_jev=pending_jev,
                                            progress=app.state.progress, upload=body.upload)
                metadata = {**context, 'parsed': counts['parsed'], 'evaluated': evaluated}
                put(conn, 'traffic_replay', user, metadata, record_id=batch_id)
                auth.audit(conn, user['username'], 'traffic.log_replay', 'ok', batch_id, metadata)
        finally:
            replay_lock.release()
        return {'id': batch_id}

    @app.get('/api/traffic/log-replays/{batch_id}')
    def log_replay_results(batch_id: str, history: bool = False, user=Depends(require('analyst')), conn=Depends(db)):
        if not test_source:
            raise HTTPException(404, '로그 재분석 결과가 없습니다')
        run = conn.execute("SELECT username, payload FROM ops_records WHERE kind='traffic_replay' AND id=%s",
                           (batch_id,)).fetchone()
        if not run or (run['username'] != user['username'] and user['role'] != 'admin'):
            raise HTTPException(404, '로그 재분석 결과가 없습니다')
        analyses = conn.execute(
            "SELECT id, username, at, payload FROM ops_records WHERE kind='analysis' "
            "AND payload->>'batch_id'=%s ORDER BY payload->>'start' DESC, id LIMIT 500",
            (batch_id,)).fetchall()
        jobs = {row['id']: stage2_jobs.current(conn, row['id'], row['payload']) for row in analyses}
        result = {**run['payload'], 'analyses': analyses, 'stage2': jobs}
        if history:
            result['history'] = {row['id']: [stage2_jobs.public(job) for job in stage2_jobs._rows(conn, row['id'])]
                                 for row in analyses}
        return result

    def import_gateway(body: GatewayInput, user: dict, conn, source_id: str, *, truncated_start: bool = False):
        if test_source and body.confirmed_real:
            raise HTTPException(400, "시험 출처를 운영 트래픽으로 바꿀 수 없습니다")
        if not test_source and (not body.confirmed_real or not body.source_name.strip()):
            raise HTTPException(400, "실제 API 로그의 출처를 입력하고 테스트·데모 로그가 아님을 확인하세요")
        events, counts = read_gateway_log(body.text.splitlines())
        if len(events) > 5000 or not events:
            raise HTTPException(400, "1~5000개의 해석 가능한 요청이 필요합니다")
        with conn.transaction():
            projected: list[dict] = []
            ownership, applied = active_ownership.resolve(conn)  # #288: what the first stage uses now
            normalized, anonymous = normalize_events(conn, events, ownership=ownership, projected=projected,
                                                     evidence_config=applied['evidence'])  # #317 review
            record_traffic(conn, events)
            payload = {**counts, "anonymous": anonymous, "analyzable": len(normalized), "events": normalized,
                       "ml_requests": projected, "ownership": ownership_settings.provenance(applied),
                       "security": summarize_security(events),
                       "source_name": test_source or body.source_name.strip(), "source_id": source_id,
                       "confirmed_real": not bool(test_source),
                       "last_seen": max(event['time'] for event in events),
                       "chart_events": chart_events(conn, events),
                       "inventory_signature": inventory_signature(conn)}
            if truncated_start:
                previous = conn.execute(
                    "SELECT payload FROM ops_records "
                    "WHERE kind='traffic' AND payload->>'source_id'=%s "
                    "ORDER BY at DESC, id DESC LIMIT 1", (source_id,)).fetchone()
                payload['min_valid_start'] = retained_input_start(
                    events[0]['time'], normalized, previous['payload'] if previous else None)
            key = save(conn, "traffic", user, payload)
            rules, revision = rule_snapshot(conn)
            evaluations = evaluate_import(conn, key, {**payload, **context}, user['username'], rules, revision,
                                          ownership=ownership, progress=app.state.progress)
            auth.audit(conn, user["username"], "gateway.import", "ok", key,
                       {**counts, "anonymous": anonymous, "analyzable": len(normalized), "evaluations": evaluations})
        return {"id": key, **counts, "anonymous": anonymous, "analyzable": len(normalized),
                "evaluations": evaluations}

    @app.post("/api/inputs/gateway-local")
    def local_gateway(_body: Body, user=Depends(require("analyst")), conn=Depends(db)):
        if gateway_path is None:
            raise HTTPException(409, "실제 API 로그 경로가 설정되지 않았습니다. 내장 데모 로그는 사용하지 않습니다")
        try:
            # Keep import behavior separate from the read-only chart route.
            with gateway_path.open('rb') as source:
                file_stat = os.fstat(source.fileno())
                source.seek(0, 2)
                size = source.tell()
                source.seek(max(0, size - 2_000_000))
                raw = source.read(2_000_000)
            lines = raw.splitlines()[1:] if size > 2_000_000 else raw.splitlines()
            return import_gateway(GatewayInput(text=b'\n'.join(lines[-5000:]).decode('utf-8'), confirmed_real=not bool(test_source),
                                               source_name=os.environ.get('AP_EYE_TRAFFIC_SOURCE', '서버에 설정한 실제 API 로그')),
                                  user, conn, 'local:' + hashlib.sha256(
                                      f'{gateway_path.resolve()}:{file_stat.st_dev}:{file_stat.st_ino}'.encode('utf-8')).hexdigest(),
                                  truncated_start=size > 2_000_000 or len(lines) > 5000)
        except (OSError, UnicodeError, ValueError):
            raise HTTPException(400, "로컬 게이트웨이 로그를 읽을 수 없습니다. 게이트웨이와 로그 경로를 확인하세요") from None

    @app.post("/api/analyzers/replay")
    def replay(body: ReplayInput, user=Depends(require("analyst")), conn=Depends(db)):
        batch = current_traffic(conn)
        if not batch:
            raise HTTPException(409, "게이트웨이 로그를 먼저 반영해야 합니다")
        revision = (latest(conn, "rules") or {}).get("id")
        if "rules_revision" in body.model_fields_set and body.rules_revision != revision:
            raise HTTPException(409, "규칙이 변경됐습니다. 최신 규칙을 다시 불러와 검증해야 합니다")
        if batch["payload"].get("inventory_signature") != inventory_signature(conn):
            raise HTTPException(409, "명세 경로가 바뀌었습니다. 게이트웨이 로그를 다시 반영해야 합니다")
        try:
            config = validate_rules(body.config)
            data = build_event_input(batch["payload"]["events"], api_id=body.api_id, actor=body.actor,
                                     observed_start=body.observed_start)
            validate_input(data)
            observed, decision, consumed = evaluate_events(data["events"], api_id=body.api_id, actor=body.actor,
                start=body.observed_start, seconds=config["window_seconds"], config=config,
                min_valid_start=batch["payload"].get("min_valid_start"))
            result = {**decision, "observed": {"requests": observed["requests"], "distinct_ids": observed["distinct_ids"]},
                      "observed_variables": observed_variables(observed, config)}
            ordered = sorted(consumed, key=lambda event: json.dumps(event, sort_keys=True))
            # A stored retention boundary is part of the input: the same events under another boundary differ.
            digest_input = ordered if not batch["payload"].get("min_valid_start") else {
                "events": ordered, "min_valid_start": batch["payload"]["min_valid_start"]}
            input_digest = hashlib.sha256(json.dumps(digest_input, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise HTTPException(400, "규칙·구간을 확인해야 합니다") from None
        # Same sequential policy as a live import: request selection and ML run only after a valid rule clear.
        # Replay has no completeness watermark; keep that metadata false without changing the clear route.
        ml_mode = resolve_ml_mode()
        screen = window_screen([event for event in batch["payload"]["events"]
                                if event["api_id"] == body.api_id and event["actor"] == body.actor],
                               body.observed_start, config["window_seconds"])
        ml_result, routing = route_window(
            result, batch["payload"].get("ml_requests"), batch["payload"]["events"], api_id=body.api_id,
            actor=body.actor, start=body.observed_start, seconds=config["window_seconds"], conn=conn,
            environment=batch["payload"].get("environment", "observed"),
            source_name=batch["payload"].get("source_name"), window_verified=False, window=observed, ml_mode=ml_mode,
            screen=screen)
        with conn.transaction():
            key = save(conn, "analysis", user, {"origin": "manual_replay", "result": result,
                                                "rule_result": result, "ml_result": ml_result, "ml_mode": ml_mode, "window_verified": False,
                                                "routing": routing, **({"screen": screen} if screen else {}),
                                                "batch_id": batch["id"], "state": "open",
                                                 "ownership": batch["payload"].get("ownership", {"source": "none"}),
                                                "input_digest": input_digest,
                                                "rule_info": rule_info(config),
                                                "rules_revision": revision,
                                                "rules_digest": hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()})
            verification = save(conn, "rule_preview", user, {"config": config, "batch_id": batch["id"],
                                                             "status": result["status"], "rules_revision": revision})
            saved_analysis = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (key,)).fetchone()['payload']
            stage2_jobs.enqueue(conn, key, saved_analysis, user['username'], ownership=active_ownership)
            auth.audit(conn, user["username"], "analysis.replay", "ok", key, {"status": result["status"], "alert": result["alert"]})
        return {"id": key, "verification_id": verification, "result": result, "rules_revision": revision}

    @app.post("/api/analyzers/rules")
    def save_rules(body: RuleSave, user=Depends(require("admin")), conn=Depends(db)):
        preview = lookup(conn, body.verification_id, "rule_preview", user)
        batch = current_traffic(conn)
        if (not batch or batch["id"] != preview["batch_id"] or preview["status"] != "ok"
                or batch["payload"].get("inventory_signature") != inventory_signature(conn)):
            raise HTTPException(409, "현재 로그에서 평가 가능한 재생 확인이 필요합니다")
        with conn.transaction():
            # Serialize concurrent writers before checking the preview's parent version.
            conn.execute("SELECT pg_advisory_xact_lock(41108)")
            if preview.get("rules_revision") != (latest(conn, "rules") or {}).get("id"):
                raise HTTPException(409, "규칙이 변경됐습니다. 최신 규칙을 다시 불러와 검증해야 합니다")
            key = save(conn, "rules", user, {"config": preview["config"], "verification_id": body.verification_id})
            auth.audit(conn, user["username"], "rules.save", "ok", key)
        return {"id": key}

    @app.post('/api/analyzers/rules/apply')
    def apply_rules(body: RuleApply, user=Depends(require('admin')), conn=Depends(db)):
        try:
            config = validate_rules(body.config)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise HTTPException(400, '규칙 설정을 확인해야 합니다') from None
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(41108)')
            if body.rules_revision != (latest(conn, 'rules') or {}).get('id'):
                raise HTTPException(409, '규칙이 변경됐습니다. 최신 규칙을 다시 불러와 수정해야 합니다')
            key = save(conn, 'rules', user, {'config': config})
            auth.audit(conn, user['username'], 'rules.save', 'ok', key)
        return {'id': key}

    def backup_scope():
        if test_source:
            return "payload->>'environment'='test' AND payload->>'source_name'=%s", (test_source,)
        return "payload->>'environment'='observed'", ()

    def backup_row(conn, key):
        scope, params = backup_scope()
        row = conn.execute("SELECT id, username, payload, at FROM ops_records "
                           f"WHERE id=%s AND kind='rules_backup' AND {scope}", (key, *params)).fetchone()
        if not row:
            raise HTTPException(404, '없는 규칙 백업입니다')
        return row

    @app.get('/api/analyzers/backups')
    def list_rule_backups(_user=Depends(require('admin')), conn=Depends(db)):
        scope, params = backup_scope()
        rows = conn.execute("SELECT id, username, at, payload->>'filename' AS filename, "
                            "payload->>'source_revision' AS source_revision FROM ops_records "
                            f"WHERE kind='rules_backup' AND {scope} ORDER BY at DESC, id DESC LIMIT 200", params)
        return {'backups': [{**row, 'at': row['at'].astimezone(timezone.utc).isoformat()} for row in rows]}

    @app.post('/api/analyzers/backups')
    def create_rule_backup(body: RuleBackupRequest, user=Depends(require('admin')), conn=Depends(db)):
        if 'rules_revision' not in body.model_fields_set:
            raise HTTPException(400, '현재 규칙 버전을 확인하세요')
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(41108)')
            revision = (latest(conn, 'rules') or {}).get('id')
            if revision != body.rules_revision:
                raise HTTPException(409, '규칙이 변경됐습니다. 새로고침 후 다시 백업하세요')
            config = validate_rules(rule_config(conn))
            key = secrets.token_hex(16)
            stamp = datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y-%m-%d_%H%M%S')
            filename = f'rules_{stamp}_{key[:8]}.json'
            put(conn, 'rules_backup', user, {'config': config, 'filename': filename,
                                              'source_revision': revision, **context}, record_id=key)
            auth.audit(conn, user['username'], 'rules.backup', 'ok', key)
        return {'id': key, 'filename': filename, 'source_revision': revision}

    @app.get('/api/analyzers/backups/{key}/download')
    def download_rule_backup(key: str, _user=Depends(require('admin')), conn=Depends(db)):
        payload = backup_row(conn, key)['payload']
        return Response(json.dumps(payload['config'], ensure_ascii=False, indent=2) + '\n',
                        media_type='application/json', headers={
                            'Content-Disposition': f'attachment; filename="{payload["filename"]}"'})

    @app.get('/api/analyzers/backups/{key}')
    def get_rule_backup(key: str, _user=Depends(require('admin')), conn=Depends(db)):
        row = backup_row(conn, key)
        return {'config': row['payload']['config'], 'filename': row['payload']['filename'],
                'source_revision': row['payload']['source_revision']}

    @app.post('/api/analyzers/backups/validate')
    def validate_rule_import(body: RuleImport, _user=Depends(require('admin')), conn=Depends(db)):
        try:
            config = validate_rules(body.config)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise HTTPException(400, '규칙 백업 파일의 설정을 확인하세요') from None
        active_rule = latest(conn, 'rules')
        try:
            active_config = validate_rules(active_rule['payload']['config']) if active_rule else load_rules()
            active_revision = active_rule['id'] if active_rule else None
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            active_config, active_revision = load_rules(), None
        return {'config': config,
                'active_config': active_config,
                'rules_revision': active_revision}

    @app.delete('/api/analyzers/backups/{key}')
    def delete_rule_backup(key: str, user=Depends(require('admin')), conn=Depends(db)):
        backup_row(conn, key)
        with conn.transaction():
            conn.execute("DELETE FROM ops_records WHERE id=%s AND kind='rules_backup'", (key,))
            auth.audit(conn, user['username'], 'rules.backup.delete', 'ok', key)
        return {'deleted': key}

    @app.get('/api/scans/targets')
    def scan_targets(_user=Depends(require('admin'))):
        from .target_profiles import registered_targets
        try:
            return {'targets': registered_targets()}
        except (ValueError, OSError, KeyError, TypeError):
            raise HTTPException(400, '서버의 대상·계정 등록 파일을 확인하세요') from None

    def candidate_inputs(conn, scope):
        batch = current_traffic(conn)
        events = batch['payload']['events'] if batch and batch['payload'].get('inventory_signature') == inventory_signature(conn) else []
        result = discover(scope, list_apis(conn), events)
        result['traffic_record_id'] = batch['id'] if batch and events else None
        return result

    @app.post('/api/scans/candidates')
    def candidate_discovery(body: CandidateScope, user=Depends(require('admin')), conn=Depends(db)):
        try:
            return candidate_inputs(conn, body.scope)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            raise HTTPException(400, '대상·허용 경로·계정·한도를 확인하세요') from None

    @app.post('/api/scans/candidates/preview')
    def candidate_preview(body: CandidatePlan, user=Depends(require('admin')), conn=Depends(db)):
        try:
            available = candidate_inputs(conn, body.scope)
            config, provenance = build_plan(body.scope, body.selections, available, user['username'])
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            raise HTTPException(400, '후보·객체·응답 필드·정책 출처를 확인하세요') from None
        preview = preview_scan(ScanPlan(config=config), user, conn)
        metadata = {'scanner': 'candidate-discovery', 'candidates': provenance,
                    'traffic_record_id': available['traffic_record_id'], 'scope': body.scope}
        conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id=%s", (Jsonb(metadata), preview['plan_id']))
        return {**preview, **metadata}

    @app.post('/api/scans/cancel')
    def cancel_scan(body: ScanCancel, user=Depends(require('admin')), conn=Depends(db)):
        with active_lock:
            active = active_scans.get(body.plan_id)
        if not active or active[0] != user['username']:
            raise HTTPException(409, '이 운영자의 실행 중 검사가 없습니다')
        active[1].cancel()
        auth.audit(conn, user['username'], 'scan.cancel', 'ok', body.plan_id)
        return {'status': 'cancelled', 'requests_sent': active[1].requests_sent}

    @app.get('/api/scans')
    def scan_history(_user=Depends(require('viewer')), conn=Depends(db)):
        return {'scans': records(conn, 'scan')}

    def ml_call(action):
        """Run a ml_models operation and turn its errors into the ops {error: ...} responses."""
        try:
            return action()
        except ml_models.MlModelError as problem:
            raise HTTPException(problem.status, problem.message) from None

    @app.get('/api/analyzers/ml-models')
    def list_ml_models(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                       _user=Depends(require('admin')), conn=Depends(db)):
        return ml_models.list_models(conn, context, limit, offset)

    @app.post('/api/analyzers/ml-models')
    def upload_ml_model(body: MlModelUpload, user=Depends(require('admin')), conn=Depends(db)):
        payload, _name = ml_call(lambda: ml_models.validate_upload(body.name, body.detector_name, body.bundle_b64))
        with conn.transaction():
            key = ml_models.insert_model(conn, context, user['username'], payload)
            auth.audit(conn, user['username'], 'ml_model.upload', 'ok', key)
        return {'model': ml_models.model_metadata(conn, context, key)}

    @app.post('/api/analyzers/ml-models/default')
    def use_default_ml_model(body: MlModelRevision, user=Depends(require('admin')), conn=Depends(db)):
        def run():
            return ml_models.use_default(conn, context, user['username'], body.active_revision,
                                         lambda action, target: auth.audit(conn, user['username'], action, 'ok', target))
        result = ml_call(run)
        return {'active_model_id': None, 'active_revision': result['active_revision']}

    @app.post('/api/analyzers/ml-models/{key}/activate')
    def activate_ml_model(key: str, body: MlModelRevision, user=Depends(require('admin')), conn=Depends(db)):
        def run():
            return ml_models.activate(conn, context, user['username'], key, body.active_revision,
                                      lambda action, target: auth.audit(conn, user['username'], action, 'ok', target))
        result = ml_call(run)
        return {'active_model_id': key, 'active_revision': result['active_revision'],
                'model': ml_call(lambda: ml_models.model_metadata(conn, context, key))}

    @app.delete('/api/analyzers/ml-models/{key}')
    def delete_ml_model(key: str, user=Depends(require('admin')), conn=Depends(db)):
        ml_call(lambda: ml_models.delete(conn, context, key,
                                         lambda action, target: auth.audit(conn, user['username'], action, 'ok', target)))
        return {'deleted': key}

    # #286: owner field suggestions and the saved ownership configuration. #288: saving alone does not apply it;
    # with the switch on, the newest saved version is used from the next ingested request on.
    # Same log as the traffic import: the built-in test-api log (demo_path) is not this server's traffic (#292 review).
    suggest_log = gateway_path

    def ownership_call(action):
        try:
            return action()
        except ownership_settings.OwnershipError as problem:
            raise HTTPException(problem.status, problem.message) from None

    def ownership_state(conn, saved=None) -> dict:
        saved = saved if saved is not None else ownership_settings.latest(conn, context)
        _, applied = active_ownership.resolve(conn)
        batch = current_traffic(conn)
        return {'saved': saved, 'running': ownership_source, 'server_log': suggest_log is not None,
                'switch': ownership_settings.switch(conn, context),
                'active': ownership_settings.provenance(applied),
                'applied': applied['source'] == 'saved' and saved is not None and applied['version'] == saved['id'],
                'gateway': active_ownership.gateway,
                'check': ownership_settings.check(batch['payload'].get('events', []) if batch else [], applied['revision']),
                'limits': {'reads': ownership_settings.MIN_READS, 'requesters': ownership_settings.MIN_REQUESTERS,
                           'other': ownership_settings.OTHER_LIMIT, 'no_owner': ownership_settings.MISSING_LIMIT}}

    @app.get('/api/analyzers/ownership')
    def ownership_view(_user=Depends(require('admin')), conn=Depends(db)):
        return ownership_state(conn)

    @app.post('/api/analyzers/ownership/switch')
    def ownership_switch(body: OwnershipSwitch, user=Depends(require('admin')), conn=Depends(db)):
        """#288: turn the use of the saved version on or off. Every change is audited."""
        ownership_call(lambda: ownership_settings.set_switch(
            conn, context, user['username'], body.enabled,
            lambda action, target: auth.audit(conn, user['username'], action, 'ok', target)))
        active_ownership.publish(conn)
        return ownership_state(conn)

    @app.post('/api/analyzers/ownership/suggest')
    def ownership_suggest(body: OwnershipSuggest, _user=Depends(require('admin')), conn=Depends(db)):
        if body.config is not None:
            config = ownership_call(lambda: ownership_settings.validate_config(body.config))
        else:
            saved = ownership_settings.latest(conn, context)
            config = saved['config'] if saved else ownership_source
        if body.text is not None:
            events, counts = read_gateway_log(body.text.splitlines())
            source = {'kind': 'upload', 'parsed': counts['parsed'], 'failed': counts['failed'], 'truncated': False}
        else:
            if suggest_log is None:
                raise HTTPException(409, '서버에 게이트웨이 로그 경로(AP_EYE_GATEWAY_LOG)가 없습니다. 로그를 올려 추천받으세요')
            try:
                events, counts = read_local(suggest_log)
            except (OSError, UnicodeError, ValueError):
                raise HTTPException(409, '서버 게이트웨이 로그를 읽을 수 없습니다. 로그를 올려 추천받으세요') from None
            source = {'kind': 'server', 'parsed': counts['parsed'], 'failed': counts['failed'],
                      'truncated': counts['truncated']}
        templates = spec_templates([row for row in list_apis(conn) if 'openapi' in row['sources']])
        try:
            result = ownership_settings.suggestions(events, config=config, templates=templates)
        except (ValueError, TypeError, KeyError):
            raise HTTPException(400, '로그를 해석할 수 없습니다') from None
        return {**result, 'source': source}

    @app.post('/api/analyzers/ownership')
    def ownership_save(body: OwnershipSave, user=Depends(require('admin')), conn=Depends(db)):
        saved = ownership_call(lambda: ownership_settings.save(
            conn, context, user['username'], body.config, body.revision,
            lambda action, target: auth.audit(conn, user['username'], action, 'ok', target)))
        active_ownership.publish(conn)  # with the switch on, the new version is the one in use (#288)
        return ownership_state(conn, saved)

    @app.post('/api/analyzers/ownership/check')
    def ownership_check(body: OwnershipCheck, _user=Depends(require('admin'))):
        """The configuration as a download would write it, after the same checks as a save (#292 review)."""
        return {'config': ownership_call(lambda: ownership_settings.check_size(
            ownership_settings.validate_config(body.config)))}

    @app.post("/api/scans/preview")
    def preview_scan(body: ScanPlan, user=Depends(require("admin")), conn=Depends(db)):
        model_config = None
        if body.engine == 'artex':
            from ap_eye.scanner.model_settings import ModelSettings
            try:
                model_config = ModelSettings.from_environment(require_key=True).public()
            except ValueError:
                raise HTTPException(400, '서버의 ARTEX 모델 제공자·모델·인증 설정을 확인하세요') from None
        try:
            config = parse_config(body.config)
            if config.max_requests > 200 or config.max_duration_seconds > (900 if body.engine == 'artex' else 60):
                raise ValueError("ops limits")
            # Never allow a web plan to forward arbitrary server secrets.
            if any(not a.auth_env.startswith("AP_EYE_TARGET_") for a in config.accounts):
                raise ValueError("credential namespace")
        except (ValueError, TypeError, KeyError, RecursionError):
            seconds = 900 if body.engine == 'artex' else 60
            raise HTTPException(400, f"로컬 GET 설정을 확인하세요. 최대 200회·{seconds}초, 인증 환경변수는 AP_EYE_TARGET_ 접두사가 필요합니다") from None
        # Prune expired, value-free references on the next valid preview,
        # including leftovers from a restart. Preserve old persisted configs
        # and all scan/audit history; memory expiry still runs independently.
        conn.execute("DELETE FROM ops_records WHERE kind='scan_plan' "
                     "AND payload @> '{\"query_plan_in_memory\": true}'::jsonb "
                     "AND NOT (payload ? 'config') AND at <= now() - interval '10 minutes'")
        warnings = []
        for api in config.apis:
            protected = [(k, v) for k, v in api.query if k not in api.public_query_keys]
            if protected:
                warnings.append(f"{api.key}: 보호 쿼리와 같은 응답 값은 가려져 재사용에 필요한 근거가 빠질 수 있습니다. "
                                "민감하지 않은 조회 조건만 public_query_keys에 지정하세요.")
                short = [k for k, v in protected if 0 < len(v) <= 3]
                if short:
                    warnings.append(f"{api.key}: 짧은 보호 쿼리({', '.join(short)})는 문서 번호·소유자 값과 겹치기 쉽습니다. "
                                    "공개해도 되는 조건인지 확인하세요. 자동으로 공개 처리하지 않습니다.")
        if body.engine == 'artex' or any(api.query for api in config.apis):
            # Keep query values only in this process for the existing ten-minute approval window.
            with query_plan_lock:
                if len(query_plans) >= 100:
                    raise HTTPException(429, "대기 중인 검사 미리보기가 너무 많습니다. 잠시 후 다시 시도하세요")
                key = save(conn, "scan_plan", user, {"query_plan_in_memory": True, "engine": body.engine,
                                                    "max_llm_calls": body.max_llm_calls, "model_config": model_config})
                timer = threading.Timer(600, expire_query_plan, args=(key,))
                timer.daemon = True
                query_plans[key] = (user["username"], config, time.monotonic() + 600, timer)
                timer.start()
        else:
            key = save(conn, "scan_plan", user, {"config": body.config})
        return {"plan_id": key, "target": config.base_url, "requests": config.request_count, "warnings": warnings,
                "model": model_config,
                "execution": {"scanner": body.engine, "llm_used": False if body.engine == 'configured' else None},
                "max_llm_calls": body.max_llm_calls if body.engine == 'artex' else 0,
                "max_requests": config.max_requests, "seconds": config.max_duration_seconds,
                "request_interval_ms": config.request_interval_ms,
                "apis": [{"key": api.key, "path": api.request_path(obj.object_id),
                          "public_query_keys": list(api.public_query_keys),
                          "query_reuse_ready": (all(k in api.public_query_keys for k, _ in api.query) or query_keys.active_id is not None),
                          "object": obj.object_id, "owner": obj.owner_account, "readers": list(obj.reader_accounts),
                          "response": api.evidence_fields(), "object_type": api.object_type,
                          "representation": api.representation,
                          "policy": obj.policy.as_dict() if obj.policy else None}
                         for api in config.apis for obj in api.objects],
                "accounts": [{"name": a.name, "principal": a.principal, "role": a.role,
                              "tenant_id": a.tenant_id, "groups": list(a.groups) if a.groups is not None else None,
                              "assertion_ref": a.assertion_ref, "verification": "unverified", "auth_type": a.auth_type,
                              "env": a.auth_env, "configured": bool(os.environ.get(a.auth_env))} for a in config.accounts]}

    def perform_scan(conn, key, config, plan, scan_info, user, boundary, approved_at):
        try:
            try:
                result = scan_target(config, approved=True, boundary=boundary, run_id=key, approval_ref=scan_info['plan_id'],
                                     approval_source='ops', approved_by=user['username'], approved_at=approved_at,
                                     query_keys=query_keys)
                result = honor_cancel(result, boundary)
            except ScopeDenied as error:
                if error.reason != 'run_cancelled':
                    raise
                result = cancelled_result(boundary)
            result['execution']['scanner'] = plan.get('scanner', 'configured')
            result['candidate_provenance'] = plan.get('candidates', [])
            result['traffic_record_id'] = plan.get('traffic_record_id')
        except Exception:
            save_scan_failure(conn, key, scan_info, user)
            raise HTTPException(400, '검사를 완료하지 못했습니다. 실행 이력을 확인하세요') from None
        payload = {**context, **scan_info, 'status': 'cancelled' if result.get('reason') == 'run_cancelled' else 'completed',
                   'state': 'open', 'result': result}
        with conn.transaction():
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), key))
            auth.audit(conn, user['username'], 'scan.finish', 'ok', key, {'requests': result['requests_sent']})
        return {'id': key, **payload}

    def save_scan_failure(conn, key, scan_info, user):
        conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s',
                     (Jsonb({**context, **scan_info, 'status': 'failed', 'state': 'open', 'result': None,
                             'error': '실행 경계·인증 환경변수·대상 연결을 확인하세요'}), key))
        auth.audit(conn, user['username'], 'scan.finish', 'failed', key)

    def release_scan(plan_id):
        with active_lock:
            active_scans.pop(plan_id, None)
        scan_lock.release()

    def background_scan(key, config, plan, scan_info, user, boundary, approved_at):
        # Own the DB connection: request dependency lifetimes differ across FastAPI versions.
        try:
            with contextmanager(db)() as conn:
                try:
                    perform_scan(conn, key, config, plan, scan_info, user, boundary, approved_at)
                except HTTPException:
                    pass  # Failure is already persisted; no transport exception text in logs.
        finally:
            release_scan(scan_info['plan_id'])

    @app.post("/api/scans/run")
    def execute_scan(body: ScanRun, background_tasks: BackgroundTasks, user=Depends(require("admin")), conn=Depends(db)):
        if not body.approved:
            raise HTTPException(400, "미리보기 범위를 확인하고 명시적으로 승인하세요")
        approved_at = datetime.now(timezone.utc).isoformat()
        if not scan_lock.acquire(blocking=False):
            raise HTTPException(409, "다른 검사가 실행 중입니다")
        dispatched = False
        try:
            if app.state.artex_runs.busy(conn):
                raise HTTPException(409, "ARTEX 실행 종료를 먼저 확인하세요")
            plan = lookup(conn, body.plan_id, "scan_plan", user)
            ephemeral = plan.get("query_plan_in_memory") is True
            if ephemeral:
                with query_plan_lock:
                    stored = query_plans.get(body.plan_id)
                    if not stored or stored[0] != user["username"] or time.monotonic() >= stored[2]:
                        raise HTTPException(409, "검사 미리보기가 만료됐거나 서버가 재시작됐습니다. 다시 확인하세요")
                    config = stored[1]
            else:
                config = parse_config(plan["config"])
                # A pre-fix DB record can contain query secrets; do not copy or execute it.
                if any(api.query for api in config.apis):
                    raise HTTPException(400, "이전 형식의 쿼리 계획입니다. 미리보기를 다시 만드세요")
            def consume():
                consumed = conn.execute("DELETE FROM ops_records WHERE id=%s AND kind='scan_plan' RETURNING id", (body.plan_id,)).fetchone()
                if not consumed:
                    raise HTTPException(409, "이미 사용한 승인입니다")
                if ephemeral:
                    with query_plan_lock:
                        stored = query_plans.pop(body.plan_id, None)
                        if not stored or time.monotonic() >= stored[2]:
                            raise HTTPException(409, "검사 미리보기가 만료됐습니다. 다시 확인하세요")
                        stored[3].cancel()
            if plan.get('engine') == 'artex':
                from ap_eye.scanner.model_settings import ModelSettings
                try:
                    selected_model = ModelSettings.from_environment(require_key=True).public()
                except ValueError:
                    raise HTTPException(409, '서버 모델 설정을 확인하고 미리보기를 다시 만드세요') from None
                if plan.get('model_config') != selected_model:
                    raise HTTPException(409, '모델 설정이 바뀌었습니다. 미리보기부터 다시 승인하세요')
                try:
                    payload = app.state.artex_runs.start(conn, config=config, username=user['username'],
                        approval_ref=body.plan_id, approved_at=approved_at, query_keys=query_keys,
                        environ={a.auth_env: os.environ.get(a.auth_env, '') for a in config.accounts},
                        max_llm_calls=plan['max_llm_calls'], context={**context, 'model': selected_model}, consume=consume)
                except ValueError:
                    raise HTTPException(409, '실행 중인 검사·인증 설정·승인 범위를 확인하세요') from None
                return JSONResponse(payload, status_code=202)
            # Existing configured flow remains synchronous.
            consume()
            scan_info = {'plan_id': body.plan_id, 'target': config.name,
                         'expected_requests': config.request_count, 'scanner': plan.get('scanner', 'configured')}
            key = save(conn, "scan", user, {**scan_info, "status": "running", "state": "open", "result": None})
            auth.audit(conn, user["username"], "scan.start", "ok", key)
            try:
                boundary = ScanBoundary(config, approved=True, environ={a.auth_env: os.environ.get(a.auth_env, '') for a in config.accounts})
            except Exception:
                save_scan_failure(conn, key, scan_info, user)
                raise HTTPException(400, "검사를 완료하지 못했습니다. 실행 이력을 확인하세요") from None
            with active_lock:
                active_scans[body.plan_id] = (user['username'], boundary)
            if body.background:
                background_tasks.add_task(background_scan, key, config, plan, scan_info, user, boundary, approved_at)
                dispatched = True
                return JSONResponse({'id': key, **scan_info, 'status': 'running'}, status_code=202)
            return perform_scan(conn, key, config, plan, scan_info, user, boundary, approved_at)
        finally:
            if not dispatched:
                release_scan(body.plan_id)

    @app.get('/api/scans/{key}')
    def scan_status(key: str, _user=Depends(require('viewer')), conn=Depends(db)):
        row = conn.execute("SELECT id,username,payload FROM ops_records WHERE id=%s AND kind='scan'", (key,)).fetchone()
        if not row:
            raise HTTPException(404, '없는 검사입니다')
        history = conn.execute("SELECT id,payload FROM ops_records WHERE kind='scan_judgment' AND payload->>'scan_id'=%s ORDER BY at,id", (key,)).fetchall()
        refs = list({item['payload']['policy_ref'] for item in history})
        policies = conn.execute("SELECT id,payload FROM ops_records WHERE kind='scan_policy' AND id=ANY(%s) ORDER BY id", (refs,)).fetchall()
        return {**row, 'judgments': history, 'policies': policies}

    @app.post('/api/scans/{key}/cancel')
    def cancel_scan(key: str, _body: Body, user=Depends(require('admin')), conn=Depends(db)):
        try:
            payload = app.state.artex_runs.cancel(conn, key, user['username'])
        except KeyError:
            raise HTTPException(404, '취소할 ARTEX 검사가 없습니다') from None
        return {'id': key, 'payload': payload}

    @app.post('/api/scans/{key}/judgments')
    def rejudge_scan(key: str, body: Rejudge, user=Depends(require('admin')), conn=Depends(db)):
        if not body.adopt:
            raise HTTPException(400, '검사 실행과 별도로 정책 채택을 확인하세요')
        from .judgments import rejudge
        try:
            value = rejudge(conn, scan_id=key, username=user['username'], config_value=body.historical_config,
                            policy_id=body.policy_id, version=body.policy_version, source_ref=body.source_ref,
                            query_keys=query_keys)
        except (ValueError, KeyError, TypeError):
            raise HTTPException(409, '완료 근거·정책 버전·과거 조건 및 비교 키를 확인하세요') from None
        auth.audit(conn, user['username'], 'scan.rejudge', 'held', key, {'judgment_id': value['id']})
        return value

    def stage2_source(conn, key):
        # A result ID must belong to the server's traffic environment, even when
        # supplied directly instead of selected from the overview's latest 50.
        row = conn.execute("SELECT a.payload FROM ops_records a JOIN ops_records t "
                           "ON t.id=a.payload->>'batch_id' AND t.kind='traffic' "
                           "WHERE a.id=%s AND a.kind='analysis' AND " + traffic_scope(test_source, 't.'), (key,)).fetchone()
        if not row:
            raise HTTPException(404, '없는 분석 결과입니다')
        return row['payload']

    @app.get('/api/results/{key}/stage2')
    def read_stage2(key: str, _user=Depends(require('viewer')), conn=Depends(db)):
        payload = stage2_source(conn, key)
        return {'current': stage2_jobs.current(conn, key, payload),
                'history': [stage2_jobs.public(row) for row in stage2_jobs._rows(conn, key)]}

    @app.post('/api/results/{key}/stage2', status_code=202)
    def retry_stage2(key: str, _body: Body, user=Depends(require('analyst')), conn=Depends(db)):
        payload = stage2_source(conn, key)
        return stage2_jobs.enqueue(conn, key, payload, user['username'], retry=True,
                                   ownership=active_ownership)

    @app.post("/api/results/{key}/explain")
    def explain(key: str, user=Depends(require("analyst")), conn=Depends(db)):
        """Ask the local model to explain one saved analysis. The text is not a BOLA verdict."""
        row = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind='analysis'", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "없는 분석 결과입니다")
        if not explain_lock.acquire(blocking=False):
            raise HTTPException(409, "다른 상세 분석이 실행 중입니다")
        try:
            # Never raises: model failure, timeout and skipped cases come back as a status + fixed error_code.
            result = analyze_anomaly(row["payload"].get("result") or {}, analysis_id=key)
        finally:
            explain_lock.release()
        with conn.transaction():
            conn.execute("INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,'explanation',%s,%s) "
                         "ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload, username=EXCLUDED.username, at=now()",
                         (f"explain-{key}", user["username"], Jsonb(result)))
            auth.audit(conn, user["username"], "analysis.explain", result["status"], key, {"error_code": result["error_code"]})
        return result

    @app.post("/api/results/{key}/state")
    def action(key: str, body: Action, user=Depends(require("analyst")), conn=Depends(db)):
        if body.state not in {"open", "reviewing", "resolved"}:
            raise HTTPException(400, "조치 상태가 올바르지 않습니다")
        with conn.transaction():
            row = conn.execute("UPDATE ops_records SET payload=jsonb_set(payload,'{state}',%s) WHERE id=%s AND kind IN ('analysis','scan') RETURNING id",
                               (Jsonb(body.state), key)).fetchone()
            if not row:
                raise HTTPException(404, "없는 결과입니다")
            auth.audit(conn, user["username"], "result.state", "ok", key, {"state": body.state})
        return {"state": body.state}
