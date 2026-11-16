"""Verify frozen Qwen2.5 requests, response provenance and offline scoring."""
import json
import types

from baseline import load_baseline
from prepare_inputs import HERE, check_inputs, sha256
from run_qwen25 import CONFIGS, MODEL, cases_for, read, score, summarize
from verifier import exact_verified


def verify(suite, folder):
    check_inputs(HERE / '.cache')
    baseline = load_baseline(HERE / '.cache')
    current = load_baseline(HERE / '.cache/latest')
    exact = types.FunctionType(baseline['decide'].__code__, dict(baseline, verified=exact_verified))
    system, cases = cases_for(suite, baseline)
    freeze, run = read(folder / 'freeze.json'), read(folder / 'run.json')
    assert run['end_reason'] == 'completed'
    assert freeze['system'] == system
    assert freeze['system_sha256'] == sha256(system.encode())
    assert freeze['settings'] == CONFIGS[suite]['settings']
    assert freeze['settings_sha256'] == sha256(json.dumps(freeze['settings'], sort_keys=True).encode())
    model = read(HERE / 'qwen25-model.json')
    assert sha256(json.dumps(model['manifest'], separators=(',', ':'), ensure_ascii=False).encode()) == model['manifest_sha256']
    assert freeze['manifest_sha256'] == model['manifest_sha256']
    assert freeze['model_sha256'] == model['model_sha256']
    for name, digest in freeze['input_sha256'].items():
        assert sha256((HERE / name).read_bytes()) == digest, name
    for name, digest in run['output_sha256'].items():
        assert sha256((folder / name).read_bytes()) == digest, name
    props = read(folder / 'runtime-props.json')
    assert props['model_alias'] == MODEL
    assert props['default_generation_settings']['n_ctx'] == CONFIGS[suite]['context']
    assert freeze['chat_template_sha256'] == sha256(props['chat_template'].encode())
    slot = read(folder / 'final-slots.json')[0]
    assert slot['n_ctx'] == CONFIGS[suite]['context']
    assert slot['params']['temperature'] == 0
    assert slot['params']['seed'] == CONFIGS[suite]['settings']['seed']
    assert slot['params']['max_tokens'] == CONFIGS[suite]['settings']['max_tokens']
    assert slot['params']['n_predict'] == CONFIGS[suite]['settings']['max_tokens']
    rows = [json.loads(line) for line in (folder / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
    archived_inputs = {r['case']: r['reconstructed_request_sha256'] for r in
                       (json.loads(line) for line in (HERE / 'runs/2026-11-13-final/cases.jsonl').read_text(encoding='utf-8').splitlines())
                       if r['model'] == MODEL}
    assert len(rows) == len(cases) == run['completed_cases'] == run['model_calls_attempted']
    for row, case in zip(rows, cases):
        assert row['id'] == case['id'] and row['reference_facts'] == case['reference_facts']
        assert row['expected'] == case['expected'] and row['split'] == case['split']
        request = read(folder / (case['id'] + '.request.json'))
        expected = dict(CONFIGS[suite]['settings'], messages=[{'role': 'system', 'content': system},
                                                            {'role': 'user', 'content': case['prompt']}])
        assert request == expected, 'Prompt/settings/label leakage or drift'
        assert row['request_sha256'] == sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode())
        if suite == 'synthetic':
            qwen3 = read(HERE / 'runs/2026-11-13-qwen3-live' / (case['id'] + '.request.json'))
            assert qwen3['messages'] == request['messages']
            assert {k: v for k, v in qwen3.items() if k not in ('model', 'chat_template_kwargs')} == {
                k: v for k, v in request.items() if k != 'model'}
        else:
            ollama = read(folder / (case['id'] + '.original-ollama-request.json'))
            assert ollama == {'model': MODEL, 'stream': False, 'messages': request['messages'],
                              'options': {'temperature': 0, 'seed': 150, 'num_ctx': 16384, 'num_predict': 350}}
            assert sha256(json.dumps(ollama, ensure_ascii=False, sort_keys=True).encode()) == archived_inputs[row['app'] + '/' + row['endpoint']]
        response = read(folder / (case['id'] + '.response.json'))
        assert row['answer_text'] == response['choices'][0]['message']['content']
        assert row['finish_reason'] == response['choices'][0]['finish_reason']
        assert row['usage'] == response['usage']
        assert row['rendered_prompt_sha256'] == sha256(read(folder / (case['id'] + '.rendered-prompt.json'))['prompt'].encode())
        replay = json.loads(json.dumps(score(case, row['answer_text'], baseline, current, exact)))
        for key, value in replay.items():
            assert row[key] == value, (case['id'], key)
        assert row == read(folder / (case['id'] + '.result.json'))
        assert row['security_outcome'] is None
    summary = read(folder / 'summary.json')
    for key, value in summarize(suite, rows, cases).items():
        assert summary[key] == value, key
    review = read(HERE / ('qwen25-' + suite + '-semantic-review.json'))
    assert review['results_sha256'] == sha256((folder / 'results.jsonl').read_bytes())
    quote_index = {(r['id'], q['question'], q['index']): (r, q) for r in rows for q in r['quote_checks']}
    assert len(review['quotes']) == len(quote_index)
    assert len({(q['case'], q['question'], q['index']) for q in review['quotes']}) == len(quote_index)
    for annotation in review['quotes']:
        row, quote = quote_index[(annotation['case'], annotation['question'], annotation['index'])]
        assert annotation['quote'] == quote['quote']
        assert annotation['quote_sha256'] == sha256(quote['quote'].encode())
        assert annotation['raw_answer'] == row['parsed'][str(quote['question'])]['answer']
        assert annotation['legacy_accepted'] == quote['legacy_accepted']
        assert annotation['exact_accepted'] == bool(quote['exact_matches'])
    return {'suite': suite, 'responses_replayed': len(rows), 'frozen_hashes_match': True,
            'request_reconstruction_matches': True, 'metrics_match': True,
            'semantic_annotation_provenance_matches': True, 'new_model_calls': 0}


if __name__ == '__main__':
    outputs = [verify(suite, HERE / 'runs' / ('2026-11-13-qwen25-' + suite)) for suite in CONFIGS]
    print(json.dumps(outputs, indent=2))
