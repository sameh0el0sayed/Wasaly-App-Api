"""Premium driver plans paid through Phoenix Pay (C-20261204-01, Sanad handoff 2026-12-04 driver-premium-payment.json).

PCC/Sanad (HMAC, /control/v1):
  POST /control/v1/drivers/{driver_id}/premium/request {plan_key, channel?, lang?}   driver_id = Wasaly user id or E.164 phone
  POST /control/v1/payments/confirmed  (PCC calls it when a payment link is paid; idempotent on link_id)
Driver app (/api): GET /api/driver/premium, POST /api/driver/premium/request {plan_key}.
Wasaly never holds payment keys: PCC creates the link, takes the money and issues the receipt."""
import uuid
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..constants import Role
from ..database import get_db
from ..deps import current_user
from ..models import DriverPremiumPayment, DriverProfile, User, utcnow
from ..security import normalize_phone
from ..services import command
from ..services import phoenix360 as P
from .control import body_json, guard

control_router = APIRouter(prefix="/control/v1", tags=["control"], dependencies=[Depends(guard)])
router = APIRouter(prefix="/api/driver/premium", tags=["driver-premium"])
PLANS = {"premium_1m": (1, Decimal("4.000")), "premium_2m": (2, Decimal("6.000")), "premium_3m": (3, Decimal("10.000"))}
Q = Decimal("0.001")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


def f3(x) -> float:
    return float(Decimal(str(x or 0)).quantize(Q, ROUND_HALF_UP))


async def _vat_rate() -> Decimal:
    o = await command.owner_all()
    if str(o.get("tax_vat_enabled", "false")).lower() != "true":
        return Decimal("0")
    try:
        r = Decimal(str(o.get("tax_vat_rate") or "10"))
    except Exception:  # noqa: BLE001
        r = Decimal("10")
    return r / 100 if r > 1 else r


async def _driver(db, driver_id: str) -> tuple[User, DriverProfile]:
    u = None
    if driver_id.isdigit():
        u = await db.get(User, int(driver_id))
    else:
        try:
            u = (await db.execute(select(User).where(User.phone == normalize_phone(driver_id)))).scalar_one_or_none()
        except ValueError:
            u = None
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == u.id))).scalar_one_or_none() if u else None
    if not u or u.role != Role.DRIVER or not p:
        err(404, "DRIVER_NOT_FOUND", "Driver not found.")
    return u, p


def _out(x: DriverPremiumPayment, reused: bool = False) -> dict:
    return {"payment_id": x.id, "plan_key": x.plan_key, "months": x.months, "amount": f3(x.amount), "vat": f3(x.vat), "total": f3(x.total),
            "currency": x.currency, "payment_link": x.payment_link, "fees": getattr(x, "_fees", None), "expires_at": x.expires_at.isoformat() if x.expires_at else None,
            "status": x.status, "reused": reused}


async def request_premium(db, u: User, p: DriverProfile, plan_key: str, channel: str) -> dict:
    if p.vip_status not in ("APPROVED", "SUSPENDED"):  # Wasaly VIP: only drivers whose car passed the VIP check
        err(409, "VIP_VEHICLE_REQUIRED", "Your car must be approved for Wasaly VIP first.", vip_status=p.vip_status or "NONE")
    if plan_key not in PLANS:
        err(422, "PLAN_INVALID", "Unknown premium plan.", plans=list(PLANS))
    months, price = PLANS[plan_key]
    now = utcnow()
    open_ = (await db.execute(select(DriverPremiumPayment).where(DriverPremiumPayment.driver_id == u.id, DriverPremiumPayment.status == "requested")
                              .order_by(DriverPremiumPayment.created_at.desc()))).scalars().all()
    for o in open_:
        if o.plan_key == plan_key and o.expires_at and o.expires_at > now and o.payment_link:
            return _out(o, reused=True)  # same plan, still open: the SAME link
        o.status = "expired"  # plan changed or link expired
    vat = (price * await _vat_rate()).quantize(Q, ROUND_HALF_UP)
    x = DriverPremiumPayment(id=str(uuid.uuid4()), driver_id=u.id, plan_key=plan_key, months=months, amount=price, vat=vat, total=price + vat,
                             currency="BHD", status="requested", channel=channel[:12], created_at=now)
    db.add(x)
    await db.flush()
    st, j = await P.pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/payment-links", payload={
        "ref": f"premium:{x.id}", "amount": f3(price), "total": f3(x.total), "currency": "BHD",
        "description": f"Wasaly premium driver - {months} month(s)", "payer_phone": u.phone, "payer_name": u.full_name,
        "expires_in_minutes": 1440, "return_event": "driver.premium_paid"})
    if st not in (200, 201) or not j.get("url"):
        await db.rollback()
        err(502, "PAYMENT_LINK_FAILED", "The payment link could not be created. Try again later.")
    x.link_id, x.payment_link = str(j.get("link_id") or ""), str(j["url"])[:300]
    x._fees = j.get("fees") if isinstance(j.get("fees"), dict) else None  # shown before paying (not stored)
    if j.get("total") is not None and Decimal(str(j["total"])).quantize(Q) != x.total:  # PCC computes VAT: trust its total
        x.total = Decimal(str(j["total"])).quantize(Q)
        x.vat = Decimal(str(j.get("vat") or 0)).quantize(Q)
    try:
        x.expires_at = datetime.fromisoformat(str(j.get("expires_at")).replace("Z", "+00:00"))
    except ValueError:
        x.expires_at = now + timedelta(hours=24)
    p.tier_pending = "premium_pending_payment"
    await db.commit()
    command.emit("info", "driver.premium_requested", "Premium driver requested",
                 data={"driver_id": u.id, "payment_id": x.id, "plan_key": plan_key, "total": f3(x.total), "currency": "BHD"})
    return _out(x)


@control_router.post("/drivers/{driver_id}/premium/request")
async def premium_request_control(driver_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    u, p = await _driver(db, driver_id)
    return await request_premium(db, u, p, str(b.get("plan_key") or ""), str(b.get("channel") or "whatsapp"))


@control_router.post("/payments/confirmed")
async def payment_confirmed(request: Request, db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    ref, link_id = str(b.get("ref") or ""), str(b.get("link_id") or "")
    if ref.startswith("pay:") and ref[4:].isdigit():  # ride / subscription payments
        from .payments import confirm_from_pcc
        return await confirm_from_pcc(db, int(ref[4:]), b)
    if ref.startswith("vipc:"):  # Wasaly VIP customer subscription (C-20261211-11)
        from .vip_customer import confirm
        return await confirm(db, ref[5:], b)
    if not ref.startswith("premium:"):
        err(404, "PAYMENT_NOT_FOUND", "Unknown payment reference.", ref=ref)
    x = await db.get(DriverPremiumPayment, ref.split(":", 1)[1])
    if not x:
        err(404, "PAYMENT_NOT_FOUND", "Unknown payment reference.", ref=ref)
    if x.status == "paid" and (not link_id or x.link_id == link_id):
        return {"ok": True, "duplicate": True, "premium_until": None}
    try:
        amount = Decimal(str(b.get("amount"))).quantize(Q)
    except Exception:  # noqa: BLE001
        amount = None
    if amount != x.total:
        command.emit("error", "driver.premium_amount_mismatch", "Premium payment amount mismatch",
                     data={"payment_id": x.id, "expected": f3(x.total), "got": b.get("amount")})
        err(422, "AMOUNT_MISMATCH", "The paid amount does not match the stored total.", expected=f3(x.total))
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == x.driver_id))).scalar_one()
    now = utcnow()
    if x.status == "paid":  # paid again on another link: renewal (copy of the plan)
        x = DriverPremiumPayment(id=str(uuid.uuid4()), driver_id=x.driver_id, plan_key=x.plan_key, months=x.months, amount=x.amount, vat=x.vat,
                                 total=x.total, currency=x.currency, status="requested", channel="renewal", created_at=now)
        db.add(x)
    x.status, x.link_id = "paid", link_id or x.link_id
    try:
        x.paid_at = datetime.fromisoformat(str(b.get("paid_at")).replace("Z", "+00:00"))
    except ValueError:
        x.paid_at = now
    x.method, x.receipt_no = str(b.get("method") or "")[:20] or None, str(b.get("receipt_no") or "")[:60] or None
    x.receipt_url = str(b.get("receipt_url") or "")[:300] or None
    try:
        x.transfer_fee = Decimal(str(b["transfer_fee"])) if b.get("transfer_fee") is not None else None
        x.charged_total = Decimal(str(b["charged"])) if b.get("charged") is not None else None
    except Exception:  # noqa: BLE001
        pass
    if p.premium_suspended_at:  # suspended by PCC (C-20261214-18): the paid time is kept for when it is activated again
        p.premium_remaining_seconds = (p.premium_remaining_seconds or 0) + 30 * x.months * 86400
        end = now + timedelta(seconds=p.premium_remaining_seconds)
    else:
        start = p.premium_until if p.premium_until and p.premium_until > now else now
        p.premium_until = end = start + timedelta(days=30 * x.months)
    p.premium_plan = x.plan_key
    p.tier_pending, p.premium_notified_days = None, None
    await db.commit()
    until = end.isoformat()
    command.emit("info", "driver.premium_paid", "Premium driver paid",
                 data={"driver_id": x.driver_id, "payment_id": x.id, "total": f3(x.total), "premium_until": until})
    from ..services.notifications import notify
    await notify(db, x.driver_id, "PREMIUM_ACTIVE", "Premium driver", f"Payment received. You are a premium driver until {end.date()}.",
                 data={"premium_until": until, "receipt_url": x.receipt_url})
    await db.commit()
    return {"ok": True, "payment_id": x.id, "premium_until": until}


# ---------------------------------------------------------------- driver app ----------
async def _me(db, user: User) -> DriverProfile:
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == user.id))).scalar_one_or_none()
    if user.role != Role.DRIVER or not p:
        err(403, "DRIVER_ONLY", "Only drivers can use this.")
    return p


@router.get("")
async def my_premium(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    p = await _me(db, user)
    now = utcnow()
    open_ = (await db.execute(select(DriverPremiumPayment).where(DriverPremiumPayment.driver_id == user.id, DriverPremiumPayment.status == "requested",
                                                                  DriverPremiumPayment.expires_at > now)
                              .order_by(DriverPremiumPayment.created_at.desc()).limit(1))).scalar_one_or_none()
    paid = (await db.execute(select(DriverPremiumPayment).where(DriverPremiumPayment.driver_id == user.id, DriverPremiumPayment.status == "paid")
                             .order_by(DriverPremiumPayment.paid_at.desc()).limit(12))).scalars().all()
    rate = await _vat_rate()
    return {"tier": "premium" if p.premium_until and p.premium_until > now else "normal",
            "premium_until": p.premium_until.isoformat() if p.premium_until else None,
            "plans": [{"key": k, "months": m_, "amount": f3(v), "vat": f3(v * rate), "total": f3(v + v * rate), "currency": "BHD"} for k, (m_, v) in PLANS.items()],
            "open": _out(open_) if open_ else None,
            "receipts": [{"payment_id": r.id, "months": r.months, "total": f3(r.total), "transfer_fee": f3(r.transfer_fee) if r.transfer_fee is not None else None,
                          "charged": f3(r.charged_total) if r.charged_total is not None else None, "paid_at": r.paid_at.isoformat() if r.paid_at else None,
                          "receipt_no": r.receipt_no, "receipt_url": r.receipt_url} for r in paid],
            "pay_url": "https://pay.phoenixsystems.online"}


class PlanIn(BaseModel):
    plan_key: str


@router.post("/request")
async def my_premium_request(body: PlanIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    p = await _me(db, user)
    return await request_premium(db, user, p, body.plan_key, "app")


# ---------------------------------------------------------------- hourly job ----------
async def sweep(db) -> None:
    """Expire unpaid links after 24 h; premium_expiring events at 7/3/1 days (PCC/Sanad send the reminders)."""
    now = utcnow()
    for x in (await db.execute(select(DriverPremiumPayment).where(DriverPremiumPayment.status == "requested",
                                                                   DriverPremiumPayment.expires_at < now))).scalars():
        x.status = "expired"
        p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == x.driver_id))).scalar_one_or_none()
        if p and p.tier_pending:
            p.tier_pending = None
    for p in (await db.execute(select(DriverProfile).where(DriverProfile.premium_until > now,
                                                            DriverProfile.premium_until < now + timedelta(days=7, hours=1)))).scalars():
        days = max(0, (p.premium_until - now).days + (1 if (p.premium_until - now).seconds else 0))
        mark = 1 if days <= 1 else 3 if days <= 3 else 7
        if p.premium_notified_days is None or mark < p.premium_notified_days:
            p.premium_notified_days = mark
            command.emit("info", "driver.premium_expiring", "Premium driver expiring",
                         data={"driver_id": p.user_id, "premium_until": p.premium_until.isoformat(), "days_left": mark})
    await db.commit()
