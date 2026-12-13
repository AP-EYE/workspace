"""#312: ML -> Jev -> 판정 LLM 단계별 남는 건수와 BOLA 누락 (ARTEX 656건, #302 정답표).

모델을 새로 부르지 않는다. 단계별 판단 근거:
- 규칙 필터: PR #304 prefilter.stage (상태 코드, 공개·본인 범위 엔드포인트, 빈 응답).
- ML: 운영 번들(vulnshop-b1-request-v2-final)을 656건 전부에 오프라인으로 적용한다. 운영 코드는 다른 API를
  api_mismatch로 거절하므로 이 단계는 운영 경로가 아니다(임성빈 12/04 브리핑 6절과 같은 조건).
  owner_is_other는 정답표의 요청자·소유자 가명으로 채운다(정책+신원이 있을 때 얻는 값과 같다). 없으면 -1.
- Jev: 저장된 결과만 쓴다. 정책 없음(656건, live-first)과 정책 제공(규칙 통과 109건, 3회).
  요청자 != 소유자 규칙(PR #304 id_mismatch_rule)은 Jev가 normal이어도 LLM으로 보낸다.
- 규칙 사실: 운영 session_facts + fact_decision으로 판정이 정해지면 LLM을 부르지 않는다.
  검토된 설정(ownership-issue214.json)은 dvapi·crapi 일부만 있다.
라벨은 단계 판단에 쓰지 않고, 남은 건수를 셀 때만 붙인다.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from ap_eye.analyzers.ml_bundle import load_bundle
from ap_eye.analyzers.ml_request_adapter import request_row, safe_features
from ap_eye.collector.gateway import to_event
from ap_eye.collector.session import to_record
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import session_budget, session_facts
from ap_eye.model.stage2_generation import fact_decision
from ap_eye.screening.ownership import Ownership

ROOT = Path(__file__).resolve().parents[3]
RESEARCH = ROOT / 'docs/research'
GT = RESEARCH / '2026-12-04-artex-ground-truth/ground-truth-656.jsonl'
JEV_PLAIN = RESEARCH / '2026-12-04-jev-artex/live-first/results.jsonl'
JEV_POLICY = RESEARCH / '2026-12-04-jev-policy-screening/jev-policy'
BUNDLE = ROOT / 'src/ap_eye/analyzers/ml_assets/vulnshop_request_bola_v1/model/vulnshop-b1-request-v2-final.skops'
OWNERSHIP = ROOT / 'src/examples/ownership-issue214.json'
RUNS = ('results-r4', 'results', 'results-r2', 'results-r3')  # r4: 12/05 #312 실제 재실행, 나머지는 PR #304 저장본


def jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def ml_flags(docs: dict, gt: dict) -> dict[str, bool]:
    """True = ML 의심(다음 단계로), False = 정상으로 빠짐. 점수를 못 내면 의심으로 둔다(정상으로 세지 않음)."""
    bundle = load_bundle(BUNDLE)
    threshold, out = float(bundle.model.threshold_), {}
    for rid, g in gt.items():
        owner = int(g['owner_alias'] != g['actor_alias']) if g['owner_alias'] and g['actor_alias'] else -1
        row = request_row(safe_features(to_event(to_record(docs[rid]['filebeat_source'])), owner_is_other=owner))
        out[rid] = True if row is None else float(bundle.model.decision_function([row])[0]) > threshold
    return out


def id_mismatch() -> dict[str, bool]:
    sys.path.insert(0, str(RESEARCH / '2026-12-04-jev-policy-screening'))
    from id_mismatch_rule import owner_ref
    out = {}
    for r in jsonl(JEV_POLICY / 'requests.jsonl'):
        state = r['payload']['state']
        me, own = state['ownership']['requester_identity'], owner_ref(state)
        out[r['request_id']] = bool(me.startswith('ref_') and isinstance(own, str) and own.startswith('ref_') and own != me)
    return out


def fact_decided(docs: list[dict], by_id: dict, rids: list[str], ownership: Ownership) -> dict[str, str | None]:
    from ap_eye.experiments.issue279_raw_vs_summary import session_through  # #279 실험 코드(같은 세션 재현)
    first = {'status': 'ok', 'decision': 'suspect'}
    out = {}
    for rid in rids:
        anchor = by_id[rid]
        events = []
        for d in session_through(docs, anchor):
            event = to_event(to_record(d['filebeat_source']))
            event.update(basis='token', anchor=d is anchor)
            events.append(event)
        facts = session_facts(summarize_session(events, max_bytes=session_budget(first), ownership=ownership))
        out[rid] = decided_by_facts(facts)
    return out


def decided_by_facts(facts: dict[str, str]) -> str | None:
    """운영 fact_decision은 object까지 규칙 사실인 조합만 인정해 익명+차단 외에는 None이다.
    여기서는 #279 운영 프롬프트 133건에서 LLM이 예외 없이 따른 조합을 쓴다
    (denied+returned+confirmed -> BOLA 12/12, allowed+returned+confirmed -> 정상 2/2, anonymous+blocked -> 정상 9/9)."""
    decided = fact_decision(facts)
    if decided:
        return decided[0]
    if facts.get('identity') == 'confirmed' and facts.get('access') == 'returned':
        return {'denied': 'BOLA', 'allowed': '정상'}.get(facts.get('authorization'))
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-bulk', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--llm-model', help='주면 Jev 뒤에 남은 요청 전부(규칙 사실 판정 건 포함)를 운영 2차 경로로 판정한다')
    parser.add_argument('--endpoint', default='http://127.0.0.1:11434')
    args = parser.parse_args()

    sys.path.insert(0, str(RESEARCH / '2026-12-04-jev-policy-screening'))
    from prefilter import stage
    rows = [json.loads(line) for line in args.private_bulk.read_text(encoding='utf-8').splitlines() if line.strip()]
    docs = [r for r in rows if 'filebeat_source' in r]
    by_id = {d['campaign_request_id']: d for d in docs}
    gt = {g['request_id']: g for g in jsonl(GT)}
    label = {rid: g['label'] for rid, g in gt.items()}

    rule_pass = {rid: stage(by_id[rid]) is None for rid in gt}
    ml = ml_flags(by_id, gt)
    jev_plain = {r['request_id']: r['choice'] for r in jsonl(JEV_PLAIN)}
    jev_policy = {n: {r['request_id']: r['choice'] for r in jsonl(JEV_POLICY / f'{n}.jsonl')} for n in RUNS}
    EXTRA = {'results': 'results-extra', 'results-r2': 'results-extra-r2', 'results-r3': 'results-extra-r3', 'results-r4': 'results-extra'}
    for n, e in EXTRA.items():  # #302 수정(12/06)으로 규칙 필터를 새로 통과한 18건. r4는 추가 실행이 없어 1회차를 붙인다(3회 결과 동일)
        jev_policy[n].update({r['request_id']: r['choice'] for r in jsonl(JEV_POLICY / f'{e}.jsonl')})
    mismatch = id_mismatch()
    facts = fact_decided(docs, by_id, [rid for rid in gt if rule_pass[rid]], Ownership(json.loads(OWNERSHIP.read_text(encoding='utf-8'))))

    def count(ids) -> dict:
        c = Counter(label[i] for i in ids)
        return {'total': len(ids), 'bola': c['bola'], 'normal': c['normal'], 'pending': c['pending']}

    def funnel(steps) -> list[dict]:
        ids, out = list(gt), [{'step': 'ARTEX GET', **count(gt)}]
        for name, keep in steps:
            dropped = [i for i in ids if not keep(i)]
            ids = [i for i in ids if keep(i)]
            out.append({'step': name, **count(ids), 'dropped': count(dropped)})
        return out

    def jev_keep(run):
        return lambda i: jev_policy[run][i] != 'normal' or mismatch.get(i, False)

    llm_step = ('규칙 사실로 판정되면 LLM 생략', lambda i: facts.get(i) is None)
    scenarios = {
        'A_ml_first': [('ML', lambda i: ml[i]), ('Jev(정책 없음)', lambda i: jev_plain[i] != 'normal')],
        'B_rule_ml_jev': [('규칙 필터', lambda i: rule_pass[i]), ('ML', lambda i: ml[i])]
                         + [(f'Jev(정책)+ID 불일치 [{n}]', jev_keep(n)) for n in RUNS[:1]] + [llm_step],
        'C_rule_jev': [('규칙 필터', lambda i: rule_pass[i]), (f'Jev(정책)+ID 불일치 [{RUNS[0]}]', jev_keep(RUNS[0])), llm_step],
    }
    result = {'model_calls': 0, 'ml_offline_api_bypass': True,
              'scenarios': {name: funnel(steps) for name, steps in scenarios.items()},
              'jev_policy_runs_to_llm': {n: count([i for i in gt if rule_pass[i] and ml[i] and jev_keep(n)(i)
                                                   and facts.get(i) is None]) for n in RUNS},
              'fact_decisions': {k: count([i for i in facts if facts[i] == k]) for k in ('BOLA', '정상')}}
    if args.llm_model:
        from ap_eye.experiments.issue279_raw_vs_summary import production, session_through
        ownership = Ownership(json.loads(OWNERSHIP.read_text(encoding='utf-8')))
        sent = [i for i in gt if rule_pass[i] and ml[i] and jev_keep(RUNS[0])(i)]
        partial = args.output.with_suffix('.llm.partial.jsonl')
        done = {json.loads(x)['request_id'] for x in partial.read_text(encoding='utf-8').splitlines()} if partial.exists() else set()
        for n, rid in enumerate(sent, 1):
            if rid in done:
                continue
            run = production(session_through(docs, by_id[rid]), by_id[rid], ownership, args.endpoint, args.llm_model)
            row = {'request_id': rid, 'label': label[rid], 'facts_decision': facts.get(rid), **run}
            print(n, len(sent), rid[:8], label[rid], 'facts', facts.get(rid), '->', run['decision'], run['status'], run['seconds'], flush=True)
            with partial.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + '\n')
        rows = [json.loads(x) for x in partial.read_text(encoding='utf-8').splitlines()]
        result['llm'] = {'model': args.llm_model, 'cases': len(rows),
                         'by_label': {k: dict(Counter(r['decision'] for r in rows if r['label'] == k)) for k in ('bola', 'normal', 'pending')},
                         'facts_vs_llm': dict(Counter(f"{r['facts_decision']}->{r['decision']}" for r in rows if r['facts_decision'])),
                         'errors': dict(Counter(r['error_code'] for r in rows if r['status'] != 'ok')),
                         'seconds': round(sum(r['seconds'] for r in rows))}
        print('llm', result['llm'])
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for name, steps in result['scenarios'].items():
        print(name)
        for s in steps:
            print('  ', s['step'], {k: s[k] for k in ('total', 'bola', 'normal', 'pending')}, s.get('dropped', ''))
    print('B by Jev run:', result['jev_policy_runs_to_llm'])
    print('fact decisions:', result['fact_decisions'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
