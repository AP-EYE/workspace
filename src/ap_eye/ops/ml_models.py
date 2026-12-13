"""Named ML model storage, scoped lookup and the single active-model pointer (#175).

Models are immutable ``ops_records`` rows (kind ``ml_model``); one pointer row per scope (kind
``ml_model_active``) selects the model used for new ml_result calculations. This module never
imports operations or live_analysis (no import cycle) and imports the ML codec only when it validates.
HTTP errors are produced by operations: this module raises ``MlModelError`` with a status code.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import secrets
import unicodedata
from datetime import timezone

from psycopg.types.json import Jsonb

MODEL_KIND = 'ml_model'
POINTER_KIND = 'ml_model_active'
SEED_HISTORY_KIND = 'ml_model_seed_history'  # #327: records a seeded digest even after the model row is deleted
LOCK_ID = 41109  # distinct from the rule-revision lock (41108)
NAME_MAX = 100
DETECTORS = ('iforest', 'hbos', 'ocsvm', 'pca', 'copod', 'ecod', 'gmm', 'inne', 'kpca', 'loda', 'mcd', 'qmcd', 'rgraph', 'cblof')
METADATA_SQL = ("id, username, at, payload->>'name' AS name, payload->>'detector_name' AS detector_name, "
                "payload->'features' AS features, payload->>'api_id' AS api_id, "
                "payload->'trained_windows' AS trained_windows, payload->'threshold' AS threshold, "
                "payload->'threshold_validated' AS threshold_validated, "
                "payload->>'unit' AS unit, payload->>'feature_schema' AS feature_schema")


class MlModelError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _scope(context: dict) -> dict:
    scope = {'environment': context['environment']}
    if context['environment'] == 'test':
        scope['source_name'] = context['source_name']
    return scope


def pointer_id(context: dict) -> str:
    canonical = json.dumps(_scope(context), sort_keys=True, separators=(',', ':'))
    return 'ml-model-active:' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def scope_sql(context: dict, prefix: str = '') -> tuple[str, tuple]:
    column = prefix + 'payload'
    if context['environment'] == 'test':
        return f"{column}->>'environment'='test' AND {column}->>'source_name'=%s", (context['source_name'],)
    return f"{column}->>'environment'='observed'", ()


def validate_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise MlModelError(400, '모델 이름을 입력하세요')
    if len(name) > NAME_MAX:
        raise MlModelError(400, f'모델 이름은 {NAME_MAX}자 이하여야 합니다')
    if any(unicodedata.category(ch).startswith('C') or unicodedata.category(ch) in ('Zl', 'Zp') for ch in name):
        raise MlModelError(400, '모델 이름에 제어 문자를 쓸 수 없습니다')
    return name


def _unit(row: dict) -> str:
    """Explicit stored unit; historical rows only by exact (non-sensitive) feature contract, else 'unknown'."""
    from ap_eye.analyzers.ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_UNIT
    from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
    if isinstance(row.get('unit'), str) and row['unit']:
        return row['unit']
    features = row.get('features')
    if features == list(ESTIMATOR_FEATURES):
        return REQUEST_UNIT
    return 'window' if features == list(WINDOW_FEATURES) else 'unknown'


def _metadata(row: dict, active_id: str | None) -> dict:
    return {'unit': _unit(row), 'feature_schema': row.get('feature_schema'), 'id': row['id'], 'name': row['name'], 'detector_name': row['detector_name'],
            'features': row['features'], 'api_id': row['api_id'], 'trained_windows': row['trained_windows'],
            'threshold': row['threshold'], 'threshold_validated': row['threshold_validated'],
            'username': row['username'], 'at': row['at'].astimezone(timezone.utc).isoformat(), 'active': row['id'] == active_id}


def read_pointer(conn, context: dict) -> dict | None:
    row = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind=%s",
                       (pointer_id(context), POINTER_KIND)).fetchone()
    return row['payload'] if row else None


def _pointer_state(pointer: dict | None) -> tuple[str | None, str | None]:
    return (pointer.get('model_id'), pointer.get('revision')) if pointer else (None, None)


def list_models(conn, context: dict, limit: int, offset: int) -> dict:
    scope, params = scope_sql(context)
    rows = conn.execute(f"SELECT {METADATA_SQL} FROM ops_records WHERE kind=%s AND {scope} "
                        "ORDER BY at DESC, id DESC LIMIT %s OFFSET %s",
                        (MODEL_KIND, *params, limit + 1, offset)).fetchall()
    active_id, revision = _pointer_state(read_pointer(conn, context))
    return {'models': [_metadata(row, active_id) for row in rows[:limit]],
            'active_model_id': active_id, 'active_revision': revision,
            'next_offset': offset + limit if len(rows) > limit else None}


def model_metadata(conn, context: dict, key: str) -> dict:
    scope, params = scope_sql(context)
    row = conn.execute(f"SELECT {METADATA_SQL} FROM ops_records WHERE id=%s AND kind=%s AND {scope}",
                       (key, MODEL_KIND, *params)).fetchone()
    if not row:
        raise MlModelError(404, '없는 ML 모델입니다')
    return _metadata(row, _pointer_state(read_pointer(conn, context))[0])


def _scoped_payload(conn, context: dict, key: str) -> dict:
    scope, params = scope_sql(context)
    row = conn.execute(f"SELECT payload FROM ops_records WHERE id=%s AND kind=%s AND {scope}",
                       (key, MODEL_KIND, *params)).fetchone()
    if not row:
        raise MlModelError(404, '없는 ML 모델입니다')
    return row['payload']


def decode_upload(bundle_b64: str) -> bytes:
    """Strict base64 with an explicit size error (not a generic 422)."""
    from ap_eye.analyzers.ml_bundle import MAX_UPLOAD_BYTES
    if len(bundle_b64) > ((MAX_UPLOAD_BYTES + 2) // 3) * 4:
        raise MlModelError(400, f'모델 파일은 {MAX_UPLOAD_BYTES:,}바이트 이하여야 합니다')
    try:
        data = base64.b64decode(bundle_b64, validate=True)
    except ValueError:
        raise MlModelError(400, '모델 파일이 올바른 base64가 아닙니다') from None
    if len(data) > MAX_UPLOAD_BYTES:
        raise MlModelError(400, f'모델 파일은 {MAX_UPLOAD_BYTES:,}바이트 이하여야 합니다')
    return data


def validate_upload(name: object, detector_name: str, bundle_b64: str) -> tuple[dict, str]:
    """Size, archive, allowlist and semantic checks. Returns (payload without environment, name)."""
    name = validate_name(name)
    if detector_name not in DETECTORS:
        raise MlModelError(422, '지원하지 않는 탐지기입니다')
    data = decode_upload(bundle_b64)
    if importlib.util.find_spec('skops') is None or importlib.util.find_spec('pyod') is None:
        raise MlModelError(503, 'ML 의존성(skops, pyod)이 설치되지 않았습니다: pip install -r ap_eye/analyzers/requirements.txt')
    from ap_eye.analyzers.ml_bundle import MAX_UPLOAD_BYTES, BundleError, load_bundle_bytes
    try:
        bundle = load_bundle_bytes(data, detector_name=detector_name, max_upload_bytes=MAX_UPLOAD_BYTES)
    except BundleError as problem:
        raise MlModelError(400, f'모델 파일을 사용할 수 없습니다: {problem}') from None
    return ({'name': name, 'detector_name': bundle.detector_name, 'features': list(bundle.features),
             'api_id': bundle.api_id, 'trained_windows': bundle.trained_windows,
             'unit': bundle.unit, 'feature_schema': bundle.feature_schema,
             'threshold': float(bundle.threshold), 'threshold_validated': bundle.threshold_validated,
             'bundle_b64': bundle_b64, 'bundle_sha256': hashlib.sha256(data).hexdigest()}, name)


def insert_model(conn, context: dict, username: str, payload: dict) -> str:
    key = secrets.token_hex(16)
    conn.execute("INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,%s,%s,%s)",
                 (key, MODEL_KIND, username, Jsonb({**payload, **_scope(context)})))
    return key


def _lock(conn) -> None:
    conn.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_ID,))


def _write_pointer(conn, context: dict, username: str, model_id: str | None) -> str:
    revision = secrets.token_hex(16)
    conn.execute("INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,%s,%s,%s) "
                 "ON CONFLICT (id) DO UPDATE SET payload=EXCLUDED.payload, username=EXCLUDED.username, at=now()",
                 (pointer_id(context), POINTER_KIND, username,
                  Jsonb({'model_id': model_id, 'revision': revision, **_scope(context)})))
    return revision


def stored_bundle_bytes(payload: dict) -> bytes:
    """Decode a stored blob and confirm it still matches its recorded digest."""
    try:
        data = base64.b64decode(payload['bundle_b64'], validate=True)
    except (KeyError, TypeError, ValueError):
        raise MlModelError(409, '저장된 모델 데이터가 손상됐습니다') from None
    if hashlib.sha256(data).hexdigest() != payload.get('bundle_sha256'):
        raise MlModelError(409, '저장된 모델 데이터가 손상됐습니다')
    return data


def verify_stored(conn, context: dict, key: str) -> dict:
    """Re-validate a stored model before it may become active. Must be called in-scope."""
    from ap_eye.analyzers.ml_request_adapter import REQUEST_FEATURE_SCHEMA
    from ap_eye.analyzers.ml_request_scoring import activation_problem
    payload = _scoped_payload(conn, context, key)
    data = stored_bundle_bytes(payload)
    from ap_eye.analyzers.ml_bundle import BundleError, load_bundle_bytes
    try:
        bundle = load_bundle_bytes(data, detector_name=payload.get('detector_name'))
    except BundleError:
        raise MlModelError(409, '저장된 모델 데이터가 손상됐거나 더 이상 유효하지 않습니다') from None
    # Owner-aware production slot: only the exact /2 contract (16 estimator features). Legacy window models, /1
    # four-feature request models and owner-ablation experiment bundles must never become active.
    if activation_problem(bundle) is not None:
        raise MlModelError(400, '이 모델은 owner-aware 요청 단위 특징 계약(' + REQUEST_FEATURE_SCHEMA
                           + ')과 달라 활성화할 수 없습니다(예전 시간 구간·/1 요청 모델, 소유자 제외 실험 모델 불가)')
    return payload


def activate(conn, context: dict, username: str, key: str, expected_revision: str | None, audit) -> dict:
    """Caller wraps nothing: this opens its own transaction. ``audit`` is called inside it."""
    verify_stored(conn, context, key)  # decode + validate outside the lock; rows are immutable
    with conn.transaction():
        _lock(conn)
        _scoped_payload(conn, context, key)  # still present (a delete could have run meanwhile)
        current, revision = _pointer_state(read_pointer(conn, context))
        if revision != expected_revision:
            raise MlModelError(409, '활성 모델이 바뀌었습니다. 목록을 새로 불러온 뒤 다시 확인하세요')
        if current == key:
            return {'active_model_id': key, 'active_revision': revision, 'changed': False}
        new_revision = _write_pointer(conn, context, username, key)
        audit('ml_model.activate', key)
    return {'active_model_id': key, 'active_revision': new_revision, 'changed': True}


def use_default(conn, context: dict, username: str, expected_revision: str | None, audit) -> dict:
    with conn.transaction():
        _lock(conn)
        current, revision = _pointer_state(read_pointer(conn, context))
        if revision != expected_revision:
            raise MlModelError(409, '활성 모델이 바뀌었습니다. 목록을 새로 불러온 뒤 다시 확인하세요')
        if current is None:
            return {'active_model_id': None, 'active_revision': revision, 'changed': False}
        new_revision = _write_pointer(conn, context, username, None)
        audit('ml_model.deactivate', current)
    return {'active_model_id': None, 'active_revision': new_revision, 'changed': True}


def delete(conn, context: dict, key: str, audit) -> None:
    with conn.transaction():
        _lock(conn)
        _scoped_payload(conn, context, key)
        if _pointer_state(read_pointer(conn, context))[0] == key:
            raise MlModelError(409, '사용 중인 모델은 삭제할 수 없습니다. 다른 모델이나 기본값으로 먼저 전환하세요')
        scope, params = scope_sql(context)
        conn.execute(f"DELETE FROM ops_records WHERE id=%s AND kind=%s AND {scope}", (key, MODEL_KIND, *params))
        audit('ml_model.delete', key)


def seed_shipped_bundles(conn, context: dict, username: str, audit) -> list[str]:
    """Register this repo's shipped, serving-valid request bundles (#327 ``request_bola_multimodel_v1``)
    so an admin opens the dashboard and finds them already uploaded, instead of having to find and
    upload the ``.skops`` file by hand. NEVER activates anything -- picking which one (if any) to turn
    on stays a manual admin action. ``audit`` is the same ``(action, target) -> None`` callback the
    upload/activate/delete routes use; a seeded upload is logged under the same ``ml_model.upload``
    action so it is not invisible in the audit trail.

    Idempotent two ways: (1) a bundle already present (by digest, in scope) is never re-inserted, and
    (2) once a bundle has been seeded, its digest is recorded in a separate, never-deleted
    ``ml_model_seed_history`` row -- so if an admin deletes a seeded model, restarting with the env var
    still on does NOT silently bring it back. A deleted seed stays deleted; only a fresh hand-upload
    through the UI can reintroduce that exact bundle.

    Opt-in only (see ``server.create_app``'s ``AP_EYE_SEED_SHIPPED_ML_MODELS`` gate): this must never
    run unconditionally, or every test that builds a fresh app in the 'observed' scope (most of the
    ops test suite) would stop seeing an empty ``ml-models`` list.
    """
    import base64
    import json as _json
    from pathlib import Path

    import ap_eye.analyzers.ml_assets.request_bola_multimodel_v1 as asset
    asset_dir = Path(asset.__file__).parent
    metrics_path = asset_dir / 'metrics.json'
    if not metrics_path.exists():
        return []
    metrics = _json.loads(metrics_path.read_text(encoding='utf-8'))
    scope, params = scope_sql(context)
    present = {row['sha'] for row in conn.execute(
        f"SELECT payload->>'bundle_sha256' AS sha FROM ops_records WHERE kind=%s AND {scope}",
        (MODEL_KIND, *params)).fetchall()}
    seeded_before = {row['sha'] for row in conn.execute(
        f"SELECT payload->>'bundle_sha256' AS sha FROM ops_records WHERE kind=%s AND {scope}",
        (SEED_HISTORY_KIND, *params)).fetchall()}
    skip = present | seeded_before
    seeded = []
    for name in metrics.get('shipped', []):
        path = asset_dir / 'model' / f'{name}.skops'
        if not path.exists():
            continue
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest in skip:
            continue  # already seeded, hand-uploaded with the same bytes, or a seed an admin deleted
        fpr = metrics['detectors'].get(name, {}).get('serve_fpr')
        # "미검증": the FPR came from choosing the operating point on the development split itself
        # (see the #289 benchmark doc) -- never claim it as a validated production number.
        label = (f'request_bola_multimodel_v1 / {name} (#327, FPR 미검증 {fpr * 100:.1f}%)' if fpr is not None
                 else f'request_bola_multimodel_v1 / {name} (#327)')
        try:
            payload, _ = validate_upload(label, name, base64.b64encode(data).decode('ascii'))
        except MlModelError:
            continue  # defensive: a bad/incompatible bundle must never block app startup
        key = insert_model(conn, context, username, payload)
        conn.execute("INSERT INTO ops_records(id, kind, username, payload) VALUES (%s,%s,%s,%s)",
                     (secrets.token_hex(16), SEED_HISTORY_KIND, username, Jsonb({'bundle_sha256': digest, **_scope(context)})))
        audit('ml_model.upload', key)
        skip.add(digest)
        seeded.append(name)
    return seeded


def read_active_snapshot(conn, context: dict) -> dict | None:
    """One query for pointer + its scoped model. None: no pointer. model None: dangling pointer."""
    scope, params = scope_sql(context, 'm.')
    row = conn.execute(
        "SELECT p.payload AS pointer, m.id AS model_row_id, m.payload AS model FROM ops_records p "
        "LEFT JOIN ops_records m ON m.id = p.payload->>'model_id' AND m.kind=%s AND " + scope +
        " WHERE p.id=%s AND p.kind=%s", (MODEL_KIND, *params, pointer_id(context), POINTER_KIND)).fetchone()
    if not row:
        return None
    pointer = row['pointer'] or {}
    return {'model_id': pointer.get('model_id'), 'revision': pointer.get('revision'),
            'model': row['model'] if row['model_row_id'] else None}
