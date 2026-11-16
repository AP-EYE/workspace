"""Verify archived bytes, freeze boundaries and re-score live answers offline."""
import json
import types
from pathlib import Path

from baseline import load_baseline
from prepare_inputs import HERE, check_inputs, sha256
from run_local import SETTINGS, material, measure
from fresh_cases import CASES
from verifier import exact_verified, gated_decision


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def verify():
    check_inputs(HERE / '.cache')
    for name in ('2026-11-13-final', '2026-11-13-qwen3-live'):
        folder = HERE / 'runs' / name
        run = read(folder / 'run.json')
        assert run['end_reason'] == 'completed'
        for file, digest in run['output_sha256'].items():
            assert sha256((folder / file).read_bytes()) == digest, (name, file)
        for file, digest in run.get('inputs_sha256', {}).items():
            assert sha256((HERE / file).read_bytes()) == digest, ('offline input', file)
    live = HERE / 'runs/2026-11-13-qwen3-live'
    freeze = read(live / 'freeze.json')
    for file, digest in freeze['input_sha256'].items():
        assert sha256((HERE / file).read_bytes()) == digest, ('live freeze', file)
    assert freeze['settings'] == SETTINGS
    assert freeze['system_sha256'] == sha256(freeze['system'].encode('utf-8'))
    assert freeze['settings_sha256'] == sha256(json.dumps(SETTINGS, sort_keys=True).encode('utf-8'))
    props = read(live / 'runtime-props.json')
    assert props['build_info'] == 'b12030-a91eab67d'
    assert props['model_alias'] == SETTINGS['model']
    assert props['total_slots'] == 1
    baseline = load_baseline(HERE / '.cache')
    exact_decide = types.FunctionType(baseline['decide'].__code__, dict(baseline, verified=exact_verified))
    rows = [json.loads(line) for line in (live / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(rows) == len(CASES) == 10
    for row, case in zip(rows, CASES):
        assert row['id'] == case['id']
        sent, body, prompt = material(case)
        expected_request = dict(SETTINGS, messages=[{'role': 'system', 'content': freeze['system']}, {'role': 'user', 'content': prompt}])
        request = read(live / (case['id'] + '.request.json'))
        assert request == expected_request, 'Unexpected prompt, labels or settings sent'
        assert row['request_sha256'] == sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode('utf-8'))
        response = read(live / (case['id'] + '.response.json'))
        choice = response['choices'][0]
        assert choice['finish_reason'] == row['finish_reason'] == 'stop'
        assert choice['message']['content'] == row['answer_text']
        items = baseline['parse'](row['answer_text'])
        for n in range(1, 6):
            items.setdefault(n, {'answer': 'unknown', 'quotes': []})
        old = json.loads(json.dumps(baseline['decide'](items, sent, body)))
        strict = json.loads(json.dumps(exact_decide(items, sent, body)))
        assert old == row['legacy']
        assert strict == row['exact']
        assert gated_decision(items, sent, body, case['target_file']) == row['bounded_gate']
    assert measure(rows) == read(live / 'summary.json')['metrics']
    assert sha256((live / 'results.jsonl').read_bytes()) == read(HERE / 'local-semantic-review.json')['results_sha256']
    return {'pinned_inputs': 11, 'archived_runs': 2, 'live_responses_replayed': 10,
            'frozen_files_unchanged': True, 'output_hashes_match': True,
            'request_reconstruction_matches': True, 'new_model_calls': 0}


if __name__ == '__main__':
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
