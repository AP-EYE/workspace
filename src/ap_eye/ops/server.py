"""운영 화면(#80) 서버(FastAPI). 합성 데모 대시보드(ap_eye.dashboard)와 별개로, 로그인한 사용자에게 실제 저장소를 보여준다.

경로마다 필요한 역할을 require(역할)로 적고 서버가 요청마다 확인한다. 화면에서 메뉴를 숨기는 것만으로 막지 않는다.
FastAPI + uvicorn 위에 정적 HTML·바닐라 JS를 얹었다.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import threading
import time
import os
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn
from psycopg.conninfo import conninfo_to_dict
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from ap_eye.inventory.store import annotate_api, connect, list_apis, list_changes, GONE_AFTER_DAYS

from . import auth
from .operations import mount

WEB = Path(__file__).resolve().parent / "web"
LOGO = Path(__file__).resolve().parent.parent / "dashboard" / "web" / "logo.png"
COOKIE = "ap_eye_session"
PAGES = ("/", "/inventory", "/traffic", "/scan", "/analyzers", "/analyzers/backups", "/analyzers/ml-models",
         "/analyzers/ownership", "/audit")
ML_UPLOAD_GATE = 9_000_000  # base64 of MAX_UPLOAD_BYTES (6 MB) is 8 MB; only the ML upload route may exceed 3 MB
ASSETS = {"/app.css": WEB / "app.css", "/app.js": WEB / "app.js", "/login.js": WEB / "login.js", "/logo.png": LOGO}
ASSETS["/operations.js"] = WEB / "operations.js"
ASSETS["/map.js"] = WEB / "map.js"
ASSETS["/world-50m.json"] = WEB / "world-50m.json"  # built by scripts/build_world_map.py
ASSETS.update({f"/vendor/{file.name}": file for file in (WEB / "vendor").glob("*.js")})  # d3-array 3.2.4, d3-geo 3.1.1 (ISC)
# flag-icons 7.6.0 4x3 SVGs (MIT, web/flags/LICENSE); fixed file list, no path parameter
ASSETS.update({f"/flags/{file.name}": file for file in (WEB / "flags").glob("*.svg")})
ASSETS['/environment.js'] = WEB / 'environment.js'
ASSETS["/fonts/NotoSansKRVariable.woff2"] = WEB / "fonts" / "NotoSansKRVariable.woff2"
# 로그인 실패 제한: 같은 계정으로 15분 안에 5번 틀리면 15분 동안 막는다
FAIL_LIMIT, FAIL_WINDOW = 5, 15 * 60
STAGE2_GATE_POLL_SECONDS = 0.1


def _run_stage2_after_gate(run_worker, dsn, stopped, gate: Path | None, **kwargs) -> None:
    """Keep durable jobs pending until the service launcher's model warm-up succeeds."""
    while gate is not None and not gate.is_file():
        if stopped.wait(STAGE2_GATE_POLL_SECONDS):
            return
    run_worker(dsn, stopped, **kwargs)


class Login(BaseModel):
    username: str = ""
    password: str = ""


class Annotation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    api_id: str = Field(min_length=1, max_length=2048)
    owner: str = Field(default="", max_length=200)
    criticality: str = Field(default="", max_length=20)
    sensitive_data: list[str] = Field(default_factory=list, max_length=30)


def summary(conn) -> dict:
    apis = list_apis(conn)
    counts = {status: sum(api["status"] == status for api in apis) for status in ("spec_only", "traffic_only", "both")}
    seen = [api["last_seen"] for api in apis if api["last_seen"]]
    return {"apis": len(apis), **counts, "last_seen": max(seen) if seen else None}


def inventory_review(apis: list[dict], *, after_days: float, now: datetime | None = None) -> list[dict]:
    """Read-only review hints. Missing observations never establish a zombie API."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=after_days)
    rows = []
    for api in apis:
        flags = ['shadow'] if api['status'] == 'traffic_only' else []
        if not api['last_seen']:
            flags.append('unobserved')
        elif datetime.fromisoformat(api['last_seen'].replace('Z', '+00:00')) < cutoff:
            flags.append('stale')
        rows.append({**api, 'review_flags': flags})
    return rows


def create_app(dsn: str, *, test_source: str | None = None, stage2_backend=None) -> FastAPI:
    if test_source is not None and (not isinstance(test_source, str) or not test_source.strip()):
        raise ValueError('A test source must have a non-empty name')
    if test_source is not None and not conninfo_to_dict(dsn).get('dbname', '').endswith('_test'):
        raise ValueError('Test sources require a separate database ending in _test')
    review_days = float(os.environ.get('AP_EYE_GONE_AFTER_DAYS', GONE_AFTER_DAYS))
    if not math.isfinite(review_days) or review_days <= 0:
        raise ValueError('AP_EYE_GONE_AFTER_DAYS must be a positive finite number')
    enabled = os.environ.get('AP_EYE_AUTO_INGEST') == '1'
    gateway_log = Path(os.environ['AP_EYE_GATEWAY_LOG']).resolve() if enabled and os.environ.get('AP_EYE_GATEWAY_LOG') else None
    source_id = os.environ.get('AP_EYE_TRAFFIC_SOURCE', '').strip() if enabled else ''
    demo_log = (Path(__file__).resolve().parents[2] / '.runtime/gateway/access.log').resolve()
    is_demo_log = gateway_log is not None and (
        gateway_log == demo_log or gateway_log.as_posix().endswith('/.runtime/gateway/access.log'))
    if enabled and (gateway_log is None or not source_id or (not test_source and is_demo_log)):
        raise ValueError('Automatic ingestion requires a configured real gateway log and stable source ID')
    gate_value = os.environ.get('AP_EYE_STAGE2_WORKER_GATE', '').strip()
    stage2_gate = Path(gate_value) if gate_value else None
    if stage2_gate is not None and not stage2_gate.is_absolute():
        raise ValueError('AP_EYE_STAGE2_WORKER_GATE must be an absolute path')

    @asynccontextmanager
    async def lifespan(_app):
        with connect(dsn) as conn:
            auth.ensure_schema(conn)
            _app.state.active_ownership.publish(conn)  # #288: the gateway starts from the version in use
            if test_source is None and os.environ.get('AP_EYE_SEED_SHIPPED_ML_MODELS') == '1':
                # Opt-in only (#327): never touch the model list unless an operator explicitly asks,
                # so every existing test building a fresh 'observed'-scope app still sees an empty list.
                from . import ml_models
                ml_models.seed_shipped_bundles(
                    conn, {'environment': 'observed'}, 'system',
                    lambda action, target: auth.audit(conn, 'system', action, 'ok', target))
        _app.state.artex_runs.recover()
        stopped = threading.Event()
        from .stage2_jobs import run_worker as run_stage2_worker
        stage2_worker = threading.Thread(target=_run_stage2_after_gate,
                                        args=(run_stage2_worker, dsn, stopped, stage2_gate),
                                        kwargs={'environment': 'test' if test_source else 'observed',
                                                'backend': stage2_backend, 'progress': _app.state.progress,
                                                'ownership': _app.state.active_ownership},
                                        name='ap-eye-stage2', daemon=True)
        stage2_worker.start()
        worker = None
        if enabled:
            from .auto_ingest import run_worker
            worker = threading.Thread(target=run_worker,
                                      args=(dsn, gateway_log, source_id, stopped),
                                      kwargs={'test_source': test_source, 'ownership': _app.state.active_ownership,
                                              'progress': _app.state.progress},
                                      name='ap-eye-gateway-ingest', daemon=True)
            worker.start()
        try:
            yield
        finally:
            stopped.set()
            stage2_worker.join(timeout=10)
            _app.state.artex_runs.close()
            _app.state.clear_query_plans()
            if worker is not None:
                worker.join(timeout=10)

    # 자동 문서(/docs, /openapi.json)는 로그인 없이 API 목록을 보여주므로 끈다
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    from .artex_runs import RunManager
    app.state.artex_runs = RunManager(dsn)
    environment = {'kind': 'test' if test_source else 'observed', 'source': test_source}
    cookie_name = 'ap_eye_test_session' if test_source else COOKIE
    failures: dict[str, list[float]] = {}
    lock = threading.Lock()

    def locked_out(username: str) -> bool:
        now = time.monotonic()
        with lock:
            recent = [t for t in failures.get(username, []) if now - t < FAIL_WINDOW]
            failures[username] = recent
            return len(recent) >= FAIL_LIMIT

    def record_failure(username: str) -> None:
        with lock:
            failures.setdefault(username, []).append(time.monotonic())

    def db(request: Request):
        # Startup has initialized the schema. Repeating ALTER TABLE for a progress
        # read would block authorization until the ingestion transaction ends.
        with connect(dsn, initialize=request.url.path != '/api/traffic/progress') as conn:
            yield conn

    def current_user(request: Request, conn=Depends(db)) -> dict | None:
        return auth.session_user(conn, request.cookies.get(cookie_name))

    def require(role: str):
        def check(request: Request, user=Depends(current_user), conn=Depends(db)) -> dict:
            if not user:
                raise HTTPException(401, "로그인이 필요합니다")
            if not auth.allowed(user, role):
                auth.audit(conn, user["username"], "access", "denied", request.url.path, {"required": role})
                raise HTTPException(403, "권한이 없습니다")
            return user
        return check

    @app.middleware("http")
    async def secure_headers(request: Request, call_next):
        if request.method == "POST":
            total = 0
            # The ML model upload carries a base64 skops archive (up to MAX_UPLOAD_BYTES raw, ~4/3 larger encoded).
            limit = ML_UPLOAD_GATE if request.url.path == "/api/analyzers/ml-models" else 3_000_000
            chunks = []
            async for chunk in request.stream():
                total += len(chunk)
                if total > limit:
                    return JSONResponse({"error": f"요청은 {limit // 1_000_000}MB 이하여야 합니다"}, status_code=413)
                chunks.append(chunk)
            # BaseHTTPMiddleware replays the cached body to FastAPI after this bounded read.
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException):
        message = "없는 경로입니다" if error.status_code == 404 else error.detail
        return JSONResponse({"error": message}, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def bad_request(_request: Request, _error: RequestValidationError):
        # 기본 응답은 보낸 값(비밀번호 포함)을 그대로 돌려주므로 쓰지 않는다
        return JSONResponse({"error": "요청 형식이 올바르지 않습니다 (JSON만 받습니다)"}, status_code=422)

    def asset_response(file: Path):
        def send_asset():
            return FileResponse(file)
        return send_asset

    for url, file in ASSETS.items():
        app.add_api_route(url, asset_response(file), methods=["GET"], include_in_schema=False)

    @app.get("/login")
    def login_page():
        return FileResponse(WEB / "login.html")

    @app.get('/api/environment')
    def get_environment():
        return environment

    def page(user=Depends(current_user)):
        return FileResponse(WEB / "index.html") if user else RedirectResponse("/login", status_code=302)

    for url in PAGES:
        app.add_api_route(url, page, methods=["GET"])

    @app.get("/api/me")
    def me(user=Depends(require("viewer"))):
        return user

    @app.get("/api/summary")
    def get_summary(_user=Depends(require("viewer")), conn=Depends(db)):
        return summary(conn)

    @app.get("/api/audit")
    def get_audit(_user=Depends(require("admin")), conn=Depends(db)):
        return auth.list_audit(conn)

    @app.get("/api/inventory")
    def get_inventory(_user=Depends(require("viewer")), conn=Depends(db)):
        return {"apis": inventory_review(list_apis(conn), after_days=review_days),
                "changes": list_changes(conn)[-50:][::-1],
                "review_policy": {"stale_after_days": review_days, "meaning": "review candidates, not confirmed vulnerabilities"}}

    @app.post("/api/inventory/annotate")
    def annotate(body: Annotation, user=Depends(require("analyst")), conn=Depends(db)):
        try:
            row = annotate_api(conn, body.api_id, owner=body.owner,
                               criticality=body.criticality, sensitive_data=body.sensitive_data)
        except ValueError:
            raise HTTPException(400, "중요도 값이 올바르지 않습니다") from None
        if row is None:
            raise HTTPException(404, "없는 API입니다")
        auth.audit(conn, user["username"], "inventory.annotate", "ok", body.api_id,
                   {key: row[key] for key in ("owner", "criticality", "sensitive_data")})
        return row

    @app.post("/api/login")
    def do_login(body: Login, response: Response, conn=Depends(db)):
        # JSON 본문만 받는다(다른 형식은 422). 다른 사이트가 브라우저로 JSON을 보내려면 CORS 사전 요청이 필요하고 이 서버는 답하지 않는다
        if locked_out(body.username):
            auth.audit(conn, body.username, "login", "locked")
            raise HTTPException(429, "로그인 시도가 너무 많습니다. 15분 뒤에 다시 시도하세요")
        user = auth.authenticate(conn, body.username, body.password)
        if not user:
            record_failure(body.username)
            auth.audit(conn, body.username or None, "login", "failed")
            raise HTTPException(401, "아이디 또는 비밀번호가 맞지 않습니다")
        token = auth.create_session(conn, user["username"])
        auth.audit(conn, user["username"], "login", "ok")
        response.set_cookie(cookie_name, token, max_age=auth.SESSION_HOURS * 3600, path="/", httponly=True, samesite="strict")
        return user

    @app.post("/api/logout")
    def do_logout(request: Request, response: Response, conn=Depends(db)):
        token = request.cookies.get(cookie_name)
        user = auth.session_user(conn, token)
        auth.end_session(conn, token)
        if user:
            auth.audit(conn, user["username"], "logout", "ok")
        response.delete_cookie(cookie_name, path="/", httponly=True, samesite="strict")
        return {"ok": True}

    mount(app, db, require, test_source=test_source)
    return app


def serve(dsn: str, port: int = 52180, *, host: str = "127.0.0.1", test_source: str | None = None) -> None:
    if test_source is not None and conninfo_to_dict(dsn).get('dbname') == 'ap_eye_test':
        raise ValueError('The shared unit-test database cannot host a persistent fixture')
    app = create_app(dsn, test_source=test_source)
    with connect(dsn) as conn:  # 표가 없으면 만든다
        auth.ensure_schema(conn)
        # This app runs one uvicorn worker. A previous process cannot still own these runs.
        interrupted = conn.execute("UPDATE ops_records SET payload=payload || '{\"status\":\"failed\",\"error\":\"서버가 재시작되어 완료를 확인하지 못했습니다\"}'::jsonb WHERE kind='scan' AND payload->>'status'='running' AND COALESCE(payload->>'engine','configured') <> 'artex' RETURNING id, username")
        for row in interrupted:
            auth.audit(conn, row['username'], 'scan.interrupted', 'failed', row['id'])
    print(f"AP-EYE ops: http://{host}:{port}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")
