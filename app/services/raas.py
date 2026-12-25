"""Results plan (RaaS, owner 2026-12-26): Wasaly result = a completed, paid delivery of a business on the results plan.
Rate: 30% of each trip (the company's usual share; the driver's earning never changes). Free welcome-code trips are not counted.

Every 15 minutes the DAY'S RUNNING TOTAL per business is recomputed from the orders table (the source of truth) and sent to
PCC: POST /sys360/wasaly/raas {tenant_id, date, units, base}. Totals, not increments: a retry can never double count, and a
missed report is never lost because the next one recomputes it. After midnight the closed day is sent until PCC accepts it.
State (results_plan, blocked, ...) comes from GET /sys360/wasaly/raas/<tenant>; only the billable part stops when blocked:
new deliveries of that business. Running deliveries and everything else keep working."""
import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from ..config import settings
from ..constants import OrderStatus
from ..models import MerchantDelivery, Order, PromoCode
from . import command
from .finance_test import real
from .phoenix360 import merchant_ref, pcc_call

log = logging.getLogger(__name__)
RATE_PERCENT = Decimal(30)
BILLING_URL = "https://id.phoenixsystems.online/billing"
TICK = 900  # 15 minutes
STATE_TTL = 900
_state: dict[str, tuple[float, dict]] = {}  # tenant_id -> (fetched_at, state)
_closed_sent: set[tuple[str, str]] = set()  # (tenant_id, day) closed days PCC accepted
_fail_since: float | None = None


def _tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def _bounds(day) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=_tz()).astimezone(UTC)
    return start, start + timedelta(days=1)


async def day_totals(db, day, merchant_id: str | None = None) -> dict[str, tuple[int, Decimal]]:
    """merchant_id -> (units, base) for one Bahrain day: completed, real (not trial) deliveries, welcome-code trips left out."""
    start, end = _bounds(day)
    free = select(PromoCode.code).where(PromoCode.first_trip_only.is_(True))
    q = (select(MerchantDelivery.merchant_id, func.count(), func.coalesce(func.sum(Order.customer_total), 0))
         .join(Order, Order.id == MerchantDelivery.order_id)
         .where(Order.order_status == OrderStatus.COMPLETED, Order.completed_at >= start, Order.completed_at < end, real(Order),
                (Order.promo_code.is_(None)) | (Order.promo_code.not_in(free))))
    if merchant_id:
        q = q.where(MerchantDelivery.merchant_id == merchant_id)
    rows = (await db.execute(q.group_by(MerchantDelivery.merchant_id))).all()
    return {mid: (int(n), Decimal(str(b))) for mid, n, b in rows}


async def state(merchant_id: str, fresh: bool = False) -> dict | None:
    """PCC results-plan state of a business, cached 15 min. None when PCC cannot be reached and nothing is cached."""
    tid = merchant_ref(merchant_id)
    hit = _state.get(tid)
    if hit and not fresh and time.time() - hit[0] < STATE_TTL:
        return hit[1]
    st, j = await pcc_call("GET", f"/sys360/{command.SYSTEM_CODE}/raas/{tid}")
    if st == 200 and isinstance(j, dict):
        _state[tid] = (time.time(), j)
        return j
    return hit[1] if hit else None


async def is_blocked(merchant_id: str) -> bool:
    """True only when PCC says this business is on the results plan and over its limit. Unknown state never blocks."""
    s = await state(merchant_id)
    if not s or not s.get("results_plan") or not s.get("blocked"):
        return False
    s = await state(merchant_id, fresh=True)  # limit may have been raised a moment ago
    return bool(s and s.get("results_plan") and s.get("blocked"))


async def _send(tid: str, day: str, units: int, base: Decimal) -> bool:
    st, j = await pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/raas", payload={"tenant_id": tid, "date": day, "units": units, "base": f"{base:.3f}"})
    if st == 200 and isinstance(j, dict):
        _state[tid] = (time.time(), j)
        return True
    return False


async def report_once(db) -> int:
    """Send today's running totals and, until accepted, yesterday's closed totals. Returns how many reports failed."""
    global _fail_since
    today = datetime.now(_tz()).date()
    failed = 0
    for day in (today - timedelta(days=1), today):
        totals = await day_totals(db, day)
        for mid, (units, base) in totals.items():
            tid, ds = merchant_ref(mid), day.isoformat()
            if day != today and (tid, ds) in _closed_sent:
                continue
            s = await state(mid)
            if s is not None and not s.get("results_plan"):
                continue  # fixed-plan business: nothing to count
            if await _send(tid, ds, units, base):
                if day != today:
                    _closed_sent.add((tid, ds))
            else:
                failed += 1
    if failed:
        _fail_since = _fail_since or time.time()
        if time.time() - _fail_since > 3600:  # self-watch: an hour of failed reports -> PCC alert (counts are kept, resent next tick)
            command.emit("warning", "raas.report_failing", "Wasaly results reports to PCC failing for over an hour",
                         "Totals are recomputed from orders and resent every 15 minutes; nothing is lost.", {"failed": failed})
            _fail_since = time.time()
    else:
        _fail_since = None
    if len(_closed_sent) > 5000:
        _closed_sent.clear()
    return failed


async def raas_loop() -> None:
    from ..database import SessionLocal
    await asyncio.sleep(60)
    while True:
        try:
            async with SessionLocal() as db:
                await report_once(db)
        except Exception:  # noqa: BLE001
            log.exception("raas report tick failed")
        await asyncio.sleep(TICK)


async def owner_view(db, merchant_id: str) -> dict:
    """Live counter for the owner app: this month's results, cost so far, limit and remaining (from PCC), plus today locally."""
    s = await state(merchant_id, fresh=True) or {}
    today = (await day_totals(db, datetime.now(_tz()).date(), merchant_id)).get(merchant_id, (0, Decimal(0)))
    return {"results_plan": bool(s.get("results_plan")), "rate_percent": int(RATE_PERCENT), "result": "completed_delivery",
            "today": {"units": today[0], "base": f"{today[1]:.3f}", "cost": f"{today[1] * RATE_PERCENT / 100:.3f}"},
            "month": {k: s.get(k) for k in ("limit", "used", "remaining", "pct", "minimum")}, "blocked": bool(s.get("blocked")),
            "billing_url": BILLING_URL, "currency": "BHD", "pcc_reachable": bool(s)}
