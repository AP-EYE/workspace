"""Replay frozen synthetic SemIf inputs against hosted Jev; stdlib only."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / 'docs/research/2026-11-15-semif-miss-gpu/evidence/cpu-probes/results.jsonl'
ENDPOINT = 'https://api.typesafe.ai/v1/systemone'
MODEL = 'jev-1.14.0'
INPUT_USD_PER_MILLION = 0.042


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def payload_for(row: dict) -> dict:
    # Never send case IDs, SemIf results, expected labels, or evaluation metadata.
    criteria = {option['id']: option['description'] for option in row['options']}
    if len(criteria) != len(row['options']) or set(criteria) != {'normal', 'suspect', 'insufficient'}:
        raise ValueError('Unexpected or duplicate options')
    return {'model': MODEL, 'state': row['state'], 'questions': {
        'screening': {'type': 'choice', 'instructions': row['question'], 'criteria': criteria}}}


def read_answer(data: dict) -> tuple[str, dict, int]:
    if data.get('model') != MODEL:
        raise ValueError('Unexpected model version')
    answer = data['answers']['screening']
    probabilities = answer['probabilities']
    if answer.get('type') != 'choice' or answer.get('choice') not in {'normal', 'suspect', 'insufficient'}:
        raise ValueError('Invalid choice answer')
    if set(probabilities) != {'normal', 'suspect', 'insufficient'}:
        raise ValueError('Invalid probability keys')
    if any(type(p) not in (float, int) or not math.isfinite(p) or not 0 <= p <= 1
           for p in probabilities.values()) or abs(sum(probabilities.values()) - 1) > 0.01:
        raise ValueError('Invalid probabilities')
    tokens = data.get('usage', {}).get('input_tokens')
    if type(tokens) is not int or tokens < 0:
        raise ValueError('Input usage unavailable; stop before another call')
    return answer['choice'], probabilities, tokens


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=2, help='1 to 24 requests; default: two original cases')
    parser.add_argument('--all-variants', action='store_true')
    parser.add_argument('--execute', action='store_true', help='Call hosted Jev; otherwise export requests only')
    args = parser.parse_args()
    if not 1 <= args.limit <= 24:
        parser.error('--limit must be between 1 and 24')
    raw_source = SOURCE.read_bytes()
    records = [json.loads(line) for line in raw_source.decode('utf-8').splitlines() if line.strip()]
    selected = [r for r in records if args.all_variants or r['variant'] == 'original'][:args.limit]
    if not selected:
        parser.error('No cases selected')
    requests = []
    for record in selected:
        payload = payload_for(record['row'])
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(encoded) > 16000:
            parser.error('Request exceeds the 16000-byte pilot limit')
        requests.append((record, payload, encoded))
    key = os.environ.get('TYPESAFE_API_KEY', '').strip()
    if args.execute and not key:
        parser.error('TYPESAFE_API_KEY is required; no network request was sent')
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = {'status': 'running' if args.execute else 'prepared_not_executed',
                'created_utc': datetime.now(timezone.utc).isoformat(),
                'source': SOURCE.relative_to(ROOT).as_posix(), 'source_sha256': digest(raw_source),
                'runner_sha256': digest(Path(__file__).read_bytes()),
                'endpoint': ENDPOINT, 'model': MODEL, 'selected': len(selected),
                'max_requests': args.limit, 'max_payload_bytes': 16000,
                'input_usd_per_million': INPUT_USD_PER_MILLION,
                'price_source': 'https://docs.typesafe.ai/models',
                'scope': 'synthetic diagnostic replay; not a BOLA benchmark',
                'comparison': 'same state/question/options; different API serialization and model runtime',
                'attempted': 0, 'successful': 0, 'known_input_tokens': 0,
                'unaccounted_attempts': 0, 'estimated_known_usage_usd': 0,
                'retries': 0, 'error': None}
    with (args.output / 'requests.jsonl').open('x', encoding='utf-8') as handle:
        for record, payload, encoded in requests:
            handle.write(json.dumps({'case_id': record['case_id'], 'variant': record['variant'],
                                     'payload_sha256': digest(encoded), 'payload': payload}, ensure_ascii=False) + '\n')
    results = []
    try:
        if args.execute:
            opener = build_opener(NoRedirect())
            with (args.output / 'results.jsonl').open('x', encoding='utf-8') as output:
                for record, payload, encoded in requests:
                    manifest['attempted'] += 1
                    manifest['unaccounted_attempts'] += 1
                    started = time.perf_counter()
                    request = Request(ENDPOINT, data=encoded, method='POST', headers={
                        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
                    try:
                        with opener.open(request, timeout=45) as response:
                            raw = response.read(1_000_001)
                    except HTTPError as error:
                        # Do not persist response text, which could echo credentials.
                        raise RuntimeError(f'HTTP {error.code}; stopped without retry') from None
                    except (URLError, TimeoutError, OSError):
                        raise RuntimeError('Network failure; billing unknown; stopped without retry') from None
                    latency_ms = round((time.perf_counter() - started) * 1000, 3)
                    if len(raw) > 1_000_000:
                        raise ValueError('Response exceeds pilot size limit')
                    # Guard even against a server echoing the authorization value.
                    clean = raw.decode('utf-8').replace(key, '[REDACTED]')
                    (args.output / f'response-{manifest["attempted"]:02d}.json').write_text(clean, encoding='utf-8')
                    data = json.loads(clean)
                    choice, probabilities, tokens = read_answer(data)
                    manifest['known_input_tokens'] += tokens
                    manifest['unaccounted_attempts'] -= 1
                    manifest['successful'] += 1
                    result = {'case_id': record['case_id'], 'variant': record['variant'],
                              'model': data['model'], 'jev_choice': choice, 'probabilities': probabilities,
                              'confidence': data['answers']['screening'].get('confidence'),
                              'usage': data['usage'], 'latency_ms': latency_ms,
                              'estimated_usage_usd': tokens * INPUT_USD_PER_MILLION / 1_000_000,
                              'semif_choice_recorded': record['decision'],
                              'semif_review_at_005_recorded': record['review_at_005'],
                              'jev_review_at_005': 1 - probabilities['normal'] > .05,
                              'payload_sha256': digest(encoded)}
                    results.append(result)
                    output.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + '\n')
                    output.flush()
                    print(json.dumps(result, ensure_ascii=False), flush=True)
            manifest['status'] = 'completed'
    except (ValueError, KeyError, TypeError, RuntimeError) as error:
        manifest['status'] = 'stopped'
        manifest['error'] = (str(error).replace(key, '[REDACTED]') if key else str(error))[:300]
    finally:
        manifest['estimated_known_usage_usd'] = manifest['known_input_tokens'] * INPUT_USD_PER_MILLION / 1_000_000
        manifest['results_sha256'] = digest((args.output / 'results.jsonl').read_bytes()) if args.execute else None
        (args.output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 1 if manifest['status'] == 'stopped' else 0


if __name__ == '__main__':
    raise SystemExit(main())
