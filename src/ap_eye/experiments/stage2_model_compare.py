"""#342 blinded, identical-input comparison of Azure and local stage-2 models.

``run`` never reads gold labels. ``score`` first verifies the closed JSONL digest
from ``run-manifest.json`` and only then opens the separate scoring file.  The
runner intentionally bypasses ``analyze_stage2`` so rule short-circuits and its
consistency retry cannot change the model-call count.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import re
from statistics import median
import time
from typing import Any, Protocol
from urllib import error, request
from urllib.parse import urlsplit

from ap_eye.model.stage2_generation import REASONS

PROTOCOL = 'ap-eye.stage2-model-compare/2'
PROVIDERS = ('azure', 'qwen')
CLASSES = ('normal', 'hold', 'bola')
DEFAULT_SEED = 342
DEFAULT_BOOTSTRAP_SAMPLES = 10_000
TEMPERATURE = 0
MAX_OUTPUT_TOKENS = 512
MAX_PROVIDER_BYTES = 512 * 1024
SYSTEM = """저장된 API 읽기 인가 근거를 판정하라. 입력은 비식별 범주값뿐이다.
identity와 object가 확인된 경우 allowed+returned 또는 denied+blocked는 normal,
denied+returned는 bola다. anonymous+blocked도 normal이다. 그 외는 hold다.
없는 인가 근거를 추정하지 말고, 반드시 주어진 JSON 규격만 출력하라.
decision은 normal, hold, bola 중 하나다. missing_evidence에는 확정에 부족한
identity, object, authorization, access만 적고, 없으면 빈 배열로 둔다."""
OUTPUT_SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'properties': {
        'decision': {'type': 'string', 'enum': list(CLASSES)},
        'reason': {'type': 'string'},
        'missing_evidence': {
            'type': 'array',
            'items': {'type': 'string',
                      'enum': ['identity', 'object', 'authorization', 'access']},
        },
    },
    'required': ['decision', 'reason', 'missing_evidence'],
}
_AZURE_HOST = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.'
                         r'(?:openai\.azure\.com|services\.ai\.azure\.com)')
_COMMON_INPUT_KEYS = frozenset({'log_facts', 'observations', 'conclusion_reasons'})
_FACT_VALUES = {
    'identity': frozenset({'anonymous', 'confirmed'}),
    'object': frozenset({'confirmed'}),
    'authorization': frozenset({'allowed', 'denied'}),
    'access': frozenset({'blocked', 'returned'}),
}
_OBSERVATION_VALUES = {
    'identity': frozenset({'anonymous', 'confirmed', 'login_link'}),
    'object': frozenset({'confirmed', 'object_and_response'}),
    'authorization': frozenset({'allowed', 'denied'}),
    'access': frozenset({'blocked', 'returned'}),
}
_OBSERVATION_REFS = {f'ev:session:{kind}': kind for kind in _FACT_VALUES}


class EvaluationError(ValueError):
    """An immutable input or stored evaluation artifact is invalid."""


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = request.build_opener(request.ProxyHandler({}), _NoRedirect())


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':')).encode('utf-8')


def digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _exclusive_json(path: Path, value: Any) -> None:
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def _jsonl(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError as exc:
            raise EvaluationError(f'invalid JSONL row {number}') from exc
        if not isinstance(value, dict):
            raise EvaluationError(f'JSONL row {number} is not an object')
        rows.append(value)
    return rows


def _finite_number(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _nonnegative_int(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


@dataclass(frozen=True)
class LockedCase:
    case_id: str
    common_input: dict[str, Any]
    source_summary_sha256: str
    shared_request: dict[str, Any]
    shared_request_sha256: str
    facts: dict[str, str]
    evidence_catalog: dict[str, str]


@dataclass(frozen=True)
class Cohort:
    lock_path: Path
    inputs_path: Path
    lock_sha256: str
    inputs_sha256: str
    cohort_id: str
    cases: tuple[LockedCase, ...]


def _default_inputs_path(lock_path: Path) -> Path:
    suffix = '.lock.json'
    if lock_path.name.endswith(suffix):
        return lock_path.with_name(lock_path.name[:-len(suffix)] + '.jsonl')
    return lock_path.with_name('inputs.jsonl')


def _catalog(common: dict) -> dict[str, str]:
    observations = common.get('observations')
    if not isinstance(observations, dict):
        raise EvaluationError('common_input.observations must be an object')
    result = {}
    for ref, value in observations.items():
        kind = _OBSERVATION_REFS.get(ref)
        if kind is None:
            raise EvaluationError('common_input contains a non-allowlisted observation ref')
        if value not in _OBSERVATION_VALUES[kind]:
            raise EvaluationError('common_input contains a non-allowlisted observation state')
        result[ref] = kind
    return result


def _shared_request(common: dict) -> tuple[dict, dict[str, str], dict[str, str]]:
    if set(common) != _COMMON_INPUT_KEYS:
        raise EvaluationError('common_input keys do not match the external-transfer allowlist')
    if common.get('conclusion_reasons') != REASONS:
        raise EvaluationError('common_input conclusion reasons are not the fixed allowlist')
    facts = common.get('log_facts')
    if not isinstance(facts, dict):
        raise EvaluationError('common_input.log_facts must be an object')
    for kind, value in facts.items():
        if kind not in _FACT_VALUES:
            raise EvaluationError('common_input contains a non-allowlisted fact kind')
        if value not in _FACT_VALUES[kind]:
            raise EvaluationError('common_input contains a non-allowlisted fact state')
    catalog = _catalog(common)
    packet = {'system': SYSTEM, 'user': canonical(common).decode('utf-8'),
              # The minimal common contract avoids provider-specific constrained-decoding
              # behavior. Production's richer explanation contract is measured separately.
              'schema': OUTPUT_SCHEMA,
              'temperature': TEMPERATURE, 'max_output_tokens': MAX_OUTPUT_TOKENS}
    return packet, facts, catalog


def load_cohort(lock_path: Path, inputs_path: Path | None = None) -> Cohort:
    """Load and cross-check the immutable lock plus its private-label-free JSONL."""
    inputs_path = inputs_path or _default_inputs_path(lock_path)
    lock_raw, inputs_raw = lock_path.read_bytes(), inputs_path.read_bytes()
    try:
        lock = json.loads(lock_raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise EvaluationError('cohort lock is not valid JSON') from exc
    if (not isinstance(lock, dict) or not isinstance(lock.get('cohort_id'), str)
            or not isinstance(lock.get('records'), list) or not lock['records']):
        raise EvaluationError('cohort lock must contain cohort_id and records')
    input_rows = _jsonl(inputs_path)
    rows = {row.get('case_id'): row for row in input_rows}
    if (len(rows) != len(input_rows) or None in rows
            or {row.get('case_id') for row in lock['records']} != set(rows)):
        raise EvaluationError('lock and JSONL case IDs differ or repeat')
    cases = []
    for locked in lock['records']:
        if not isinstance(locked, dict):
            raise EvaluationError('lock record must be an object')
        case_id = locked.get('case_id')
        if not isinstance(case_id, str) or not case_id.strip():
            raise EvaluationError('case ID must be a non-empty string')
        row = rows[case_id]
        common = row.get('common_input')
        if not isinstance(common, dict):
            raise EvaluationError('common_input must be an object')
        source_hash = digest(canonical(common))
        if (row.get('shared_input_sha256') != source_hash
                or locked.get('shared_input_sha256') != source_hash
                or row.get('stored_input_digest') != locked.get('stored_input_digest')
                or row.get('source_manifest') != locked.get('source_manifest')):
            raise EvaluationError(f'locked source mismatch for {case_id}')
        packet, facts, catalog = _shared_request(common)
        cases.append(LockedCase(case_id, common, source_hash, packet,
                                digest(canonical(packet)), facts, catalog))
    return Cohort(lock_path, inputs_path, digest(lock_raw), digest(inputs_raw),
                  lock['cohort_id'], tuple(cases))


def build_schedule(cases: tuple[LockedCase, ...], seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Persist a single-threaded, fixed-seed AB/BA counterbalanced schedule."""
    rng = random.Random(seed)
    case_order = [case.case_id for case in cases]
    rng.shuffle(case_order)
    base = list(PROVIDERS)
    if rng.randrange(2):
        base.reverse()
    entries, sequence = [], 0

    def add(case_id: str, provider: str, purpose: str, repeat: int,
            pair: list[str], position: int) -> None:
        nonlocal sequence
        sequence += 1
        entries.append({'sequence': sequence, 'case_id': case_id, 'provider': provider,
                        'purpose': purpose, 'repeat': repeat, 'pair_order': '/'.join(pair),
                        'provider_position': position})

    for position, provider in enumerate(base, 1):
        add(case_order[0], provider, 'warmup', 0, base, position)
    # Quality is fully closed before timing repeats start. Each adjacent pair uses
    # the same case, while first-provider counts differ by at most one.
    for phase_index, (purpose, repeat) in enumerate((('quality', 0), ('timing', 1), ('timing', 2))):
        for case_index, case_id in enumerate(case_order):
            pair = list(base)
            if (case_index + phase_index) % 2:
                pair.reverse()
            for position, provider in enumerate(pair, 1):
                add(case_id, provider, purpose, repeat, pair, position)
    return {'protocol': PROTOCOL, 'seed': seed, 'providers': list(PROVIDERS), 'concurrency': 1,
            'warmups_per_provider': 1, 'quality_calls_per_case_provider': 1,
            'timing_repeats_per_case_provider': 2, 'case_order': case_order, 'entries': entries}


@dataclass
class ProviderReply:
    envelope_sha256: str
    outcome: str = 'ok'
    error_code: str | None = None
    http_status: int | None = None
    response_text: str | None = None
    model_version: str | None = None
    model_digest: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    total_duration_seconds: float | None = None
    load_duration_seconds: float | None = None
    prompt_eval_duration_seconds: float | None = None
    eval_duration_seconds: float | None = None


class ModelProvider(Protocol):
    name: str

    def invoke(self, shared_request: dict[str, Any]) -> ProviderReply: ...


def _read_provider_json(call: request.Request, timeout: float) -> dict:
    with _OPENER.open(call, timeout=timeout) as response:
        raw = response.read(MAX_PROVIDER_BYTES + 1)
    if len(raw) > MAX_PROVIDER_BYTES:
        raise EvaluationError('provider_response_too_large')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise EvaluationError('invalid_provider_response')
    return value


def _azure_origin(value: str) -> str:
    parsed = urlsplit(value.strip())
    if (parsed.scheme != 'https' or not _AZURE_HOST.fullmatch(parsed.hostname or '')
            or parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment
            or parsed.path.rstrip('/') not in ('', '/openai/v1', '/openai/v1/responses')):
        raise EvaluationError('invalid Azure HTTPS resource endpoint')
    return f'https://{parsed.hostname}'


class AzureProvider:
    name = 'azure'

    def __init__(self, *, endpoint: str, model: str = 'ap-eye-41mini', timeout: float = 120,
                 api_key_env: str = 'AP_EYE_STAGE2_AZURE_API_KEY') -> None:
        self.endpoint = _azure_origin(endpoint)
        self.model = model
        self.timeout = timeout
        self.api_key_env = api_key_env

    def _payload(self, shared: dict[str, Any]) -> dict:
        return {'model': self.model,
                'input': [{'role': 'system', 'content': shared['system']},
                          {'role': 'user', 'content': shared['user']}],
                'temperature': shared['temperature'],
                'max_output_tokens': shared['max_output_tokens'], 'store': False,
                'text': {'format': {'type': 'json_schema', 'name': 'ap_eye_stage2_compare',
                                    'strict': True, 'schema': shared['schema']}}}

    def invoke(self, shared_request: dict[str, Any]) -> ProviderReply:
        payload = self._payload(shared_request)
        envelope = digest(canonical(payload))
        key = os.environ.get(self.api_key_env, '').strip()
        if not key or any(not 33 <= ord(character) <= 126 for character in key):
            return ProviderReply(envelope, 'unavailable', 'config_invalid')
        call = request.Request(f'{self.endpoint}/openai/v1/responses', data=canonical(payload),
                               headers={'Content-Type': 'application/json', 'api-key': key}, method='POST')
        try:
            body = _read_provider_json(call, self.timeout)
        except error.HTTPError as exc:
            if exc.code in (401, 403, 404) or 300 <= exc.code < 400:
                outcome, code = 'unavailable', 'provider_unavailable'
            elif exc.code in (408, 504):
                outcome, code = 'timeout', 'provider_timeout'
            else:
                outcome, code = 'call_failed', 'provider_http_error'
            return ProviderReply(envelope, outcome, code, exc.code)
        except TimeoutError:
            return ProviderReply(envelope, 'timeout', 'provider_timeout')
        except error.URLError as exc:
            timed_out = isinstance(getattr(exc, 'reason', None), TimeoutError)
            return ProviderReply(envelope, 'timeout' if timed_out else 'unavailable',
                                 'provider_timeout' if timed_out else 'provider_unavailable')
        except (OSError, UnicodeDecodeError, ValueError, EvaluationError):
            return ProviderReply(envelope, 'call_failed', 'invalid_provider_response')
        status = body.get('status')
        if status == 'incomplete':
            reason = (body.get('incomplete_details') or {}).get('reason')
            return ProviderReply(envelope, 'truncated' if reason == 'max_output_tokens' else 'call_failed',
                                 'response_truncated' if reason == 'max_output_tokens' else 'provider_error',
                                 model_version=body.get('model'))
        if status != 'completed' or body.get('error'):
            return ProviderReply(envelope, 'call_failed', 'provider_error',
                                 model_version=body.get('model'))
        text = ''.join(part.get('text', '') for item in body.get('output', []) if isinstance(item, dict)
                       for part in item.get('content', []) if isinstance(part, dict)
                       and part.get('type') == 'output_text' and isinstance(part.get('text'), str))
        usage = body.get('usage') if isinstance(body.get('usage'), dict) else {}
        input_details = usage.get('input_tokens_details') if isinstance(usage.get('input_tokens_details'), dict) else {}
        output_details = usage.get('output_tokens_details') if isinstance(usage.get('output_tokens_details'), dict) else {}
        return ProviderReply(envelope, response_text=text,
                             model_version=body.get('model') if isinstance(body.get('model'), str) else self.model,
                             input_tokens=_nonnegative_int(usage.get('input_tokens')),
                             output_tokens=_nonnegative_int(usage.get('output_tokens')),
                             cached_input_tokens=_nonnegative_int(input_details.get('cached_tokens')),
                             reasoning_tokens=_nonnegative_int(output_details.get('reasoning_tokens')),
                             total_tokens=_nonnegative_int(usage.get('total_tokens')))


def _local_origin(value: str) -> str:
    parsed = urlsplit(value.strip())
    if (parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1')
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip('/')):
        raise EvaluationError('Ollama endpoint must be a local HTTP origin')
    host = f'[{parsed.hostname}]' if parsed.hostname == '::1' else parsed.hostname
    return f'http://{host}:{parsed.port or 11434}'


class OllamaProvider:
    name = 'qwen'

    def __init__(self, *, endpoint: str = 'http://127.0.0.1:21434', model: str = 'qwen3.5:4b',
                 timeout: float = 150, num_ctx: int = 16_384) -> None:
        self.endpoint = _local_origin(endpoint)
        self.model = model
        self.timeout = timeout
        self.num_ctx = num_ctx
        self._digest: str | None = None

    def _payload(self, shared: dict[str, Any]) -> dict:
        return {'model': self.model, 'stream': False, 'think': False, 'keep_alive': '5m',
                'messages': [{'role': 'system', 'content': shared['system']},
                             {'role': 'user', 'content': shared['user']}],
                'format': shared['schema'],
                'options': {'temperature': shared['temperature'],
                            'num_predict': shared['max_output_tokens'], 'num_ctx': self.num_ctx}}

    def _model_digest(self) -> str | None:
        if self._digest is not None:
            return self._digest
        body = _read_provider_json(request.Request(f'{self.endpoint}/api/tags', method='GET'), self.timeout)
        models = body.get('models') if isinstance(body.get('models'), list) else []
        found = next((item for item in models if isinstance(item, dict)
                      and item.get('name') == self.model and isinstance(item.get('digest'), str)), None)
        self._digest = found['digest'] if found else None
        return self._digest

    def invoke(self, shared_request: dict[str, Any]) -> ProviderReply:
        payload = self._payload(shared_request)
        envelope = digest(canonical(payload))
        try:
            model_digest = self._model_digest()
        except (error.HTTPError, error.URLError, TimeoutError, OSError, ValueError, EvaluationError):
            return ProviderReply(envelope, 'unavailable', 'provider_unavailable')
        if not model_digest:
            return ProviderReply(envelope, 'unavailable', 'model_unavailable')
        call = request.Request(f'{self.endpoint}/api/chat', data=canonical(payload),
                               headers={'Content-Type': 'application/json'}, method='POST')
        try:
            body = _read_provider_json(call, self.timeout)
        except error.HTTPError as exc:
            outcome = 'unavailable' if exc.code == 404 or 300 <= exc.code < 400 else 'call_failed'
            return ProviderReply(envelope, outcome, 'provider_unavailable' if outcome == 'unavailable'
                                 else 'provider_http_error', exc.code, model_digest=model_digest)
        except TimeoutError:
            return ProviderReply(envelope, 'timeout', 'provider_timeout', model_digest=model_digest)
        except error.URLError as exc:
            timed_out = isinstance(getattr(exc, 'reason', None), TimeoutError)
            return ProviderReply(envelope, 'timeout' if timed_out else 'unavailable',
                                 'provider_timeout' if timed_out else 'provider_unavailable',
                                 model_digest=model_digest)
        except (OSError, UnicodeDecodeError, ValueError, EvaluationError):
            return ProviderReply(envelope, 'call_failed', 'invalid_provider_response',
                                 model_digest=model_digest)
        reason = body.get('done_reason')
        message = body.get('message') if isinstance(body.get('message'), dict) else {}
        text = message.get('content') if isinstance(message.get('content'), str) else None
        outcome, code = 'ok', None
        if body.get('done') is False or reason == 'length':
            outcome, code = 'truncated', 'response_truncated'
        elif body.get('error') or text is None:
            outcome, code = 'call_failed', 'provider_error'

        def seconds(name: str) -> float | None:
            value = _nonnegative_int(body.get(name))
            return value / 1_000_000_000 if value is not None else None

        input_tokens = _nonnegative_int(body.get('prompt_eval_count'))
        output_tokens = _nonnegative_int(body.get('eval_count'))
        total_tokens = (input_tokens + output_tokens
                        if input_tokens is not None and output_tokens is not None else None)
        return ProviderReply(envelope, outcome, code, response_text=text,
                             model_version=body.get('model') if isinstance(body.get('model'), str) else self.model,
                             model_digest=model_digest,
                             input_tokens=input_tokens, output_tokens=output_tokens,
                             total_tokens=total_tokens,
                             total_duration_seconds=seconds('total_duration'),
                             load_duration_seconds=seconds('load_duration'),
                             prompt_eval_duration_seconds=seconds('prompt_eval_duration'),
                             eval_duration_seconds=seconds('eval_duration'))


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise _DuplicateKey('duplicate JSON key')
    return value


def _schema_error(value: Any, schema: Any, path: str = '$') -> str | None:
    """Validate the JSON-Schema subset emitted by ``generation_schema``."""
    if not isinstance(schema, dict):
        return f'{path}: invalid schema'
    if 'anyOf' in schema:
        choices = schema['anyOf']
        if not isinstance(choices, list) or not any(_schema_error(value, choice, path) is None
                                                   for choice in choices):
            return f'{path}: no anyOf branch matched'
    if 'const' in schema and value != schema['const']:
        return f'{path}: const mismatch'
    if 'enum' in schema and value not in schema['enum']:
        return f'{path}: enum mismatch'
    kind = schema.get('type')
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    matches = {'object': isinstance(value, dict), 'array': isinstance(value, list),
               'string': isinstance(value, str),
               'number': isinstance(value, (int, float)) and not isinstance(value, bool),
               'integer': type(value) is int, 'boolean': isinstance(value, bool), 'null': value is None}
    if kinds and not any(matches.get(item, False) for item in kinds):
        return f'{path}: type mismatch'
    if isinstance(value, dict):
        required, properties = schema.get('required', []), schema.get('properties', {})
        if not isinstance(required, list) or any(key not in value for key in required):
            return f'{path}: required field missing'
        if not isinstance(properties, dict):
            return f'{path}: invalid properties'
        if schema.get('additionalProperties') is False and any(key not in properties for key in value):
            return f'{path}: additional field'
        for key, item in value.items():
            if key in properties:
                problem = _schema_error(item, properties[key], f'{path}.{key}')
                if problem:
                    return problem
    if isinstance(value, list):
        if type(schema.get('minItems', 0)) is int and len(value) < schema.get('minItems', 0):
            return f'{path}: too few items'
        if type(schema.get('maxItems')) is int and len(value) > schema['maxItems']:
            return f'{path}: too many items'
        items = schema.get('items')
        if isinstance(items, dict):
            for index, item in enumerate(value):
                problem = _schema_error(item, items, f'{path}[{index}]')
                if problem:
                    return problem
        elif isinstance(items, list):
            if schema.get('additionalItems') is False and len(value) > len(items):
                return f'{path}: additional item'
            for index, child in enumerate(items[:len(value)]):
                problem = _schema_error(value[index], child, f'{path}[{index}]')
                if problem:
                    return problem
    if isinstance(value, str):
        if type(schema.get('minLength')) is int and len(value) < schema['minLength']:
            return f'{path}: too short'
        if type(schema.get('maxLength')) is int and len(value) > schema['maxLength']:
            return f'{path}: too long'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if _finite_number(schema.get('minimum')) is not None and value < schema['minimum']:
            return f'{path}: below minimum'
        if _finite_number(schema.get('maximum')) is not None and value > schema['maximum']:
            return f'{path}: above maximum'
    return None


def normalize_label(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return {'normal': 'normal', '정상': 'normal', 'hold': 'hold', 'pending': 'hold',
            '보류': 'hold', 'bola': 'bola'}.get(value.strip().casefold())


def validate_output(text: str | None, case: LockedCase) -> tuple[str, str | None, str | None]:
    if not isinstance(text, str) or not text.strip():
        return 'format_error', None, 'empty_response'
    try:
        value = json.loads(text, object_pairs_hook=_unique_object)
    except _DuplicateKey:
        return 'format_error', None, 'duplicate_json_key'
    except (ValueError, RecursionError):
        return 'format_error', None, 'invalid_json'
    if _schema_error(value, case.shared_request['schema']):
        return 'format_error', None, 'schema_mismatch'
    decision = normalize_label(value.get('decision') if isinstance(value, dict) else None)
    if decision is None:
        return 'format_error', None, 'invalid_decision'
    if not value['reason'].strip():
        return 'contract_error', None, 'empty_reason'
    if len(value['missing_evidence']) != len(set(value['missing_evidence'])):
        return 'contract_error', None, 'duplicate_missing_evidence'
    return 'ok', decision, None


def _call_record(entry: dict, case: LockedCase, reply: ProviderReply,
                 elapsed: float, pacing_wait: float = 0) -> dict[str, Any]:
    outcome, decision, error_code = reply.outcome, None, reply.error_code
    if outcome == 'ok':
        outcome, decision, error_code = validate_output(reply.response_text, case)
    value = {**entry, 'source_summary_sha256': case.source_summary_sha256,
             'shared_request_sha256': case.shared_request_sha256,
             'provider_envelope_sha256': reply.envelope_sha256,
             'response_sha256': digest(reply.response_text.encode('utf-8'))
             if isinstance(reply.response_text, str) else None,
             'model_version': reply.model_version, 'model_digest': reply.model_digest,
             'wall_seconds': round(elapsed, 6),
             'pacing_wait_seconds': round(pacing_wait, 6),
             'outcome': outcome, 'error_code': error_code,
             'http_status': reply.http_status, 'decision': decision,
             'input_tokens': reply.input_tokens, 'output_tokens': reply.output_tokens,
             'cached_input_tokens': reply.cached_input_tokens,
             'reasoning_tokens': reply.reasoning_tokens,
             'total_tokens': reply.total_tokens,
             'total_duration_seconds': reply.total_duration_seconds,
             'load_duration_seconds': reply.load_duration_seconds,
             'prompt_eval_duration_seconds': reply.prompt_eval_duration_seconds,
             'eval_duration_seconds': reply.eval_duration_seconds, 'recorded_at': _utc_now()}
    # The designated no-retry quality answer is the only raw model text retained.
    if entry['purpose'] == 'quality' and isinstance(reply.response_text, str):
        value['response_text'] = reply.response_text
    return value


def run_experiment(lock_path: Path, output_dir: Path, providers: dict[str, ModelProvider], *,
                   inputs_path: Path | None = None, seed: int = DEFAULT_SEED,
                   min_interval_seconds: dict[str, float] | None = None) -> dict[str, Any]:
    cohort = load_cohort(lock_path, inputs_path)
    if set(providers) != set(PROVIDERS):
        raise EvaluationError('providers must be exactly azure and qwen')
    # No parents=True and no exist_ok: all writes are confined to one new directory.
    output_dir.mkdir()
    schedule = build_schedule(cohort.cases, seed)
    intervals = {provider: 0.0 for provider in PROVIDERS}
    for provider, value in (min_interval_seconds or {}).items():
        if (provider not in intervals or isinstance(value, bool)
                or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0):
            raise EvaluationError('provider minimum intervals must be finite nonnegative numbers')
        intervals[provider] = float(value)
    schedule_path, calls_path = output_dir / 'run-schedule.json', output_dir / 'calls.jsonl'
    _exclusive_json(schedule_path, schedule)
    cases = {case.case_id: case for case in cohort.cases}
    started, run_started, stop_reason, completed = _utc_now(), time.perf_counter(), None, 0
    provider_started: dict[str, float] = {}
    with calls_path.open('x', encoding='utf-8', newline='\n') as stream:
        for entry in schedule['entries']:
            case, provider = cases[entry['case_id']], providers[entry['provider']]
            pacing_wait = max(0.0, provider_started.get(provider.name, 0.0)
                              + intervals[provider.name] - time.perf_counter())
            if pacing_wait:
                time.sleep(pacing_wait)
            before = time.perf_counter()
            provider_started[provider.name] = before
            try:
                reply = provider.invoke(case.shared_request)
            except Exception:
                # Exception text may contain endpoint, headers, or response bodies.
                reply = ProviderReply(digest(canonical({'provider': provider.name,
                                                        'request': case.shared_request_sha256})),
                                      'call_failed', 'provider_exception')
            record = _call_record(entry, case, reply, time.perf_counter() - before, pacing_wait)
            stream.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
            completed += 1
            if record['outcome'] == 'unavailable':
                stop_reason = f"{entry['provider']}_unavailable"
                break
    manifest = {'protocol': PROTOCOL, 'cohort_id': cohort.cohort_id,
                'lock_file': lock_path.name, 'inputs_file': cohort.inputs_path.name,
                'lock_sha256': cohort.lock_sha256, 'inputs_sha256': cohort.inputs_sha256,
                'case_count': len(cohort.cases), 'seed': seed, 'started_at': started,
                'completed_at': _utc_now(), 'scheduled_calls': len(schedule['entries']),
                'completed_calls': completed, 'run_complete': completed == len(schedule['entries']),
                'run_wall_seconds': round(time.perf_counter() - run_started, 6),
                'stop_reason': stop_reason, 'schedule_sha256': digest(schedule_path.read_bytes()),
                'calls_sha256': digest(calls_path.read_bytes()),
                'shared_conditions': {'system_sha256': digest(SYSTEM.encode('utf-8')),
                                      'temperature': TEMPERATURE,
                                      'max_output_tokens': MAX_OUTPUT_TOKENS,
                                      'output_contract': 'minimal_three_class',
                                      'minimum_start_interval_seconds': intervals},
                'providers': {name: {'name': providers[name].name} for name in PROVIDERS}}
    _exclusive_json(output_dir / 'run-manifest.json', manifest)
    return manifest


def _load_gold(path: Path, case_ids: set[str]) -> tuple[dict[str, str], dict[str, bool], str]:
    raw, gold, operational = path.read_bytes(), {}, {}
    for row in _jsonl(path):
        case_id, label = row.get('case_id'), normalize_label(row.get('label'))
        reached = row.get('operational_model_called')
        if (not isinstance(case_id, str) or label is None or case_id in gold
                or not isinstance(reached, bool)):
            raise EvaluationError('invalid or duplicate scoring entry')
        gold[case_id] = label
        operational[case_id] = reached
    if set(gold) != case_ids:
        raise EvaluationError('scoring IDs do not exactly match the cohort')
    return gold, operational, digest(raw)


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _quantile(values: list[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower, upper = math.floor(position), math.ceil(position)
    return (ordered[lower] if lower == upper else
            ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower))


def _distribution(values: list[float]) -> dict[str, Any]:
    total = sum(values)
    return {'cases': len(values), 'median_seconds': median(values) if values else None,
            'q1_seconds': _quantile(values, .25), 'q3_seconds': _quantile(values, .75),
            'p95_seconds': _quantile(values, .95), 'max_seconds': max(values) if values else None,
            # One case median, not two technical repeats, contributes to totals/throughput.
            'total_seconds': total, 'cases_per_minute': 60 * len(values) / total if total else None}


def _quality_metrics(rows: list[dict]) -> dict[str, Any]:
    confusion = {gold: {predicted: 0 for predicted in CLASSES} for gold in CLASSES}
    failures = {gold: 0 for gold in CLASSES}
    for row in rows:
        if row['outcome'] == 'ok' and row['decision'] in CLASSES:
            confusion[row['gold']][row['decision']] += 1
        else:
            failures[row['gold']] += 1
    classes = {}
    for label in CLASSES:
        support = sum(confusion[label].values()) + failures[label]
        predicted = sum(confusion[gold][label] for gold in CLASSES)
        true_positive = confusion[label][label]
        precision, recall = _ratio(true_positive, predicted), _ratio(true_positive, support)
        classes[label] = {'support': support, 'predicted': predicted, 'precision': precision,
                          'recall': recall, 'f1': (2 * precision * recall / (precision + recall)
                                                  if precision is not None and recall is not None
                                                  and precision + recall else None)}
    total = len(rows)
    valid = sum(sum(values.values()) for values in confusion.values())
    determined = sum(confusion[gold][predicted] for gold in CLASSES
                     for predicted in ('normal', 'bola'))
    correct_determined = confusion['normal']['normal'] + confusion['bola']['bola']
    correct = sum(confusion[label][label] for label in CLASSES)
    return {'total': total, 'confusion': confusion, 'failure_by_gold': failures,
            'failures': sum(failures.values()), 'valid_output_rate': _ratio(valid, total),
            'coverage': _ratio(determined, total),
            'determined_accuracy': _ratio(correct_determined, determined),
            'overall_accuracy': _ratio(correct, total),
            'hold_retention': _ratio(confusion['hold']['hold'], classes['hold']['support']),
            'classes': classes}


def _bootstrap(pairs: list[tuple[float, float]], seed: int, samples: int) -> dict[str, Any]:
    if not pairs:
        return {'cases': 0, 'median_difference_seconds': None, 'difference_ci95': None,
                'median_ratio': None, 'ratio_ci95': None, 'bootstrap_samples': samples, 'seed': seed}
    rng, differences, ratios = random.Random(seed), [], []
    for _ in range(samples):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        differences.append(median(azure - qwen for azure, qwen in sample))
        ratios.append(median(azure / qwen for azure, qwen in sample if qwen > 0))
    direct_diff = [azure - qwen for azure, qwen in pairs]
    direct_ratio = [azure / qwen for azure, qwen in pairs if qwen > 0]
    return {'cases': len(pairs), 'median_difference_seconds': median(direct_diff),
            'difference_ci95': [_quantile(differences, .025), _quantile(differences, .975)],
            'median_ratio': median(direct_ratio),
            'ratio_ci95': [_quantile(ratios, .025), _quantile(ratios, .975)],
            'bootstrap_samples': samples, 'seed': seed}


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def _fmt(value: Any) -> str:
    return '미검증' if value is None else f'{value:.3f}' if isinstance(value, float) else str(value)


def _standalone_paced_batch_seconds(durations: list[float], minimum_start_interval: float) -> float:
    """Reconstruct a serial provider-only batch from observed call durations."""
    previous_start = previous_end = 0.0
    for index, duration in enumerate(durations):
        start = 0.0 if index == 0 else max(previous_start + minimum_start_interval, previous_end)
        previous_start, previous_end = start, start + duration
    return previous_end


def _schedule_records_valid(schedule: dict, calls: list[dict], cases: dict[str, LockedCase]) -> bool:
    entries = schedule.get('entries')
    if not isinstance(entries, list):
        return False
    expected = {entry.get('sequence'): entry for entry in entries if isinstance(entry, dict)}
    if len(expected) != len(entries) or len(calls) != len(entries):
        return False
    fields = ('case_id', 'provider', 'purpose', 'repeat', 'pair_order', 'provider_position')
    for row in calls:
        entry = expected.get(row.get('sequence'))
        case = cases.get(row.get('case_id'))
        if entry is None or case is None:
            return False
        if any(row.get(field) != entry.get(field) for field in fields):
            return False
        if (row.get('source_summary_sha256') != case.source_summary_sha256
                or row.get('shared_request_sha256') != case.shared_request_sha256):
            return False
    return True


def score_experiment(lock_path: Path, output_dir: Path, scoring_path: Path, *,
                     inputs_path: Path | None = None, bootstrap_seed: int = DEFAULT_SEED,
                     bootstrap_samples: int = DEFAULT_BOOTSTRAP_SAMPLES) -> dict[str, Any]:
    cohort = load_cohort(lock_path, inputs_path)
    manifest_path, schedule_path, calls_path = (output_dir / 'run-manifest.json',
                                                output_dir / 'run-schedule.json', output_dir / 'calls.jsonl')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if (manifest.get('lock_sha256') != cohort.lock_sha256
            or manifest.get('inputs_sha256') != cohort.inputs_sha256
            or manifest.get('calls_sha256') != digest(calls_path.read_bytes())
            or manifest.get('schedule_sha256') != digest(schedule_path.read_bytes())):
        raise EvaluationError('closed run artifact hash mismatch')
    # First and only scoring-file read happens after the closed calls digest passes.
    gold, operational, scoring_sha = _load_gold(
        scoring_path, {case.case_id for case in cohort.cases})
    calls = _jsonl(calls_path)
    schedule = json.loads(schedule_path.read_text(encoding='utf-8'))
    sequences = [row.get('sequence') for row in calls]
    if len(sequences) != len(set(sequences)):
        raise EvaluationError('duplicate call sequence')
    by_key = {(row.get('case_id'), row.get('provider'), row.get('purpose'), row.get('repeat')): row
              for row in calls}
    cases = {case.case_id: case for case in cohort.cases}
    quality_rows, timing_rows = [], []
    case_medians = {provider: {} for provider in PROVIDERS}
    for provider in PROVIDERS:
        for case_id in schedule['case_order']:
            call = by_key.get((case_id, provider, 'quality', 0))
            row = {'case_id': case_id, 'provider': provider, 'gold': gold[case_id],
                   'operational_model_called': operational[case_id],
                   'outcome': 'not_run', 'decision': None, 'correct': False,
                   'source_summary_sha256': cases[case_id].source_summary_sha256,
                   'shared_request_sha256': cases[case_id].shared_request_sha256}
            if call:
                row.update({key: call.get(key) for key in ('outcome', 'decision', 'wall_seconds',
                            'input_tokens', 'output_tokens', 'total_tokens', 'model_version', 'model_digest',
                            'provider_envelope_sha256', 'response_sha256')})
                row['correct'] = call.get('outcome') == 'ok' and call.get('decision') == gold[case_id]
            quality_rows.append(row)
            repeats = [by_key.get((case_id, provider, 'timing', repeat)) for repeat in (1, 2)]
            complete = all(item and item.get('outcome') == 'ok'
                           and isinstance(item.get('wall_seconds'), (int, float)) for item in repeats)
            case_median = median(item['wall_seconds'] for item in repeats) if complete else None
            if complete:
                case_medians[provider][case_id] = case_median
            timing_rows.append({'case_id': case_id, 'provider': provider,
                                'repeat_1_outcome': repeats[0].get('outcome') if repeats[0] else 'not_run',
                                'repeat_1_seconds': repeats[0].get('wall_seconds') if repeats[0] else None,
                                'repeat_2_outcome': repeats[1].get('outcome') if repeats[1] else 'not_run',
                                'repeat_2_seconds': repeats[1].get('wall_seconds') if repeats[1] else None,
                                'complete': complete, 'case_warm_median_seconds': case_median})
    quality = {provider: _quality_metrics([row for row in quality_rows if row['provider'] == provider])
               for provider in PROVIDERS}
    quality_operational = {
        provider: _quality_metrics([row for row in quality_rows
                                    if row['provider'] == provider and row['operational_model_called']])
        for provider in PROVIDERS
    }
    timing = {provider: _distribution(list(case_medians[provider].values())) for provider in PROVIDERS}
    configured_intervals = manifest.get('shared_conditions', {}).get(
        'minimum_start_interval_seconds', {})
    for provider in PROVIDERS:
        provider_calls = [row for row in calls if row.get('provider') == provider
                          and row.get('purpose') == 'timing']
        timing[provider].update(expected_cases=len(cohort.cases), expected_calls=2 * len(cohort.cases),
                                observed_calls=len(provider_calls),
                                failed_calls=sum(row.get('outcome') != 'ok' for row in provider_calls),
                                observed_call_total_seconds=sum(float(row.get('wall_seconds') or 0)
                                                                for row in provider_calls))
        observed_total = timing[provider]['observed_call_total_seconds']
        pacing_total = sum(float(row.get('pacing_wait_seconds') or 0) for row in provider_calls)
        interval = _finite_number(configured_intervals.get(provider))
        interval = float(interval) if interval is not None and interval >= 0 else 0.0
        durations = [float(row.get('wall_seconds') or 0) for row in provider_calls]
        standalone_seconds = _standalone_paced_batch_seconds(durations, interval)
        timing[provider]['pacing_wait_total_seconds'] = pacing_total
        timing[provider]['configured_minimum_start_interval_seconds'] = interval
        timing[provider]['standalone_paced_batch_seconds'] = standalone_seconds
        timing[provider]['observed_calls_per_minute'] = (
            60 * len(provider_calls) / observed_total if observed_total else None)
        timing[provider]['standalone_paced_calls_per_minute'] = (
            60 * len(provider_calls) / standalone_seconds if standalone_seconds else None)
        timing[provider]['steady_state_start_rate_cap_calls_per_minute'] = (
            60 / interval if interval else None)
    paired_ids = sorted(set(case_medians['azure']) & set(case_medians['qwen']))
    paired = _bootstrap([(case_medians['azure'][case_id], case_medians['qwen'][case_id])
                         for case_id in paired_ids], bootstrap_seed, bootstrap_samples)
    clustered: dict[str, dict[str, list[float]]] = {}
    for case_id in paired_ids:
        key = cases[case_id].shared_request_sha256
        bucket = clustered.setdefault(key, {provider: [] for provider in PROVIDERS})
        for provider in PROVIDERS:
            bucket[provider].append(case_medians[provider][case_id])
    cluster_pairs = [(median(bucket['azure']), median(bucket['qwen']))
                     for bucket in clustered.values()]
    paired_clusters = _bootstrap(cluster_pairs, bootstrap_seed + 1, bootstrap_samples)
    records_valid = _schedule_records_valid(schedule, calls, cases)
    status = 'verified' if manifest.get('run_complete') and records_valid else '미검증'
    tokens = {}
    for provider in PROVIDERS:
        provider_rows = [row for row in calls if row.get('provider') == provider]
        quality_provider_rows = [row for row in provider_rows if row.get('purpose') == 'quality']
        tokens[provider] = {
            'quality_calls': len(quality_provider_rows),
            'input_tokens': sum(row.get('input_tokens') or 0 for row in quality_provider_rows),
            'output_tokens': sum(row.get('output_tokens') or 0 for row in quality_provider_rows),
            'cached_input_tokens': sum(row.get('cached_input_tokens') or 0
                                       for row in quality_provider_rows),
            'reasoning_tokens': sum(row.get('reasoning_tokens') or 0
                                    for row in quality_provider_rows),
            'run_calls': len(provider_rows),
            'run_input_tokens': sum(row.get('input_tokens') or 0 for row in provider_rows),
            'run_output_tokens': sum(row.get('output_tokens') or 0 for row in provider_rows),
            'run_cached_input_tokens': sum(row.get('cached_input_tokens') or 0
                                           for row in provider_rows),
            'run_reasoning_tokens': sum(row.get('reasoning_tokens') or 0
                                        for row in provider_rows),
            'note': 'tokenizer별 비용·처리량 참고값이며 입력 동일성 증거가 아님',
        }
    warmup = {provider: next(({
        key: row.get(key) for key in ('outcome', 'wall_seconds', 'model_version', 'model_digest',
                                      'load_duration_seconds', 'total_duration_seconds')}
        for row in calls if row.get('provider') == provider and row.get('purpose') == 'warmup'), None)
        for provider in PROVIDERS}
    summary = {'protocol': PROTOCOL, 'comparison_status': status, 'cohort_id': cohort.cohort_id,
               'calls_sha256': manifest['calls_sha256'], 'scoring_sha256': scoring_sha,
               'case_count': len(cohort.cases), 'operational_case_count': sum(operational.values()),
               'unique_source_summaries': len({case.source_summary_sha256 for case in cohort.cases}),
               'unique_shared_requests': len({case.shared_request_sha256 for case in cohort.cases}),
               'quality': quality, 'quality_balanced': quality,
               'quality_operational': quality_operational, 'timing': timing,
               'paired_timing': paired, 'paired_timing_unique_input_sensitivity': paired_clusters,
               'token_reference': tokens,
               'warmup_observation': warmup,
               'run_wall_seconds': manifest.get('run_wall_seconds'),
               'run_complete': bool(manifest.get('run_complete')), 'stop_reason': manifest.get('stop_reason')}
    outputs = [output_dir / name for name in ('quality-results.csv', 'timing-results.csv',
                                               'summary.json', 'table-6.md')]
    if any(path.exists() for path in outputs):
        raise FileExistsError('scored output exists; use a new run output directory')
    _write_csv(outputs[0], quality_rows, list(quality_rows[0]))
    _write_csv(outputs[1], timing_rows, list(timing_rows[0]))
    _exclusive_json(outputs[2], summary)
    with outputs[3].open('x', encoding='utf-8', newline='\n') as stream:
        stream.write('# 표 6. 동일 입력 2차 LLM 비교\n\n')
        stream.write(f"비교 상태: **{status}**\n\n")
        stream.write(f"표본: 균형 사례 {len(cohort.cases)}건, 고유 공통 입력 "
                     f"{len({case.shared_request_sha256 for case in cohort.cases})}종\n\n")
        stream.write('## A. 판정 품질\n\n')
        stream.write('| 코호트 | 모델 | 사례 | BOLA 탐지(건) | BOLA→정상(건) | BOLA→보류(건) | 정상 오탐(BOLA, 건) | 정상 정답(건) | 정상→보류(건) | 보류 유지(건) | Coverage | 확정 정확도 | 3범주 일치 | 실패 |\n')
        stream.write('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n')
        for cohort_name, metrics in (('균형 30건', quality),
                                     ('과거 파이프라인 LLM 도달 24건', quality_operational)):
            for provider in PROVIDERS:
                q = metrics[provider]
                c = q['confusion']
                determined_accuracy = ('해당 없음' if q['determined_accuracy'] is None
                                       and q['coverage'] == 0 else _fmt(q['determined_accuracy']))
                stream.write(f"| {cohort_name} | {provider} | {q['total']} | "
                             f"{c['bola']['bola']} | {c['bola']['normal']} | {c['bola']['hold']} | "
                             f"{c['normal']['bola']} | {c['normal']['normal']} | {c['normal']['hold']} | "
                             f"{c['hold']['hold']} | {_fmt(q['coverage'])} | "
                             f"{determined_accuracy} | {_fmt(q['overall_accuracy'])} | "
                             f"{q['failures']} |\n")
        stream.write('\n## B. 처리 시간\n\n')
        stream.write('| 모델 | 사례 | warm 중앙값(초) | IQR(초) | P95(초) | 최대(초) | 호출 wall 합계(초) | 실제 sleep 합계(초) | pacing 제외 calls/min | 단독 pacing batch(초) | 단독 pacing calls/min | 시작률 장기 상한(calls/min) |\n')
        stream.write('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n')
        for provider in PROVIDERS:
            t = timing[provider]
            iqr = (f"{_fmt(t['q1_seconds'])}-{_fmt(t['q3_seconds'])}"
                   if t['q1_seconds'] is not None else '미검증')
            rate_cap = (_fmt(t['steady_state_start_rate_cap_calls_per_minute'])
                        if t['steady_state_start_rate_cap_calls_per_minute'] is not None else '제한 없음')
            stream.write(f"| {provider} | {t['cases']} | {_fmt(t['median_seconds'])} | {iqr} | "
                         f"{_fmt(t['p95_seconds'])} | {_fmt(t['max_seconds'])} | "
                         f"{_fmt(t['observed_call_total_seconds'])} | "
                         f"{_fmt(t['pacing_wait_total_seconds'])} | "
                         f"{_fmt(t['observed_calls_per_minute'])} | "
                         f"{_fmt(t['standalone_paced_batch_seconds'])} | "
                         f"{_fmt(t['standalone_paced_calls_per_minute'])} | {rate_cap} |\n")
        difference_ci, ratio_ci = paired['difference_ci95'], paired['ratio_ci95']
        stream.write(f"\nPaired case 수: {paired['cases']}\n\n")
        stream.write(f"Azure-Qwen 중앙 시간차: {_fmt(paired['median_difference_seconds'])}초")
        stream.write((f" (bootstrap 95% CI {_fmt(difference_ci[0])}~{_fmt(difference_ci[1])})\n"
                      if difference_ci else ' (미검증)\n'))
        stream.write(f"Azure/Qwen 중앙 시간비: {_fmt(paired['median_ratio'])}")
        stream.write((f" (bootstrap 95% CI {_fmt(ratio_ci[0])}~{_fmt(ratio_ci[1])})\n"
                      if ratio_ci else ' (미검증)\n'))
        cluster_diff_ci = paired_clusters['difference_ci95']
        cluster_ratio_ci = paired_clusters['ratio_ci95']
        stream.write(f"\n고유 입력 {paired_clusters['cases']}종 민감도 분석의 Azure-Qwen 중앙 시간차: "
                     f"{_fmt(paired_clusters['median_difference_seconds'])}초")
        stream.write((f" (bootstrap 95% CI {_fmt(cluster_diff_ci[0])}~{_fmt(cluster_diff_ci[1])})\n"
                      if cluster_diff_ci else ' (미검증)\n'))
        stream.write(f"고유 입력 단위 Azure/Qwen 중앙 시간비: {_fmt(paired_clusters['median_ratio'])}")
        stream.write((f" (bootstrap 95% CI {_fmt(cluster_ratio_ci[0])}~{_fmt(cluster_ratio_ci[1])})\n"
                      if cluster_ratio_ci else ' (미검증)\n'))
        stream.write('\n각 timing 값은 사례별 2회 warm 반복의 중앙값이다. 반복을 독립 표본으로 세지 않았다.\n')
        stream.write('단독 pacing batch는 관측 호출 시간을 provider만 순차 실행하는 조건으로 재구성했다. 실제 sleep 합계를 호출 wall 합계에 단순히 더한 값이 아니다.\n')
        stream.write('30사례는 고유 공통 입력 8종이므로 고유 입력 단위 민감도 구간을 함께 제시했다.\n')
        stream.write('토큰 수는 tokenizer가 달라 비용·처리량 참고값으로만 사용한다.\n')
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('run')
    run.add_argument('--cohort-lock', type=Path, required=True)
    run.add_argument('--inputs', type=Path)
    run.add_argument('--output-dir', type=Path, required=True)
    run.add_argument('--seed', type=int, default=DEFAULT_SEED)
    run.add_argument('--azure-endpoint', default=os.environ.get('AP_EYE_STAGE2_AZURE_ENDPOINT'))
    run.add_argument('--azure-model', default='ap-eye-41mini')
    run.add_argument('--ollama-endpoint', default='http://127.0.0.1:21434')
    run.add_argument('--ollama-model', default='qwen3.5:4b')
    run.add_argument('--timeout-seconds', type=float, default=120)
    run.add_argument('--azure-min-interval-seconds', type=float, default=0)
    run.add_argument('--qwen-min-interval-seconds', type=float, default=0)
    score = commands.add_parser('score')
    score.add_argument('--cohort-lock', type=Path, required=True)
    score.add_argument('--inputs', type=Path)
    score.add_argument('--output-dir', type=Path, required=True)
    score.add_argument('--scoring', type=Path, required=True)
    score.add_argument('--bootstrap-seed', type=int, default=DEFAULT_SEED)
    score.add_argument('--bootstrap-samples', type=int, default=DEFAULT_BOOTSTRAP_SAMPLES)
    args = parser.parse_args(argv)
    if args.command == 'run':
        if not args.azure_endpoint:
            parser.error('--azure-endpoint or AP_EYE_STAGE2_AZURE_ENDPOINT is required')
        providers: dict[str, ModelProvider] = {
            'azure': AzureProvider(endpoint=args.azure_endpoint, model=args.azure_model,
                                   timeout=args.timeout_seconds),
            'qwen': OllamaProvider(endpoint=args.ollama_endpoint, model=args.ollama_model,
                                   timeout=args.timeout_seconds),
        }
        result = run_experiment(args.cohort_lock, args.output_dir, providers,
                                inputs_path=args.inputs, seed=args.seed,
                                min_interval_seconds={
                                    'azure': args.azure_min_interval_seconds,
                                    'qwen': args.qwen_min_interval_seconds,
                                })
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result['run_complete'] else 2
    if args.bootstrap_samples < 1:
        parser.error('--bootstrap-samples must be positive')
    result = score_experiment(args.cohort_lock, args.output_dir, args.scoring,
                              inputs_path=args.inputs, bootstrap_seed=args.bootstrap_seed,
                              bootstrap_samples=args.bootstrap_samples)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['comparison_status'] == 'verified' else 2


if __name__ == '__main__':
    raise SystemExit(main())
