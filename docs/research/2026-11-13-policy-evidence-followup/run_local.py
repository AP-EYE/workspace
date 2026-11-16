"""Generate on a local llama.cpp server using already-present model weights.

No model download, no retries, and no overwrite. Freeze inputs before generation.
"""
import argparse
import datetime as dt
import json
import platform
import time
import types
import urllib.request
import uuid
from pathlib import Path

from baseline import load_baseline
from fresh_cases import CASES
from prepare_inputs import HERE, check_inputs, sha256
from run import write_json, write_rows
from verifier import exact_matches, exact_verified, gated_decision

ENDPOINT = 'http://127.0.0.1:18083'
SETTINGS = {'model': 'local-qwen3-8b', 'stream': False, 'temperature': 0, 'seed': 153,
            'max_tokens': 512, 'top_p': 1, 'repeat_penalty': 1,
            'chat_template_kwargs': {'enable_thinking': False}}
RUNTIME = {'engine': 'llama.cpp', 'version': '0.8.0-dev', 'build': 12030, 'commit': 'a91eab67d',
           'image_digest': 'sha256:3944f77ce0553ebd2d5466871fa73d1de998b981be5442424e18157013fe62fd',
           'model': 'Qwen3 8B, existing Ollama GGUF',
           'model_sha256': 'a3de86cd1c132c822487ededd47a324c50491393e6565cd14bafa40d0b8e686f',
           'model_bytes': 5225374496, 'hardware': 'Intel Core Ultra 5 225H, CPU only',
           'threads': 8, 'context': 4096, 'parallel': 1, 'model_downloads': 0}


def call(path, payload=None, timeout=180):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(ENDPOINT + path, data=data, headers={'Content-Type': 'application/json'})
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def material(case):
    body = dict(enumerate(case['code'].splitlines(), 1))
    sent = {case['target_file']: body}
    target = f"### {case['target_file']}:1-{len(body)}\n" + '\n'.join(f'{n}: {t}' for n, t in body.items())
    blocks = []
    for path, code in case['context'].items():
        lines = dict(enumerate(code.splitlines(), 1))
        sent[path] = lines
        blocks.append(f'### {path}:1-{len(lines)}\n' + '\n'.join(f'{n}: {t}' for n, t in lines.items()))
    prompt = '[대상 경로]\n' + target + '\n\n[참고]\n' + ('\n\n'.join(blocks) or '(없음)') + '\n\n[대상 경로]에 대해 1~5번을 답해줘.'
    return sent, body, prompt


def measure(results):
    output = {}
    for split in ('calibration', 'evaluation'):
        rows = [r for r in results if r['split'] == split]
        section = {'n': len(rows), 'labels': {}, 'facts': {},
                   'finish_reasons': {key: sum(r['finish_reason'] == key for r in rows)
                                      for key in sorted({str(r['finish_reason']) for r in rows})}}
        for variant in ('legacy', 'exact', 'bounded_gate'):
            matrix = {gold: {pred: 0 for pred in ('open', 'restricted', 'unclear')} for gold in ('open', 'restricted', 'unclear')}
            for row in rows:
                matrix[row['expected']][row[variant]['coarse']] += 1
            determinate = [r for r in rows if r['expected'] != 'unclear']
            section['labels'][variant] = {
                'matrix': matrix, 'correct_all': sum(matrix[g][g] for g in matrix),
                'determinate_total': len(determinate),
                'correct_determinate': sum(r[variant]['coarse'] == r['expected'] for r in determinate),
                'wrong_determinate': sum(r[variant]['coarse'] not in (r['expected'], 'unclear') for r in determinate),
                'abstain_determinate': sum(r[variant]['coarse'] == 'unclear' for r in determinate),
                'all_abstain': sum(r[variant]['coarse'] == 'unclear' for r in rows),
                'false_open': matrix['restricted']['open'], 'false_restricted': matrix['open']['restricted'],
                'open_detected': matrix['open']['open'], 'open_total': sum(matrix['open'].values()),
                'unjustified_decisive_on_unknown_reference': matrix['unclear']['open'] + matrix['unclear']['restricted'],
            }
        for q in range(1, 6):
            section['facts'][str(q)] = {key: sum(
                ('correct' if r['parsed'][str(q)]['answer'] == r['reference_facts'][str(q)] else
                 'abstain' if r['parsed'][str(q)]['answer'] == 'unknown' else 'wrong') == key for r in rows)
                for key in ('correct', 'wrong', 'abstain')}
        section['facts_total'] = {key: sum(q[key] for q in section['facts'].values()) for key in ('correct', 'wrong', 'abstain')}
        qrows = [q for r in rows for q in r['quote_checks']]
        section['quotes'] = {'total': len(qrows), 'legacy_accepted': sum(q['legacy_accepted'] for q in qrows),
                             'exact_accepted': sum(bool(q['exact_matches']) for q in qrows)}
        output[split] = section
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    check_inputs(HERE / '.cache')
    baseline = load_baseline(HERE / '.cache')
    exact_decide = types.FunctionType(baseline['decide'].__code__, dict(baseline, verified=exact_verified))
    system = baseline['SYSTEM'] + '\n이번 세트의 5번은 명시적인 권한 거부 분기만 묻는다. 단순 소유자 필터가 빈 결과가 될 수 있다는 추론은 제외한다.'
    paths = [HERE / p for p in ('fresh_cases.py', 'run_local.py', 'verifier.py', 'baseline.py', 'run.py', 'inputs.lock.json', 'FRESH_PROTOCOL.md')]
    frozen = {p.name: sha256(p.read_bytes()) for p in paths}
    now = dt.datetime.now(dt.timezone.utc)
    freeze = {'run_id': now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8],
              'frozen_at': now.isoformat(), 'python': platform.python_version(), 'input_sha256': frozen,
              'system': system, 'system_sha256': sha256(system.encode('utf-8')),
              'settings': SETTINGS, 'settings_sha256': sha256(json.dumps(SETTINGS, sort_keys=True).encode('utf-8')),
              'runtime': RUNTIME, 'case_ids': [c['id'] for c in CASES], 'independent_benchmark': False,
              'evaluation_answers_seen_at_freeze': False, 'policy_notes_sent': False}
    write_json(args.out / 'freeze.json', freeze)
    write_json(args.out / 'runtime-props.json', call('/props', timeout=10))
    write_json(args.out / 'runtime-models.json', call('/v1/models', timeout=10))
    results, calls = [], 0
    end = {'run_id': freeze['run_id'], 'started_at': now.isoformat()}
    try:
        for case in CASES:
            assert all(sha256(p.read_bytes()) == frozen[p.name] for p in paths), 'Frozen experiment changed'
            sent, body, prompt = material(case)
            payload = dict(SETTINGS, messages=[{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}])
            write_json(args.out / (case['id'] + '.request.json'), payload)
            start = time.monotonic()
            calls += 1
            reply = call('/v1/chat/completions', payload)
            write_json(args.out / (case['id'] + '.response.json'), reply)
            elapsed = round(time.monotonic() - start, 3)
            choice = reply['choices'][0]
            answer = choice['message'].get('content') or ''
            parsed = baseline['parse'](answer)
            for n in range(1, 6):
                parsed.setdefault(n, {'answer': 'unknown', 'quotes': []})
            quote_checks = [{'question': q, 'index': j, 'quote': quote,
                             'legacy_accepted': bool(baseline['verified']([quote], sent)),
                             'exact_matches': exact_matches(quote, sent)}
                            for q, item in parsed.items() for j, quote in enumerate(item['quotes'])]
            row = {'id': case['id'], 'split': case['split'], 'expected': case['expected'],
                   'reference_facts': {str(n): dict(Y='yes', N='no', U='unknown')[v] for n, v in enumerate(case['facts'], 1)},
                   'policy_note_not_sent': case['policy_note'], 'answer_text': answer,
                   'parsed': json.loads(json.dumps(parsed)), 'seconds': elapsed,
                   'request_sha256': sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')),
                   'finish_reason': choice.get('finish_reason'), 'usage': reply.get('usage'),
                   'legacy': baseline['decide'](parsed, sent, body), 'exact': exact_decide(parsed, sent, body),
                   'bounded_gate': gated_decision(parsed, sent, body, case['target_file']),
                   'quote_checks': quote_checks, 'security_outcome': None}
            results.append(row)
            print(f"{case['id']}: {choice.get('finish_reason')}, {reply.get('usage')}, {elapsed}s", flush=True)
        write_rows(args.out / 'results.jsonl', results)
        summary = {'kind': 'new_local_model_generation', 'model': RUNTIME, 'model_calls': calls,
                   'new_independent_real_app_evaluation': False, 'metrics': measure(results), 'security_outcome': None}
        write_json(args.out / 'summary.json', summary)
        end['end_reason'] = 'completed'
    except Exception as error:
        end['end_reason'] = 'failed'
        end['error'] = str(error)
        if results:
            write_rows(args.out / 'partial-results.jsonl', results)
        raise
    finally:
        end.update(finished_at=dt.datetime.now(dt.timezone.utc).isoformat(), model_calls_attempted=calls,
                   completed_cases=len(results))
        end['output_sha256'] = {p.name: sha256(p.read_bytes()) for p in sorted(args.out.iterdir()) if p.is_file()}
        write_json(args.out / 'run.json', end)


if __name__ == '__main__':
    main()
