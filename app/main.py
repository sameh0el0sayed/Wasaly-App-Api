import asyncio
import logging
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import settings
from .constants import AccountStatus, Role
from .database import Base, SessionLocal, engine
from .i18n import localize_detail, parse_accept_language
from .models import User, utcnow
from .routers import (
    account_deletion,
    activity,
    admin,
    airports,
    announcements,
    app_errors,
    auth,
    banners,
    chat,
    command_link,
    connect,
    connect_deliveries,
    control,
    control_drivers,
    corporate,
    corrections,
    driver,
    emergency_login,
    faults_ux,
    finance,
    fx,
    merchant_api,
    merchant_leads,
    ops,
    orders,
    payments,
    phoenix360,
    phoenix_id,
    places,
    portal,
    premium,
    profile,
    promo,
    promos,
    public_profile,
    ratings,
    refunds,
    sanad_import,
    services_v30,
    stream,
    stress_tests,
    subscriptions,
    ux,
    v11,
    v14,
    v15,
    v16,
    v20,
    v21,
    v24,
    v27,
    v28,
    vip,
    vip_customer,
)
from .routers import live_order as live_order_router
from .routers import traffic as traffic_router
from .security import hash_password, normalize_phone
from .services.activity import sweep as activity_sweep
from .services.dispatch import enforce_driver_documents, expire_offers_and_orders
from .services.subscriptions import sweep as subscriptions_sweep

log = logging.getLogger("app")


def run_migrations() -> None:
    """`alembic upgrade head` (runs in a thread because alembic/env.py starts its own event loop)."""
    from alembic.config import Config

    from alembic import command
    command.upgrade(Config(str(Path(__file__).resolve().parent.parent / "alembic.ini")), "head")


async def bootstrap() -> None:
    """Schema (Alembic in production, create_all for dev/tests) and the first super admin."""
    # Database migrations are managed explicitly during deployment.
    # Do not run Alembic automatically against an existing production database.
    if settings.app_env != "production":
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    from .seed import assert_safe_environment, seed_demo
    from .services.files import ensure_storage
    assert_safe_environment()
    await ensure_storage()
    async with SessionLocal() as db:
        phone = normalize_phone(settings.first_admin_phone)
        if not (await db.execute(select(User.id).where(User.phone == phone))).first():
            db.add(User(full_name=settings.first_admin_name, phone=phone, role=Role.SUPER_ADMIN,
                        password_hash=hash_password(settings.first_admin_password),
                        account_status=AccountStatus.APPROVED, approved_at=utcnow(),
                        must_change_password=settings.first_admin_must_change_password))
            await db.commit()
            log.warning("First super admin created: %s", phone)
        await seed_demo(db)


def _night_window() -> bool:
    """02:00-05:00 Asia/Bahrain: heavy batch jobs (fraud scan, analytics cleanup, monthly statements) run only then."""
    from zoneinfo import ZoneInfo
    return 2 <= utcnow().astimezone(ZoneInfo(settings.timezone)).hour < 5


async def background_loop() -> None:
    """Idles 30 s; wakes exactly at the nearest offer / counter-offer expiry (services.wakeup) so 10 s offers stay exact."""
    from .services import wakeup
    from .services.dispatch import next_deadline
    last_warn = last_docs = 0.0
    while True:
        deadline = None
        from .services import modes as _modes
        from .services import pid_guard as _pid
        if await _modes.emergency() or _pid.down():  # emergency / Phoenix ID down (C-20261214-16): no data-mutating background work
            await asyncio.sleep(10)
            continue
        try:
            async with SessionLocal() as db:
                await expire_offers_and_orders(db)
                warn = time.time() - last_warn > 3600
                if warn or time.time() - last_docs > 300:  # expired documents -> offline every 5 min; expiry warnings hourly
                    await enforce_driver_documents(db, warn=warn)
                    last_docs = time.time()
                if warn:  # hourly; each job below runs once a day / month by its own key
                    from .services.license import daily_job
                    await daily_job(db)
                    from .routers.premium import sweep as premium_sweep
                    await premium_sweep(db)
                    from .routers.vip_customer import sweep as vipc_sweep
                    await vipc_sweep(db)
                    if _night_window():
                        from .routers.v14 import cleanup_events
                        await cleanup_events(db)
                        from .routers.v20 import monthly_job
                        await monthly_job(db)
                        from .services.fraud import scan as fraud_scan
                        await fraud_scan(db)
                        from .services import retention
                        await retention.run(db)
                        from .routers.ux import cleanup as ux_cleanup
                        from .routers.ux import daily_send as ux_daily_send
                        await ux_daily_send(db)  # C-20261211-29: 20-user UX sample of yesterday
                        await ux_cleanup(db)
                    await subscriptions_sweep(db)
                await activity_sweep(db)
                await db.commit()
                if warn:
                    last_warn = time.time()
                deadline = await next_deadline(db)
        except Exception:  # noqa
            log.exception("background loop error")
        await wakeup.dispatch.sleep(deadline)


async def _wait_for_db() -> None:
    """C-20261213-20: after a server reboot the DB may come up after the API; retry every 3 s for up to 2 min instead of exiting."""
    from sqlalchemy import text

    from .database import engine
    for i in range(40):
        try:
            async with engine.connect() as c:
                await c.execute(text("SELECT 1"))
            return
        except Exception:  # noqa: BLE001
            log.warning("database not ready (try %s/40), retrying in 3 s", i + 1)
            await asyncio.sleep(3)
    raise RuntimeError("database not reachable after 2 minutes")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _wait_for_db()
    await bootstrap()
    from .services import command as _command
    _command.install_ring()
    _command.register_handlers()
    from .routers.v14 import seed_translations
    await seed_translations()
    from .services.catalog import seed_catalog
    try:
        await seed_catalog()
    except Exception:  # noqa: BLE001 - tables may not exist yet during a first migration
        log.exception("catalog seed skipped")
    try:  # C-20261208-13: every store gets its slug (cheap; only merchants without one)
        from .database import SessionLocal
        from .services.store_slug import backfill
        async with SessionLocal() as _db:
            await backfill(_db)
    except Exception:  # noqa: BLE001
        log.exception("store slug backfill skipped")
    from .services.modes import expiry_loop, install_trial_flags
    install_trial_flags()  # every worker flags trial orders (C-20261211-13)
    from .services import pid_guard
    tasks = [pid_guard.start()]  # C-20261214-16: in every API process (the fail-closed middleware reads its state)
    if settings.run_background_tasks:
        log.info("Background tasks enabled; AI review interval_seconds=%s", settings.ai_review_interval_seconds)
        tasks.append(asyncio.create_task(background_loop()))
        tasks.append(asyncio.create_task(expiry_loop()))
        from .services.ai_review import review_loop
        tasks.append(asyncio.create_task(review_loop()))
        from .services.merchant import webhook_loop
        tasks.append(asyncio.create_task(webhook_loop()))
        from .services.ops_manager import ops_loop
        tasks.append(asyncio.create_task(ops_loop()))
        tasks.append(asyncio.create_task(_command.watch_loop()))
        from .services.raas import raas_loop
        tasks.append(asyncio.create_task(raas_loop()))  # results plan totals to PCC every 15 min
    else:
        log.warning("Background tasks disabled; AI review worker will not start")
    from .services import map_matching
    await map_matching.start()  # no-op unless MAP_MATCHING_ENABLED=true
    yield
    pid_guard.stop()  # no watcher restart during shutdown
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
    from .services import cache, map_matching
    await map_matching.stop()
    await cache.close()


def _version() -> str:
    """Written by the deploy job as 1.6.<commit count>: grows by one with every push to master."""
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip() or "1.6.0"
    except OSError:
        return "1.6.0"


APP_VERSION = _version()
app = FastAPI(title="Bahrain Transport & Delivery API", version=APP_VERSION, lifespan=lifespan, root_path=settings.root_path,
              description="Backend for customer app, driver app and admin dashboard. New registrations use WhatsApp reverse-OTP; the backend does not send OTP messages. Driver LIVE mode shares location only with consent. "
                          "All prices, times and permissions are enforced server-side.")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    """Same body as FastAPI's default, with message/note translated when the app sends Accept-Language: en."""
    det = localize_detail(exc.detail, "en")  # API errors are always English; clients translate by code
    from .services import frozen
    page = frozen.wants_page(request.method, request.headers.get("accept", ""))
    if page and exc.status_code < 500:  # C-20261218-01: a browser page never gets JSON
        return frozen.error_page(exc.status_code)
    body: dict = {"detail": det, "status": exc.status_code}
    if isinstance(det, dict):
        body["code"] = det.get("code")
        if det.get("message"):
            body["message"] = det["message"]
    from .services import error_bank
    if error_bank.is_fault(request.url.path, exc.status_code, body.get("code")):  # C-20261216-06: faults carry only the bank number
        entry = await error_bank.report(body["code"], f"{request.method} {request.url.path}: {str(det)[:300]}")
        log.warning("fault %s error_no=%s %s %s", body["code"], entry.get("error_no"), request.method, request.url.path)
        body = error_bank.public_body(body["code"], exc.status_code, entry)
    if page:
        return frozen.error_page(exc.status_code, body.get("error_no"))
    return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(Exception)
async def fault_handler(request: Request, exc: Exception):
    """A fault the user did not cause (C-20261216-06): reported to the PCC errors bank; the user sees only its number."""
    from .services import error_bank
    code = error_bank.classify(exc)
    entry = await error_bank.report(code, f"{request.method} {request.url.path}: {type(exc).__name__}: {str(exc)[:300]}")
    log.error("fault %s error_no=%s %s %s", code, entry.get("error_no"), request.method, request.url.path, exc_info=exc)
    from .services import frozen
    if frozen.wants_page(request.method, request.headers.get("accept", "")):
        return frozen.error_page(500, entry.get("error_no"))
    return JSONResponse(error_bank.public_body(code, 500, entry), status_code=500)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    errs = [{"field": ".".join(str(x) for x in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": {"code": "VALIDATION_ERROR", "message": "Validation failed", "errors": errs}, "code": "VALIDATION_ERROR", "status": 422, "message": "Validation failed"})


@app.get("/health", tags=["system"])
async def health():
    from .services import cache, pid_guard
    pid_guard.ensure_running()
    return {"status": "ok", "version": APP_VERSION, "server_time": utcnow().isoformat(), "redis": await cache.ping(),
            "phoenix_id": pid_guard.status()["phoenix_id"]}


_REQ = {"total": 0, "errors_5xx": 0, "slow_over_1s": 0, "latency_ms_sum": 0}  # in-process counters (reset on restart)


@app.get("/health/details", tags=["system"])
async def health_details():
    """Operational snapshot for monitoring/alerts: DB + Redis + OSRM latency, map-matching queue, request counters. No personal data."""
    from sqlalchemy import text

    from .database import SessionLocal
    from .services import cache, map_matching, osrm, pid_guard
    g = pid_guard.STATE
    out: dict = {"status": "ok", "server_time": utcnow().isoformat(), "requests": {**_REQ},
                 "phoenix_id": {**pid_guard.status(), "fails_in_a_row": g["fails"], "last_error": g["last_error"], "watch_restarts": g["restarts"]}}
    t0 = time.time()
    try:
        async with SessionLocal() as s:
            await s.execute(text("SELECT 1"))
        out["db_ms"] = round((time.time() - t0) * 1000, 1)
    except Exception:  # noqa: BLE001
        out["status"], out["db_ms"] = "degraded", None
    t0 = time.time()
    out["redis"] = await cache.ping()
    out["redis_ms"] = round((time.time() - t0) * 1000, 1)
    if settings.map_matching_enabled:
        t0 = time.time()
        ok = await osrm.OsrmClient(timeout=2).health()
        out["osrm"] = {"ok": ok, "ms": round((time.time() - t0) * 1000, 1), "queue": map_matching.queue_stats()}
        if not ok:
            out["status"] = "degraded"  # the API stays usable: raw GPS fallback
    return out


_MAINT_OPEN = ("/control/v1", "/health", "/api/admin", "/api/v1/admin", "/api/auth", "/auth/phoenix-id", "/api/app-config", "/api/app/translations", "/app/translations", "/docs", "/openapi.json", "/api/payments/tap")  # dictionary: the app must render its maintenance screen and admin login


async def _maintenance_state() -> tuple[bool, str]:
    from .services import command, settings_service
    if time.time() - command.maint["at"] > 5:
        try:
            async with SessionLocal() as s:
                cfg = await settings_service.get_all(s)
            command.maint.update(at=time.time(), on=cfg["maintenance_mode"] == "true" or cfg.get("system_mode") == "maintenance",
                                 msg=cfg["maintenance_message"], until=cfg.get("system_mode_until") or None)
        except Exception:  # noqa: BLE001 - never block traffic because the flag could not be read
            command.maint["at"] = time.time()
    return command.maint["on"], command.maint["msg"]


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """Correlation id on every response (X-Request-ID); no bodies, tokens or coordinates are logged.
    Also: maintenance mode (503 for customer traffic; control, health and admin keep working) and error.unhandled events for PCC."""
    import uuid

    from .services import command
    from .services.sessions import request_device
    h = request.headers
    request_device.set({"device_id": (h.get("x-device-id") or "").strip()[:64], "model": (h.get("x-device-model") or "")[:60],
                        "os": (h.get("x-os") or h.get("x-device-os") or "")[:40], "app_version": (h.get("x-app-version") or "")[:20]})
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    t0 = time.time()
    path = request.url.path
    from .services import modes
    mode, mmsg = await modes.current()
    refused = modes.verdict(mode, request.method, path, mmsg, parse_accept_language(request.headers.get("accept-language")) or "ar")
    if refused is not None:
        return refused
    if not any(x in path for x in _MAINT_OPEN) and request.method != "OPTIONS":
        on, msg = await _maintenance_state()
        from .services import frozen
        if on:  # C-20261218-01: 503 MAINTENANCE with back_at; browser pages get the frozen screen
            return await frozen.response(request.headers.get("accept", ""), command.maint.get("until"))
        frozen.watch(False)
    try:
        response = await call_next(request)
    except Exception as e:  # noqa: BLE001
        tb = traceback.format_exc()
        log.error("unhandled %s %s: %s\n%s", request.method, path, type(e).__name__, tb[-1200:])
        command.emit_error(type(e).__name__, path, tb)
        raise
    response.headers["X-Request-ID"] = rid
    ms = round((time.time() - t0) * 1000)
    _REQ["total"] += 1
    _REQ["latency_ms_sum"] += ms
    _REQ["errors_5xx"] += response.status_code >= 500
    _REQ["slow_over_1s"] += ms > 1000
    if response.status_code in (500, 502, 504) and not path.startswith("/control/v1"):
        command.emit_error(f"HTTP{response.status_code}", path, f"{request.method} {path} -> {response.status_code}")
    if ms > 1000 or response.status_code >= 500:
        log.warning("slow/error request id=%s %s %s -> %s in %d ms", rid, request.method, request.url.path, response.status_code, ms)
    return response


from .services import live_order as _live_order  # noqa: E402

_live_order.register_handlers()

for r in (auth.router, fx.router, auth.whatsapp_webhook_router, app_errors.router, app_errors.admin_router, faults_ux.router, announcements.router, profile.router, corrections.router, chat.router, orders.router, driver.router, payments.webhook_router, payments.router,
          payments.admin_router, subscriptions.router, subscriptions.admin_router, subscriptions.driver_router,
          airports.router, promo.router, stream.router, banners.router, places.router, account_deletion.router, account_deletion.admin_router, activity.router, activity.admin_router, ratings.router, v11.router, v11.admin_router, v11.public_router, v14.router, v14.admin_router, v15.router, v15.admin_router, v16.router, v20.admin_router, v21.admin_router, v24.admin_router, v27.admin_router, v28.router, merchant_api.router, merchant_api.admin_router, merchant_leads.router, merchant_leads.admin_router, phoenix360.router, phoenix360.public_router, promos.router, emergency_login.router, emergency_login.page_router, vip_customer.router, ux.router, public_profile.router, phoenix360.control_router, premium.router, premium.control_router, refunds.control_router, vip.router, vip.admin_router, sanad_import.router, connect.router, stress_tests.router, services_v30.router, services_v30.admin_router, corporate.router, corporate.admin_router, ops.admin_router, finance.admin_router, portal.router, portal.admin_router, command_link.router, connect_deliveries.router, connect_deliveries.admin_router, control.router, control_drivers.router, phoenix_id.router, live_order_router.router, traffic_router.router, admin.router):
    app.include_router(r)

from .services.api_prefix import ApiPrefixMiddleware  # noqa: E402
from .services.pid_guard import PhoenixIdGuardMiddleware  # noqa: E402

app.add_middleware(PhoenixIdGuardMiddleware)  # C-20261214-16 fail closed; inside ApiPrefix so it sees the canonical path
app.add_middleware(ApiPrefixMiddleware, router=app.router)  # C-20261209-38: routes with and without /api
