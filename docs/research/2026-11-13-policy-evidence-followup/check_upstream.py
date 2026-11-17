"""Check the author's subsequent collision fix without changing frozen runs."""
import argparse
import base64
import json
import subprocess

from baseline import context, load_baseline, records, row_key
from prepare_inputs import HERE, check_inputs, sha256
from run import write_json
from run_local import material
from fresh_cases import CASES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch', action='store_true', help='Fetch pinned updated script with gh')
    args = parser.parse_args()
    record = json.loads((HERE / 'upstream-check.json').read_text(encoding='utf-8'))
    entry = record['latest_script']
    root = HERE / '.cache/latest'
    target = root / 'pr151/draft_policy.py'
    if args.fetch and not target.exists():
        reply = subprocess.run(['gh', 'api', entry['api']], capture_output=True, check=True, timeout=60)
        data = base64.b64decode(json.loads(reply.stdout)['content'])
        assert sha256(data) == entry['sha256']
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(data)
    assert sha256(target.read_bytes()) == entry['sha256']
    cache = HERE / '.cache'
    check_inputs(cache)
    old = load_baseline(cache)
    new = load_baseline(root)
    candidates = json.loads((cache / 'pr151/candidates.json').read_text(encoding='utf-8'))
    mismatches = []
    for rec in records(cache):
        for row in rec['rows']:
            _, sent, body, _ = context(cache, old, candidates, row)
            verdict = new['decide'](new['parse'](row['answer_text']), sent, body)
            if json.loads(json.dumps(verdict)) != row['decision']:
                mismatches.append([rec['model'], row_key(row)])
    assert not mismatches
    a, b = 'return Item.objects.filter(user=request.user)', 'return object'
    collision = {'a.py': {10: a}, 'b.py': {10: b}}
    assert new['verified']([a, b], collision) == [a, b]
    assert new['verified']([a, b], dict(reversed(list(collision.items())))) == [a, b]
    live = HERE / 'runs/2026-11-13-qwen3-live'
    rows = [json.loads(s) for s in (live / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
    changes, label_changes, eval_quotes_new = [], [], 0
    for row, case in zip(rows, CASES):
        sent, body, _ = material(case)
        parsed = new['parse'](row['answer_text'])
        result = json.loads(json.dumps(new['decide'](parsed, sent, body)))
        if result['coarse'] != row['legacy']['coarse']:
            label_changes.append(case['id'])
        for key in result:
            if result[key] != row['legacy'][key]:
                changes.append({'case': case['id'], 'field': key, 'old': row['legacy'][key], 'new': result[key]})
        if case['split'] == 'evaluation':
            eval_quotes_new += sum(bool(new['verified']([q], sent)) for item in parsed.values() for q in item['quotes'])
    assert not label_changes
    report = {'upstream_head': record['observed_pr151_head'], 'script_sha256': entry['sha256'],
              'saved_answer_replays': 30, 'saved_decision_mismatches': mismatches,
              'collision_both_files_preserved': True, 'fresh_saved_response_replays': 10,
              'fresh_label_changes': label_changes, 'fresh_decision_field_changes': changes,
              'evaluation_quotes_verified_after_fix': eval_quotes_new,
              'evaluation_quotes_total': 9, 'new_model_calls': 0,
              'operator_inversion_still_accepted': bool(new['verified'](['if owner_id != user_id:'], {'a.py': {1: 'if owner_id == user_id:'}}))}
    # Do not replace any frozen original result. An existing report must agree.
    output = HERE / 'upstream-replay.json'
    if output.exists():
        assert json.loads(output.read_text(encoding='utf-8')) == report
    else:
        write_json(output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
