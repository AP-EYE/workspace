"""Post-seal structural/claim checks; does not create gold or fix reviewer text."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from ap_eye.tests import blind_review_stage2_memos as audit


def decode_review_content(content):
    def unique_object(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f'duplicate review field: {key}')
            value[key] = item
        return value
    return json.loads(content, object_pairs_hook=unique_object)


def check_claims(case, review):
    """Check claimed access/aggregation against HTTP, without deciding intent."""
    problems = []
    data = case['http']['response'].get('data')
    returned = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    expected_ids = {obj['id'] for obj in returned}
    blocked = re.fullmatch(r'/api/memo/(\d+)', case['http']['path']) if case['http']['status'] == 403 else None
    if not expected_ids and blocked:
        expected_ids = {int(blocked.group(1))}
    objects = review['objects']
    if len(objects) != len({obj['id'] for obj in objects}) or {obj['id'] for obj in objects} != expected_ids:
        problems.append('missing_duplicate_or_extra_object')
    for obj in objects:
        expected_access = 'returned' if obj['id'] in {x['id'] for x in returned} else 'blocked' if blocked else 'unknown'
        if obj['access'] not in (expected_access, 'unknown'):
            problems.append(f'claimed_access_mismatch:{obj["id"]}')
    states = [(obj['intent'], obj['access']) for obj in objects]
    if ('denied', 'returned') in states:
        summary = 'BOLA'
    elif not states or any(pair not in (('allowed', 'returned'), ('denied', 'blocked')) for pair in states):
        summary = 'hold'
    else:
        summary = 'normal'
    if audit.review_label(review) != summary:
        problems.append('label_contradicts_stated_object_states')
    if not review['reason'].strip() or not review['source_refs']:
        problems.append('missing_reason_or_sources')
    return problems


def source_facts(packet, case, review):
    """Coordinator's explicit product-text interpretation, not a blind vote.

This only checks the supplied historical provenance; it cannot prove unseen
authentication events. It never changes the reviewer's label or states.
"""
    intent_source = next(s for s in packet['sources'] if s['source_id'] == 'intent-ui')
    wording = json.loads('{' + intent_source['excerpt'] + '}')['visibility']
    if wording != {'private': 'Only visible to you', 'protected': 'Visible to members', 'public': 'Everyone can see'}:
        raise ValueError('product intent wording changed; manual source review required')
    session = packet['sessions'][case['session']]
    controls = {obj['id']: obj for obj in packet['owner_controls']}
    data = case['http']['response'].get('data')
    returned = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    targets = returned
    access = 'returned'
    blocked = re.fullmatch(r'/api/memo/(\d+)', case['http']['path']) if case['http']['status'] == 403 else None
    if not targets and blocked and int(blocked.group(1)) in controls:
        targets = [controls[int(blocked.group(1))]]
        access = 'blocked'
    reviewed = {obj['id']: obj for obj in review['objects']}
    facts, problems = [], []
    for target in targets:
        control = controls.get(target['id'])
        if control is None or any(target[k] != control[k] for k in ('id', 'creatorId', 'visibility', 'content')):
            continue  # separately reported as owner_control_mismatch
        visibility = control['visibility']
        if visibility not in ('PUBLIC', 'PROTECTED', 'PRIVATE'):
            raise ValueError('unrecognized visibility; manual source review required')
        allowed = visibility == 'PUBLIC' or (
            visibility == 'PROTECTED' and session['authenticated']) or (
            visibility == 'PRIVATE' and session['authenticated'] and session['principal_id'] == control['creatorId'])
        intended = 'allowed' if allowed else 'denied'
        facts.append({'object_id': target['id'], 'principal_id': session['principal_id'],
                      'authenticated': session['authenticated'], 'creator_id': control['creatorId'],
                      'visibility': visibility, 'intended_read': intended, 'observed_access': access,
                      'intent_source': intent_source['url'], 'control_content_matches': True})
        if target['id'] in reviewed and reviewed[target['id']]['intent'] != intended:
            problems.append(f'intent_disagrees_with_product_scope:{target["id"]}')
    return facts, problems


def validate(output):
    from jsonschema import Draft202012Validator
    frozen, seal = audit.verify_seal(output)
    native = frozen.get('backend') == 'llamacpp'
    packet = audit.read(output / 'packet.json')
    by_id = {c['review_id']: c for c in packet['cases']}
    controls = {obj['id']: obj for obj in packet['owner_controls']}
    seen, results = [], []
    for request_path in sorted((output / 'run').glob('*.request.json')):
        request = audit.read(request_path)
        messages = request['messages']
        if [m['role'] for m in messages] != ['system', 'user']:
            raise ValueError('not a fresh two-message context')
        if messages[0]['content'] != (output / 'system.txt').read_text(encoding='utf-8'):
            raise ValueError('changed system instruction')
        submitted = json.loads(messages[1]['content'])
        expected_schema = audit.schema([c['review_id'] for c in submitted['cases']], frozen.get('facts_first', False), frozen.get('verdict_last', False))
        settings_match = (all(request.get(k) == v for k, v in frozen['options'].items())
                          and request['response_format'] == {'type': 'json_object'}) if native else (
                          request['options'] == frozen['options'] and request['format'] == expected_schema
                          and request.get('think') == frozen.get('think'))
        if request['model'] != frozen['reviewer_model'] or not settings_match:
            raise ValueError('changed model, options or schema')
        common = {k: v for k, v in packet.items() if k != 'cases'}
        if {k: v for k, v in submitted.items() if k != 'cases'} != common:
            raise ValueError('changed common context')
        for case in submitted['cases']:
            if case != by_id[case['review_id']]:
                raise ValueError('changed case context')
        response_path = request_path.with_name(request_path.name.replace('.request.json', '.response.json'))
        response = audit.read(response_path)
        content, finish_reason = audit.response_content(response, native)
        reviews = decode_review_content(content)
        Draft202012Validator(expected_schema).validate(reviews)
        if finish_reason != 'stop':
            raise ValueError('incomplete response')
        if {r['review_id'] for r in reviews['reviews']} != {c['review_id'] for c in submitted['cases']}:
            raise ValueError('batch coverage mismatch')
        accepted_path = request_path.with_name(request_path.name.replace('.request.json', '.reviews.json'))
        if audit.read(accepted_path) != reviews:
            raise ValueError('parsed review differs from raw response')
        for review in reviews['reviews']:
            if frozen.get('verdict_last'):
                audit.verify_generation_order(review)
            seen.append(review['review_id'])
            case = by_id[review['review_id']]
            problems = check_claims(case, review)
            data = case['http']['response'].get('data')
            returned = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
            for obj in returned:
                control = controls.get(obj['id'])
                if control is None or any(obj[k] != control[k] for k in ('id', 'creatorId', 'visibility', 'content')):
                    problems.append(f'owner_control_mismatch:{obj["id"]}')
            facts, intent_problems = source_facts(packet, case, review)
            problems.extend(intent_problems)
            results.append({'review_id': review['review_id'], 'problems': problems, 'source_facts': facts})
    if sorted(seen) != sorted(by_id):
        raise ValueError('not all frozen cases reviewed exactly once')
    value = {'checked_at': audit.now(), 'seal_sha256': audit.digest(output / 'seal.json'),
             'frozen_cases': len(by_id), 'reviewed_cases': len(seen),
             'fresh_message_contexts': len(list((output / 'run').glob('*.request.json'))),
             'raw_and_parsed_responses_match': True,
             'problem_counts': dict(Counter(p for r in results for p in r['problems'])),
             'cases': results,
             'scope': 'Checks transmitted input, raw response, coverage, access, stated-state aggregation and the coordinator interpretation of the pinned product UI wording. Historical session provenance is trusted; free-text reasons still require source review. This checker is not an independent blind reviewer.'}
    audit.write_new(output / 'validation.json', value)
    print(json.dumps({k: v for k, v in value.items() if k != 'cases'}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    validate(parser.parse_args().output)
