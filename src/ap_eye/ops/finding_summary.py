"""Shared, read-only finding counts for the home page and country map."""
from datetime import datetime


def is_evaluation(payload):
    result = payload.get('result') or {}
    return bool(payload.get('evaluation_only') or payload.get('gold_truth')
                or result.get('analyzer') == 'issue214-gold-replay'
                or 'gold_replay' in (result.get('signals') or {}))


def decision(job):
    if not job or job.get('state') != 'completed' or (job.get('result') or {}).get('status') != 'ok':
        return None
    return ((job['result'].get('analysis') or {}).get('decision'))


def stage2_status(job):
    if not job:
        return None
    if job.get('state') in ('pending', 'running'):
        return 'waiting'
    if job.get('state') in ('failed', 'interrupted') or (job.get('result') or {}).get('status') in ('error', 'unavailable'):
        return 'failed'
    label = decision(job)
    return label if label in ('BOLA', '보류', '정상') else None


def stage2_totals(jobs):
    totals = {'BOLA': 0, '보류': 0, '정상': 0, 'failed': 0, 'waiting': 0}
    for job in jobs:
        status = stage2_status(job)
        if status:
            totals[status] += 1
    return totals


def _time(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError):
        return 0


def select_traffic(analyses, jobs):
    """One latest valid judgment per source/request, never collapse distinct requests."""
    chosen = {}
    evaluations = duplicates = 0
    for row in analyses:
        p = row['payload']
        if is_evaluation(p):
            evaluations += 1
        rid = p.get('anchor_request_id')
        key = ('request', p.get('environment'), p.get('source_id') or p.get('batch_id'), rid) if rid else ('analysis', row['id'])
        job = jobs.get(row['id']) or {}
        rank = (decision(job) is not None, _time(job.get('saved_at') or row.get('at')), row['id'])
        if key in chosen:
            duplicates += 1
        if key not in chosen or rank > chosen[key][0]:
            chosen[key] = (rank, row, job)
    return [(r, j) for _, r, j in chosen.values()], evaluations, duplicates


def summarize(analyses, jobs, scans=()):
    selected, evaluations, duplicates = select_traffic(analyses, jobs)
    automatic = [row['payload'] for row, _ in selected if row['payload'].get('origin') == 'auto_window']
    normal = sum(decision(job) == '정상' for _, job in selected)
    evaluation_normal = sum(decision(job) == '정상' and is_evaluation(row['payload']) for row, job in selected)
    items = []
    for row, job in selected:
        if decision(job) != 'BOLA':
            continue
        p = row['payload']
        countries = [c for c, n in ((p.get('geo') or {}).get('countries') or {}).items()
                     if isinstance(c, str) and len(c) == 2 and type(n) is int and n > 0]
        items.append({'source': 'traffic', 'analysis_id': row['id'], 'request_id': p.get('anchor_request_id'),
                      'countries': countries, 'evaluation': is_evaluation(p), 'href': '/traffic?analysis=' + row['id']})
    unknown_traffic = sum(not i['countries'] for i in items)
    seen_scans = set()
    for row in scans:
        p = row['payload']
        if is_evaluation(p):
            evaluations += 1
        for index, finding in enumerate((p.get('result') or {}).get('findings') or []):
            if finding.get('verdict') == '정상':
                normal += 1
                evaluation_normal += int(is_evaluation(p))
            if finding.get('verdict') != 'BOLA':
                continue
            rid = finding.get('gateway_request_id') or finding.get('request_id')
            # Only an explicit shared gateway request ID establishes a cross-path duplicate.
            if rid and any(i['request_id'] == rid for i in items):
                duplicates += 1
                continue
            key = (row['id'], index)
            if key not in seen_scans:
                seen_scans.add(key)
                items.append({'source': 'scan', 'request_id': rid, 'countries': [], 'evaluation': is_evaluation(p), 'href': '/scan'})
    unknown = sum(not i['countries'] for i in items)
    return {'total_bola': len(items), 'traffic_bola': sum(i['source'] == 'traffic' for i in items),
            'scan_bola': sum(i['source'] == 'scan' for i in items), 'unknown_country_bola': unknown,
            'known_country_bola': len(items) - unknown, 'unknown_traffic_bola': unknown_traffic, 'excluded_evaluation': 0,
            'evaluation_records': evaluations, 'evaluation_bola': sum(i['evaluation'] for i in items),
            'current_bola': sum(not i['evaluation'] for i in items),
            'total_normal': normal, 'evaluation_normal': evaluation_normal,
            'automatic': len(automatic), 'alerts': sum((p.get('result') or {}).get('alert') is True for p in automatic),
            'duplicates_removed': duplicates, 'scope': 'latest_visible_analyses_and_scans',
            'selected_analysis_ids': [row['id'] for row, _ in selected], 'items': items}
