"""System modes pushed by PCC (PUT /control/v1/mode). Stored in the database (app_settings.system_mode) so they survive restarts,
redeploys and replicas; every request reads them through a 5 s cache.

  normal | stopped | maintenance | payments_frozen | emergency | trial
Every mode may carry an end date (app_settings.system_mode_until, ISO UTC); expiry_loop() puts the system back to normal by
itself when it passes (also after a restart, even with PCC unreachable) and emits mode.expired (C-20261211-13).
Trial: everything works, records created meanwhile are flagged is_test, and no real money moves (MONEY_PATHS answer 423).
Money paths (MONEY_PATHS) answer 423 PAYMENTS_FROZEN in payments_frozen and emergency. In emergency every other write answers
503 EMERGENCY_READ_ONLY, end-user tokens are revoked, end-user sign-in is refused and background jobs are paused.
Keep MONEY_PATHS complete: tests/test_modes.py walks every route and fails when a money-looking write is not covered.
"""
import re
import time
from datetime import UTC

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from ..constants import Role
from ..database import SessionLocal

MODES = ("normal", "stopped", "maintenance", "payments_frozen", "emergency", "trial")
ALIASES = {"disabled": "stopped", "stop": "stopped", "off": "stopped", "payments_off": "payments_frozen", "freeze": "payments_frozen",
           "frozen": "payments_frozen", "lockdown": "emergency", "kill": "emergency"}
_C: dict = {"at": 0.0, "mode": "normal", "msg": ""}


def normalize(raw) -> str | None:
    m = str(raw or "").strip().lower().replace("-", "_")
    m = ALIASES.get(m, m)
    return m if m in MODES else None


async def current() -> tuple[str, str]:
    """(mode, message); cached 5 s, keeps the last known value when the database cannot be read."""
    if time.time() - _C["at"] > 5:
        try:
            from . import settings_service
            async with SessionLocal() as db:
                s = await settings_service.get_all(db)
            _C.update(mode=normalize(s.get("system_mode")) or "normal", msg=s.get("maintenance_message") or "")
        except Exception:  # noqa: BLE001
            pass
        _C["at"] = time.time()
    return _C["mode"], _C["msg"]


def invalidate() -> None:
    _C["at"] = 0.0


# Every endpoint that takes or moves money. Provider webhooks of payments already started are NOT here on purpose.
MONEY_PATHS = [re.compile(p) for p in (
    r"^/api/payments/[^/]+/(tap|benefit|benefitpay)$",             # customer pays: card/Tap, Benefit, BenefitPay
    r"^/api/admin/payments/[^/]+/confirm$",                        # cash / bank confirmation
    r"^/api/admin/payouts/[^/]+/(retry|mark-transferred)$",        # driver payouts
    r"^/api/subscriptions$", r"^/api/subscriptions/[^/]+/renew$",  # subscription purchase / renewal
    r"^/api/admin/partners/statements/[^/]+/(pay|pay-tap|pay-tap/retry)$",
    r"^/api/admin/users/[^/]+/wallet$",                            # wallet credit/debit
    r"^/api/admin/drivers/[^/]+/debt/settle$",
)]
# Money-looking writes that deliberately stay open (documented; the route-walk test knows them)
MONEY_ALLOW = {"/api/payments/tap/webhook", "/api/admin/payments/{payment_id}/reject", "/api/driver/payout-account",
               "/api/subscriptions/{sub_id}/cancel", "/api/admin/subscriptions/{sub_id}/quote", "/api/admin/subscriptions/{sub_id}/reject",
               "/api/admin/subscriptions/{sub_id}/pause", "/api/admin/subscriptions/{sub_id}/resume", "/api/admin/subscriptions/{sub_id}/change-driver",
               "/api/driver/subscription-trips/{trip_id}/complete", "/api/admin/promo-codes", "/api/admin/promo-codes/{promo_id}",
               "/api/admin/partners/statements/generate"}
_OPEN = ("/control/v1", "/health")
_STOP_OPEN = ("/api/admin", "/api/v1/admin", "/api/auth", "/auth/phoenix-id", "/api/app-config", "/api/app/translations", "/app/translations", "/docs", "/openapi.json")
_EM_OPEN = ("/api/auth/login", "/api/auth/phoenix-id/", "/auth/phoenix-id/", "/api/auth/token/refresh", "/api/auth/passkey/login/", "/api/auth/logout")


def is_money(method: str, path: str) -> bool:
    return method in ("POST", "PUT", "PATCH", "DELETE") and any(p.match(path) for p in MONEY_PATHS)


def _refuse(status: int, code: str, ar: str, en: str, custom: str, lang: str, **extra) -> JSONResponse:
    """Same body shape as every other API error: {detail: {code, message}} (message in the request language, or PCC's own text)."""
    return JSONResponse({"detail": {"code": code, "message": custom or (en if lang == "en" else ar), **extra}}, status_code=status)


def verdict(mode: str, method: str, path: str, msg: str, lang: str = "ar"):
    """A JSONResponse that refuses the request in this mode, or None to let it through."""
    if mode == "normal" or method == "OPTIONS" or path.startswith(_OPEN):
        return None
    if mode == "trial" and is_money(method, path):
        return _refuse(423, "TRIAL_NO_REAL_MONEY", "Trial mode: no real payments", "Trial mode: no real payments", msg, lang)
    if mode in ("payments_frozen", "emergency") and is_money(method, path):
        return _refuse(423, "PAYMENTS_FROZEN", "Payments are temporarily paused", "Payments are temporarily paused", msg, lang)
    if mode == "stopped" and not path.startswith(_STOP_OPEN):
        return _refuse(503, "SERVICE_STOPPED", "The service is stopped", "The service is stopped", msg, lang, stopped=True)
    if mode == "emergency" and method not in ("GET", "HEAD") and not path.startswith(_EM_OPEN):
        return _refuse(503, "EMERGENCY_READ_ONLY", "Emergency mode: the system is read-only", "Emergency mode: the system is read-only", msg, lang)
    return None


async def frozen() -> bool:
    return (await current())[0] in ("payments_frozen", "emergency")


async def emergency() -> bool:
    return (await current())[0] == "emergency"


async def deny_end_user(user) -> None:
    """Emergency: only admins may hold a session or sign in."""
    if user.role not in Role.ADMINS and await emergency():
        raise HTTPException(403, {"code": "EMERGENCY_LOCKDOWN", "message": "The system is in emergency mode"})


def is_trial_cached() -> bool:
    """Sync check for ORM hooks (uses the 5 s cache the request middleware keeps fresh)."""
    return _C["mode"] == "trial"


async def expiry_loop() -> None:
    """C-20261211-13: back to normal when the mode's end date passes. Runs every 30 s from startup, in every mode."""
    import asyncio
    from datetime import datetime
    while True:
        try:
            from . import command, settings_service
            async with SessionLocal() as db:
                s = await settings_service.get_all(db)
                until = str(s.get("system_mode_until") or "").strip()
                mode = normalize(s.get("system_mode")) or "normal"
                if until and mode != "normal":
                    end = datetime.fromisoformat(until.replace("Z", "+00:00"))
                    if end.tzinfo is None:
                        end = end.replace(tzinfo=UTC)
                    if datetime.now(UTC) >= end:
                        await settings_service.set_value(db, "system_mode", "normal", None)
                        await settings_service.set_value(db, "maintenance_mode", "false", None)
                        await settings_service.set_value(db, "system_mode_until", "", None)
                        await db.commit()
                        invalidate()
                        command.emit("info", "mode.expired", f"Mode {mode} ended; back to normal", "", {"mode": mode, "until": until})
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(30)


def _flag_trial(_mapper, _conn, target) -> None:
    if is_trial_cached():
        target.is_test = True


def install_trial_flags() -> None:
    """Orders created while in trial are is_test (already excluded from reports and PCC finance)."""
    from sqlalchemy import event

    from ..models import Order
    if not event.contains(Order, "before_insert", _flag_trial):
        event.listen(Order, "before_insert", _flag_trial)
