"""Wasaly VIP customer subscription (C-20261211-11). Separate from the trip price: subscribers still pay every VIP trip.

Benefits (settings vip_customer_benefits, editable from PCC): priority matching to the nearest VIP driver, scheduled VIP
bookings, free cancellation before the driver arrives, VIP badge. Plans: settings vip_customer_plans (default 1 month 9.900,
3 months 24.900 BHD). Paid through a Phoenix Pay link (ref vipc:<id>), confirmed by PCC at POST /control/v1/payments/confirmed.
Events: vip_customer.subscribed / vip_customer.expired.
"""
import json
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..deps import current_user
from ..models import User, VipCustomerPayment, utcnow
from ..services import command, settings_service
from ..services import phoenix360 as P
from .premium import Q, err, f3

router = APIRouter(prefix="/api/customer/vip", tags=["vip-customer"])


def active(u: User | None) -> bool:
    return bool(u and u.vip_until and u.vip_until > utcnow())


def _plans(s: dict) -> dict[str, tuple[int, Decimal]]:
    try:
        items = json.loads(s.get("vip_customer_plans") or "[]")
        return {str(i["key"]): (int(i["months"]), Decimal(str(i["price"])).quantize(Q)) for i in items}
    except (ValueError, KeyError, TypeError):
        return {}


def _benefits(s: dict) -> list:
    try:
        return list(json.loads(s.get("vip_customer_benefits") or "[]"))
    except ValueError:
        return []


@router.get("")
async def my_vip(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    s = await settings_service.get_all(db)
    now = utcnow()
    open_ = (await db.execute(select(VipCustomerPayment).where(VipCustomerPayment.customer_id == user.id, VipCustomerPayment.status == "requested",
                                                               VipCustomerPayment.expires_at > now).order_by(VipCustomerPayment.created_at.desc()).limit(1))).scalar_one_or_none()
    paid = (await db.execute(select(VipCustomerPayment).where(VipCustomerPayment.customer_id == user.id, VipCustomerPayment.status == "paid")
                             .order_by(VipCustomerPayment.paid_at.desc()).limit(12))).scalars().all()
    return {"enabled": s.get("vip_customer_enabled", "true") == "true", "active": active(user),
            "vip_until": user.vip_until.isoformat() if user.vip_until else None,
            "plans": [{"key": k, "months": m, "price": f3(p), "currency": "BHD"} for k, (m, p) in _plans(s).items()],
            "benefits": _benefits(s),
            "open": {"payment_id": open_.id, "payment_link": open_.payment_link, "total": f3(open_.total)} if open_ else None,
            "receipts": [{"payment_id": r.id, "months": r.months, "total": f3(r.total), "paid_at": r.paid_at.isoformat() if r.paid_at else None,
                          "receipt_no": r.receipt_no, "receipt_url": r.receipt_url} for r in paid]}


class PlanIn(BaseModel):
    plan_key: str


@router.post("/request")
async def request_vip(body: PlanIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    s = await settings_service.get_all(db)
    if s.get("vip_customer_enabled", "true") != "true":
        err(409, "VIP_CUSTOMER_DISABLED", "The VIP customer subscription is not available.")
    plans = _plans(s)
    if body.plan_key not in plans:
        err(422, "PLAN_INVALID", "Unknown VIP plan.", plans=list(plans))
    months, price = plans[body.plan_key]
    now = utcnow()
    for o in (await db.execute(select(VipCustomerPayment).where(VipCustomerPayment.customer_id == user.id,
                                                                VipCustomerPayment.status == "requested"))).scalars().all():
        if o.plan_key == body.plan_key and o.expires_at and o.expires_at > now and o.payment_link:
            return {"payment_id": o.id, "payment_link": o.payment_link, "total": f3(o.total), "reused": True}
        o.status = "expired"
    x = VipCustomerPayment(id=str(uuid.uuid4()), customer_id=user.id, plan_key=body.plan_key, months=months, amount=price, total=price,
                           currency="BHD", status="requested", created_at=now)
    db.add(x)
    await db.flush()
    st, j = await P.pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/payment-links", payload={
        "ref": f"vipc:{x.id}", "amount": f3(price), "total": f3(price), "currency": "BHD",
        "description": f"Wasaly VIP customer - {months} month(s)", "payer_phone": user.phone, "payer_name": user.full_name,
        "expires_in_minutes": 1440, "return_event": "vip_customer.paid"})
    if st not in (200, 201) or not j.get("url"):
        await db.rollback()
        err(502, "PAYMENT_LINK_FAILED", "The payment link could not be created. Try again later.")
    x.link_id, x.payment_link = str(j.get("link_id") or ""), str(j["url"])[:300]
    if j.get("total") is not None:  # PCC computes VAT / fees: trust its total
        x.total = Decimal(str(j["total"])).quantize(Q)
    try:
        x.expires_at = datetime.fromisoformat(str(j.get("expires_at")).replace("Z", "+00:00"))
    except ValueError:
        x.expires_at = now + timedelta(hours=24)
    await db.commit()
    return {"payment_id": x.id, "payment_link": x.payment_link, "total": f3(x.total), "fees": j.get("fees"), "reused": False}


async def confirm(db: AsyncSession, pid: str, b: dict) -> dict:
    """PCC: POST /control/v1/payments/confirmed with ref vipc:<id> (idempotent, amount must match)."""
    x = await db.get(VipCustomerPayment, pid)
    if not x:
        err(404, "PAYMENT_NOT_FOUND", "Unknown payment reference.")
    link_id = str(b.get("link_id") or "")
    if x.status == "paid" and (not link_id or x.link_id == link_id):
        return {"ok": True, "duplicate": True}
    try:
        amount = Decimal(str(b.get("amount"))).quantize(Q)
    except Exception:  # noqa: BLE001
        amount = None
    if amount != x.total:
        command.emit("error", "vip_customer.amount_mismatch", "VIP customer payment amount mismatch",
                     data={"payment_id": x.id, "expected": f3(x.total), "got": b.get("amount")})
        err(422, "AMOUNT_MISMATCH", "The paid amount does not match the stored total.", expected=f3(x.total))
    u = await db.get(User, x.customer_id)
    now = utcnow()
    x.status, x.link_id, x.paid_at = "paid", link_id or x.link_id, now
    x.receipt_no, x.receipt_url = str(b.get("receipt_no") or "")[:60] or None, str(b.get("receipt_url") or "")[:300] or None
    start = u.vip_until if u.vip_until and u.vip_until > now else now
    u.vip_until = start + timedelta(days=30 * x.months)
    await db.commit()
    command.emit("info", "vip_customer.subscribed", "VIP customer subscribed",
                 data={"customer_id": u.id, "payment_id": x.id, "total": f3(x.total), "vip_until": u.vip_until.isoformat()})
    return {"ok": True, "payment_id": x.id, "vip_until": u.vip_until.isoformat()}


async def sweep(db: AsyncSession) -> None:
    """Hourly: expire unpaid links; emit vip_customer.expired once when a subscription ends (PCC sends the renewal reminder)."""
    now = utcnow()
    for x in (await db.execute(select(VipCustomerPayment).where(VipCustomerPayment.status == "requested",
                                                                VipCustomerPayment.expires_at < now))).scalars().all():
        x.status = "expired"
    for u in (await db.execute(select(User).where(User.vip_until.isnot(None), User.vip_until < now))).scalars().all():
        command.emit("info", "vip_customer.expired", "VIP customer subscription ended", data={"customer_id": u.id, "ended_at": u.vip_until.isoformat()})
        u.vip_until = None
