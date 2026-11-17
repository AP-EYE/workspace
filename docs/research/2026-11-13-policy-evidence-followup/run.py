"""Offline replay and scoring. New output directories only; no model/network calls."""
import argparse
import collections
import datetime as dt
import io
import json
import platform
import types
import unittest
import uuid
from pathlib import Path

from baseline import context, linked, load_baseline, records, row_key
from prepare_inputs import HERE, check_inputs, sha256
from source_review import CASES, REASONS, REVIEWER, SEMANTICS
from verifier import exact_matches, exact_verified, gated_decision


def write_json(path, value):
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def write_rows(path, rows):
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')


def label_metrics(rows, predictions):
    matrix = {gold: {p: 0 for p in ('open', 'restricted', 'unclear')} for gold in ('open', 'restricted')}
    for row in rows:
        matrix[row['expected']][predictions[row_key(row)]] += 1
    correct = matrix['open']['open'] + matrix['restricted']['restricted']
    abstain = sum(v['unclear'] for v in matrix.values())
    return {'n': len(rows), 'correct': correct, 'abstain': abstain, 'coverage': len(rows) - abstain,
            'correct_among_covered': correct, 'open_tp': matrix['open']['open'],
            'false_open': matrix['restricted']['open'], 'false_restricted': matrix['open']['restricted'],
            'open_abstain': matrix['open']['unclear'], 'open_total': sum(matrix['open'].values()),
            'matrix': matrix}


def fact_metrics(rows, prediction_key, explicit_denial_only=False):
    buckets = {}
    for q in range(1, 6):
        part = [row for row in rows if row['question'] == q]
        counts = collections.Counter()
        for row in part:
            expected = row['reference']
            if explicit_denial_only and q == 5 and expected == 'unknown':
                expected = 'no'
            pred = row[prediction_key]
            if expected == 'unknown':
                counts['reference_unknown'] += 1
                counts['unassessable_decisive_answers'] += int(pred != 'unknown')
            else:
                counts['assessable'] += 1
                counts['correct' if expected == pred else 'abstain' if pred == 'unknown' else 'wrong'] += 1
        buckets[str(q)] = {k: counts[k] for k in ('assessable', 'correct', 'wrong', 'abstain', 'reference_unknown', 'unassessable_decisive_answers')}
    total = {key: sum(v[key] for v in buckets.values()) for key in next(iter(buckets.values()))}
    return {'total': total, 'by_question': buckets}


def experiment(cache, out):
    lock = check_inputs(cache)
    baseline = load_baseline(cache)
    exact_namespace = dict(baseline, verified=exact_verified)
    exact_decide = types.FunctionType(baseline['decide'].__code__, exact_namespace)
    candidates = json.loads((cache / 'pr151/candidates.json').read_text(encoding='utf-8'))
    annotations = json.loads((HERE / 'annotations.lock.json').read_text(encoding='utf-8'))
    seen_annotations, cases, facts, quotes, models = [], [], [], [], []
    value = dict(Y='yes', N='no', U='unknown')
    for record in records(cache):
        model, rows = record['model'], record['rows']
        raw, strict, gated = {}, {}, {}
        model_cases, model_facts, model_quotes = [], [], []
        for index, row in enumerate(rows):
            key = row_key(row)
            review_key, expected_facts, review_file, review_lines, note = CASES[index]
            assert key == review_key, 'Source review case order drift'
            handler, sent, body, prompt = context(cache, baseline, candidates, row)
            assert row['class'] == handler.get('class'), 'Original class metadata drift'
            assert row['uses_get_object'] == ('self.get_object()' in '\n'.join(body.values())), 'Original call metadata drift'
            request = {'model': model, 'stream': False,
                       'messages': [{'role': 'system', 'content': baseline['SYSTEM']},
                                    {'role': 'user', 'content': prompt}],
                       'options': {'temperature': 0, 'seed': baseline['SEED'],
                                   'num_ctx': baseline['NUM_CTX'], 'num_predict': baseline['NUM_PREDICT']}}
            parsed = baseline['parse'](row['answer_text'])
            old = baseline['decide'](parsed, sent, body)
            assert json.loads(json.dumps(old)) == row['decision'], f'Legacy replay mismatch: {model} {key}'
            improved = exact_decide(parsed, sent, body)
            gate = gated_decision(parsed, sent, body, handler['file'])
            raw[key], strict[key], gated[key] = old['coarse'], improved['coarse'], gate['coarse']
            raw_line_locations = collections.defaultdict(set)
            for file, contents in sent.items():
                for n in contents:
                    raw_line_locations[n].add(file)
            collision_lines = sorted(n for n, files in raw_line_locations.items() if len(files) > 1)
            model_cases.append({'model': model, 'case': key, 'original_set': row['set'],
                                'expected_original': row['expected'], 'legacy_raw': old['coarse'],
                                'exact_raw': improved['coarse'], 'bounded_gate': gate,
                                'reconstructed_prompt_sha256': sha256(prompt.encode('utf-8')),
                                'reconstructed_request_sha256': sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode('utf-8')),
                                'saved_answer_sha256': sha256(row['answer_text'].encode('utf-8')),
                                'source_scope': {'file': handler['file'], 'lines': handler['lines']},
                                'line_collision_numbers': collision_lines,
                                'original_output_tokens': row.get('output_tokens'),
                                'at_350_token_limit_not_proof_of_truncation': row.get('output_tokens') == 350,
                                'original_done_reason': row.get('done_reason'),
                                'reference_note': note, 'security_outcome': None})
            for q in range(1, 6):
                item = parsed.get(q, {'answer': 'unknown', 'quotes': []})
                tags = SEMANTICS[model][index].get(q, '')
                assert len(tags) == len(item['quotes']), f'Quote annotation count drift: {model} {key} {q}'
                relevant_legacy = False
                relevant_exact = False
                for j, quote in enumerate(item['quotes']):
                    semantic = tags[j]
                    ann = {'model': model, 'case': key, 'question': q, 'index': j,
                           'sha256': sha256(quote.encode('utf-8')), 'semantic': semantic}
                    seen_annotations.append(ann)
                    matches = exact_matches(quote, sent)
                    accepted = bool(baseline['verified']([quote], sent))
                    relevant_legacy |= accepted and semantic == 'S'
                    relevant_exact |= bool(matches) and semantic == 'S'
                    model_quotes.append(dict(ann, quote=quote, original_answer=item['answer'],
                                             legacy_accepted=accepted, exact_matches=matches,
                                             semantic_reason=REASONS[semantic]))
                model_facts.append({'model': model, 'case': key, 'question': q,
                                    'raw_answer': item['answer'], 'bounded_answer': gate['facts'][str(q)],
                                    'reference': value[expected_facts[q - 1]],
                                    'has_legacy_accepted_semantically_sufficient_quote': relevant_legacy,
                                    'has_exact_semantically_sufficient_quote': relevant_exact,
                                    'review_file': review_file, 'review_lines': review_lines,
                                    'reference_note': note})
        old_linked = linked(rows, raw)
        strict_linked = linked(rows, strict)
        for row, case in zip(rows, model_cases):
            assert old_linked[row_key(row)] == row['coarse_linked'], 'Legacy link replay mismatch'
            case.update(legacy_linked=old_linked[row_key(row)], exact_linked=strict_linked[row_key(row)])
        variants = {'legacy_raw': raw, 'legacy_linked': old_linked, 'exact_raw': strict,
                    'exact_linked': strict_linked, 'bounded_gate': gated,
                    'always_restricted': {row_key(r): 'restricted' for r in rows},
                    'always_unclear': {row_key(r): 'unclear' for r in rows}}
        code_quotes = [q for q in model_quotes if q['semantic'] != 'L']
        yes_facts = [f for f in model_facts if f['raw_answer'] == 'yes']
        models.append({'model': model, 'legacy_replay_mismatches': 0,
                       'labels': {name: label_metrics(rows, pred) for name, pred in variants.items()},
                       'facts_raw': fact_metrics(model_facts, 'raw_answer'),
                       'facts_bounded': fact_metrics(model_facts, 'bounded_answer'),
                       'facts_raw_explicit_denial_only_sensitivity': fact_metrics(model_facts, 'raw_answer', True),
                       'quotes': {'original_parser_total': len(model_quotes), 'code_quote_total': len(code_quotes),
                                  'location_metadata_total': len(model_quotes) - len(code_quotes),
                                  'legacy_accepted': sum(q['legacy_accepted'] for q in model_quotes),
                                  'exact_accepted': sum(bool(q['exact_matches']) for q in model_quotes),
                                  'semantic_counts': dict(collections.Counter(q['semantic'] for q in model_quotes)),
                                  'legacy_accepted_without_semantic_support': sum(q['legacy_accepted'] and q['semantic'] in 'PX' for q in model_quotes),
                                  'exact_accepted_without_semantic_support': sum(bool(q['exact_matches']) and q['semantic'] in 'PX' for q in model_quotes),
                                  'yes_answers': len(yes_facts),
                                  'yes_answers_with_legacy_sufficient_quote': sum(f['has_legacy_accepted_semantically_sufficient_quote'] for f in yes_facts),
                                  'yes_answers_with_exact_sufficient_quote': sum(f['has_exact_semantically_sufficient_quote'] for f in yes_facts)},
                       'bounded_supported_cases': sum(c['bounded_gate']['certificate']['supported'] for c in model_cases),
                       'line_collision_cases': sum(bool(c['line_collision_numbers']) for c in model_cases),
                       'original_missing_done_reason': sum(c['original_done_reason'] is None for c in model_cases),
                       'original_at_output_limit': sum(c['at_350_token_limit_not_proof_of_truncation'] for c in model_cases)})
        cases.extend(model_cases)
        facts.extend(model_facts)
        quotes.extend(model_quotes)
    assert seen_annotations == annotations, 'Frozen quote annotations drifted'
    # Test fixtures use the default pinned cache; fail rather than silently testing
    # other inputs when --cache is specified.
    import test_verifier
    test_verifier.VerifierTests.setUpClass = classmethod(lambda cls: setattr(cls, 'legacy', baseline))
    stream = io.StringIO()
    tests = unittest.TextTestRunner(stream=stream, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(test_verifier))
    (out / 'tests.txt').write_text(stream.getvalue(), encoding='utf-8', newline='\n')
    if not tests.wasSuccessful():
        raise AssertionError(stream.getvalue())
    summary = {'schema': 1, 'kind': 'post_hoc_saved_answer_replay', 'new_model_calls': 0,
               'independent_evaluation': False, 'reviewer': REVIEWER,
               'pr151_commit': lock['pr151_commit'], 'models': models,
               'regression_tests': {'run': tests.testsRun, 'failures': len(tests.failures), 'errors': len(tests.errors)},
               'security_outcome': None}
    write_json(out / 'summary.json', summary)
    write_rows(out / 'cases.jsonl', cases)
    write_rows(out / 'facts.jsonl', facts)
    write_rows(out / 'quotes.jsonl', quotes)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=HERE / '.cache')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    run_id = now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    out = args.out or HERE / 'runs' / run_id
    out.mkdir(parents=True, exist_ok=False)
    inputs = sorted([*HERE.glob('*.py'), HERE / 'inputs.lock.json', HERE / 'annotations.lock.json', HERE / 'PROTOCOL.md'])
    manifest = {'run_id': run_id, 'started_at': now.isoformat(), 'python': platform.python_version(),
                'execution': 'offline_saved_answer_replay', 'new_model_calls': 0,
                'inputs_sha256': {p.name: sha256(p.read_bytes()) for p in inputs},
                'original_model_runtime': {'digest': None, 'ollama_version': None, 'run_id': None,
                                           'reason': 'not recorded in original tune JSON'},
                'model_rerun': {'status': 'not_run', 'reason': 'offline replay by design; this command does not probe or call a model',
                                'original_study_preflight': '2026-11-13 KST: no ollama command/process/default executable found; loopback api/tags refused',
                                'downloads': 0}}
    try:
        summary = experiment(args.cache, out)
        manifest['end_reason'] = 'completed'
        manifest['output_sha256'] = {p.name: sha256(p.read_bytes()) for p in sorted(out.iterdir()) if p.is_file()}
        print(json.dumps({'output': str(out), 'regression_tests': summary['regression_tests'],
                          'models': [{'model': m['model'], 'labels': m['labels'], 'facts': m['facts_raw']['total'], 'quotes': m['quotes']} for m in summary['models']]}, ensure_ascii=False, indent=2))
    except Exception as error:
        manifest['end_reason'] = 'failed'
        manifest['error'] = str(error)
        raise
    finally:
        manifest['finished_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
        write_json(out / 'run.json', manifest)


if __name__ == '__main__':
    main()
