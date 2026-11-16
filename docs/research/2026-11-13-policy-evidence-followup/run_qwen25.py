"""Two frozen Qwen2.5-Coder-7B runs; reuse prior inputs without changing them."""
import argparse
import collections
import datetime as dt
import json
import platform
import time
import types
import urllib.request
import uuid
from pathlib import Path

from baseline import context, linked, load_baseline, records, row_key
from fresh_cases import CASES as FRESH_CASES
from prepare_inputs import HERE, check_inputs, sha256
from run import fact_metrics, label_metrics, write_json, write_rows
from run_local import material, measure
from source_review import CASES as SOURCE_CASES
from verifier import exact_matches, exact_verified, gated_decision

ENDPOINT = 'http://127.0.0.1:18084'
MODEL = 'qwen2.5-coder:7b'
CONFIGS = {
    'original': {'context': 16384, 'settings': {'model': MODEL, 'stream': False, 'temperature': 0,
                                              'seed': 150, 'max_tokens': 350}},
    'synthetic': {'context': 4096, 'settings': {'model': MODEL, 'stream': False, 'temperature': 0,
                                             'seed': 153, 'max_tokens': 512, 'top_p': 1, 'repeat_penalty': 1}},
}
FROZEN_NAMES = ('run_qwen25.py', 'QWEN25_PROTOCOL.md', 'qwen25-model.json', 'qwen25-runtime.json',
                'fresh_cases.py', 'source_review.py', 'baseline.py', 'verifier.py', 'run.py',
                'run_local.py', 'prepare_inputs.py', 'inputs.lock.json', 'upstream-check.json')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def call(path, payload=None, timeout=600):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(ENDPOINT + path, data=data, headers={'Content-Type': 'application/json'})
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def cases_for(suite, baseline):
    values = dict(Y='yes', N='no', U='unknown')
    if suite == 'synthetic':
        frozen_system = read(HERE / 'runs/2026-11-13-qwen3-live/freeze.json')['system']
        cases = []
        for case in FRESH_CASES:
            sent, body, prompt = material(case)
            cases.append(dict(case, sent=sent, body=body, prompt=prompt,
                              reference_facts={str(n): values[v] for n, v in enumerate(case['facts'], 1)}))
        return frozen_system, cases
    assert (baseline['SEED'], baseline['NUM_CTX'], baseline['NUM_PREDICT']) == (150, 16384, 350)
    original = next(r for r in records(HERE / '.cache') if r['model'] == MODEL)
    candidates = read(HERE / '.cache/pr151/candidates.json')
    cases = []
    for index, row in enumerate(original['rows']):
        review = SOURCE_CASES[index]
        assert row_key(row) == review[0]
        handler, sent, body, prompt = context(HERE / '.cache', baseline, candidates, row)
        cases.append(dict(row, id=f'original-{index + 1:02d}', split=row['set'], sent=sent, body=body,
                          target_file=handler['file'], prompt=prompt,
                          reference_facts={str(n): values[v] for n, v in enumerate(review[1], 1)},
                          policy_note=review[4]))
    return baseline['SYSTEM'], cases


def score(case, answer, baseline, current, exact_decide):
    parsed = baseline['parse'](answer)
    for n in range(1, 6):
        parsed.setdefault(n, {'answer': 'unknown', 'quotes': []})
    sent, body = case['sent'], case['body']
    quote_checks = [{'question': q, 'index': j, 'quote': quote,
                     'legacy_accepted': bool(baseline['verified']([quote], sent)),
                     'upstream_accepted': bool(current['verified']([quote], sent)),
                     'exact_matches': exact_matches(quote, sent)}
                    for q, item in parsed.items() for j, quote in enumerate(item['quotes'])]
    return {'parsed': json.loads(json.dumps(parsed)), 'legacy': baseline['decide'](parsed, sent, body),
            'upstream_fixed': current['decide'](parsed, sent, body),
            'exact': exact_decide(parsed, sent, body),
            'bounded_gate': gated_decision(parsed, sent, body, case['target_file']), 'quote_checks': quote_checks}


def summarize(suite, rows, cases):
    if suite == 'synthetic':
        return {'metrics': measure(rows), 'upstream_fixed_evaluation_labels': measure(
            [dict(r, legacy=r['upstream_fixed']) for r in rows])['evaluation']['labels']['legacy']}
    predictions = {variant: {row_key(r): r[variant]['coarse'] for r in rows}
                   for variant in ('legacy', 'exact', 'bounded_gate', 'upstream_fixed')}
    for variant in ('legacy', 'exact', 'upstream_fixed'):
        predictions[variant + '_linked'] = linked(rows, predictions[variant])
    predictions['always_restricted'] = {row_key(r): 'restricted' for r in rows}
    predictions['always_unclear'] = {row_key(r): 'unclear' for r in rows}
    facts = [{'question': q, 'reference': r['reference_facts'][str(q)],
              'raw': r['parsed'][str(q)]['answer'], 'bounded': r['bounded_gate']['facts'][str(q)]}
             for r in rows for q in range(1, 6)]
    changes = []
    for row, old in zip(rows, cases):
        changed_facts = [q for q in range(1, 6) if row['parsed'][str(q)]['answer'] != row['original_parsed'][str(q)]['answer']]
        changes.append({'case': row_key(row), 'old_raw': old['decision']['coarse'], 'new_raw': row['legacy']['coarse'],
                        'old_linked': old['coarse_linked'], 'new_linked': predictions['legacy_linked'][row_key(row)],
                        'changed_facts': changed_facts,
                        'identical_answer': row['answer_text'] == old['answer_text']})
    quotes = [q for r in rows for q in r['quote_checks']]
    return {'labels': {name: label_metrics(rows, pred) for name, pred in predictions.items()},
            'by_original_set': {s: {name: label_metrics([r for r in rows if r['split'] == s], pred)
                                   for name, pred in predictions.items()} for s in ('link', 'tune', 'holdout')},
            'facts_raw': fact_metrics(facts, 'raw'), 'facts_bounded': fact_metrics(facts, 'bounded'),
            'facts_explicit_denial_sensitivity': fact_metrics(facts, 'raw', True),
            'quotes': {'total': len(quotes), 'legacy_accepted': sum(q['legacy_accepted'] for q in quotes),
                       'upstream_accepted': sum(q['upstream_accepted'] for q in quotes),
                       'exact_accepted': sum(bool(q['exact_matches']) for q in quotes)},
            'original_response_comparison': changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', choices=tuple(CONFIGS), required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    check_inputs(HERE / '.cache')
    baseline = load_baseline(HERE / '.cache')
    current_root = HERE / '.cache/latest'
    assert sha256((current_root / 'pr151/draft_policy.py').read_bytes()) == read(HERE / 'upstream-check.json')['latest_script']['sha256']
    current = load_baseline(current_root)
    exact_decide = types.FunctionType(baseline['decide'].__code__, dict(baseline, verified=exact_verified))
    system, cases = cases_for(args.suite, baseline)
    settings = CONFIGS[args.suite]['settings']
    props, models = call('/props', timeout=15), call('/v1/models', timeout=15)
    assert props['build_info'] == 'b12030-a91eab67d'
    assert props['model_alias'] == MODEL and props['total_slots'] == 1
    assert props['default_generation_settings']['n_ctx'] == CONFIGS[args.suite]['context']
    model_info = read(HERE / 'qwen25-model.json')
    assert model_info['sha256_verified_stream_and_stored']
    args.out.mkdir(parents=True, exist_ok=False)
    now = dt.datetime.now(dt.timezone.utc)
    frozen = {name: sha256((HERE / name).read_bytes()) for name in FROZEN_NAMES}
    freeze = {'run_id': now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8],
              'frozen_at': now.isoformat(), 'suite': args.suite, 'python': platform.python_version(),
              'input_sha256': frozen, 'settings': settings, 'settings_sha256': sha256(json.dumps(settings, sort_keys=True).encode()),
              'server_context': CONFIGS[args.suite]['context'], 'system': system,
              'system_sha256': sha256(system.encode()), 'model_sha256': model_info['model_sha256'],
              'manifest_sha256': model_info['manifest_sha256'], 'case_ids': [c['id'] for c in cases],
              'chat_template_sha256': sha256(props['chat_template'].encode()),
              'qwen3_answers_seen_before_this_run': True, 'qwen25_new_answers_seen_at_freeze': False,
              'independent_benchmark': False, 'policy_notes_sent': False}
    write_json(args.out / 'freeze.json', freeze)
    write_json(args.out / 'runtime-props.json', props)
    write_json(args.out / 'runtime-models.json', models)
    results, calls = [], 0
    end = {'run_id': freeze['run_id'], 'started_at': now.isoformat()}
    try:
        for case in cases:
            assert all(sha256((HERE / name).read_bytes()) == digest for name, digest in frozen.items())
            messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': case['prompt']}]
            payload = dict(settings, messages=messages)
            if args.suite == 'original':
                equivalent = {'model': MODEL, 'stream': False, 'messages': messages,
                              'options': {'temperature': 0, 'seed': 150, 'num_ctx': 16384, 'num_predict': 350}}
                write_json(args.out / (case['id'] + '.original-ollama-request.json'), equivalent)
            else:
                previous = read(HERE / 'runs/2026-11-13-qwen3-live' / (case['id'] + '.request.json'))
                assert previous['messages'] == messages, 'Synthetic question drift'
                comparable = {k: v for k, v in previous.items() if k not in ('model', 'chat_template_kwargs')}
                assert comparable == {k: v for k, v in payload.items() if k != 'model'}, 'Synthetic settings drift'
            write_json(args.out / (case['id'] + '.request.json'), payload)
            rendered = call('/apply-template', {'messages': messages}, timeout=30)
            write_json(args.out / (case['id'] + '.rendered-prompt.json'), rendered)
            started = time.monotonic()
            calls += 1
            reply = call('/v1/chat/completions', payload)
            elapsed = round(time.monotonic() - started, 3)
            write_json(args.out / (case['id'] + '.response.json'), reply)
            choice = reply['choices'][0]
            answer = choice['message'].get('content') or ''
            row = {'id': case['id'], 'split': case['split'], 'expected': case['expected'],
                   'reference_facts': case['reference_facts'], 'policy_note_not_sent': case['policy_note'],
                   'answer_text': answer, 'seconds': elapsed, 'finish_reason': choice.get('finish_reason'),
                   'usage': reply.get('usage'), 'request_sha256': sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()),
                   'rendered_prompt_sha256': sha256(rendered['prompt'].encode()), 'security_outcome': None,
                   **score(case, answer, baseline, current, exact_decide)}
            if args.suite == 'original':
                row.update({k: case[k] for k in ('app', 'endpoint', 'class', 'uses_get_object')})
                old_parsed = baseline['parse'](case['answer_text'])
                for n in range(1, 6):
                    old_parsed.setdefault(n, {'answer': 'unknown', 'quotes': []})
                row['original_parsed'] = json.loads(json.dumps(old_parsed))
            results.append(row)
            write_json(args.out / (case['id'] + '.result.json'), row)
            print(f'{args.suite} {case["id"]}: {row["finish_reason"]}, {elapsed}s, {row["usage"]}', flush=True)
        write_rows(args.out / 'results.jsonl', results)
        summary = {'kind': 'new_local_qwen25_generation', 'suite': args.suite, 'model_calls': calls,
                   'finish_reasons': dict(collections.Counter(r['finish_reason'] for r in results)),
                   'security_outcome': None, **summarize(args.suite, results, cases)}
        write_json(args.out / 'summary.json', summary)
        write_json(args.out / 'final-slots.json', call('/slots', timeout=15))
        end['end_reason'] = 'completed'
    except Exception as error:
        end.update(end_reason='failed', error=str(error))
        if results:
            write_rows(args.out / 'partial-results.jsonl', results)
        raise
    finally:
        end.update(finished_at=dt.datetime.now(dt.timezone.utc).isoformat(), model_calls_attempted=calls, completed_cases=len(results))
        end['output_sha256'] = {p.name: sha256(p.read_bytes()) for p in sorted(args.out.iterdir()) if p.is_file()}
        write_json(args.out / 'run.json', end)


if __name__ == '__main__':
    main()
