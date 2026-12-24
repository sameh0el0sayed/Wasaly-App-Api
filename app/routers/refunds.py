"""Refunds only through PCC / Phoenix Pay (C-20261223-03).

Wasaly never sends money back by itself:
  - ask:    POST {PCC}/sys360/wasaly/payment-links/<link_id>/refund {amount?, reason} (signed); amount left out = all that is left.
  - notice: PCC calls POST /control/v1/payments/refunded {link_id, ref, amount, refunded_total, currency, via, full, reason, by,
            refunded_at}; Wasaly records the refund on the payment (ref pay:<id> | premium:<id> | vipc:<id>) and answers 200.
The PPay transfer fee is not refunded (PCC keeps it). Customer-facing refund terms are not written here: they come from the
central legal pages (C-20261218-07). Self-watch: unknown refs, currency or total mismatches emit payment.refund_mismatch to PCC;
every recorded refund emits payment.refunded; a full refund or a cancellation ends the paid premium / VIP time at once."""
from datetime import datetime
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..models import DriverPremiumPayment, DriverProfile, Payment, User, VipCustomerPayment, utcnow
from ..services import command
from ..services import phoenix360 as P
from .control import body_json, guard

control_router = APIRouter(prefix="/control/v1", tags=["control"], dependencies=[Depends(guard)])
Q = Decimal("0.001")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


def _dec(v) -> Decimal | None:
    try:
        return Decimal(str(v)).quantize(Q) if v is not None else None
    except (InvalidOperation, ValueError):
        return None


def _when(v) -> datetime:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return utcnow()


async def request_refund(link_id: str, amount: Decimal | None, reason: str) -> tuple[int, dict]:
    """Ask PCC/PPay to refund a Phoenix Pay link. Never refunds locally; PCC answers with the link and then calls payments/refunded."""
    payload: dict = {"reason": reason[:200]}
    if amount is not None:
        payload["amount"] = float(amount)
    st, j = await P.pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/payment-links/{link_id}/refund", payload=payload)
    if st not in (200, 201):
        command.emit("error", "payment.refund_request_failed", "Refund request to PCC failed",
                     data={"link_id": link_id, "status": st, "code": (j or {}).get("code")})
    return st, j or {}


def _apply(x, refunded_total: Decimal, at: datetime) -> bool:
    """Store the refunded total once; False when this notice was already applied (idempotent)."""
    if x.refunded_total is not None and Decimal(x.refunded_total) >= refunded_total:
        return False
    x.refunded_total, x.refunded_at = refunded_total, at
    return True


@control_router.post("/payments/refunded")
async def payment_refunded(request: Request, db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    ref, link_id = str(b.get("ref") or ""), str(b.get("link_id") or "")
    total = _dec(b.get("refunded_total")) or _dec(b.get("amount"))
    if total is None or total <= 0:
        err(422, "INVALID_AMOUNT", "refunded_total must be a positive amount.")
    full, cancel, at = bool(b.get("full")), str(b.get("reason") or "") == "cancel", _when(b.get("refunded_at"))
    kind, _, key = ref.partition(":")
    now = utcnow()
    if kind == "pay" and key.isdigit():
        x = await db.get(Payment, int(key))
        paid = (x.charged_amount or (x.amount - (x.wallet_amount or 0))) if x else None
    elif kind == "premium":
        x = await db.get(DriverPremiumPayment, key)
        paid = x.total if x else None
    elif kind == "vipc":
        x = await db.get(VipCustomerPayment, key)
        paid = x.total if x else None
    else:
        x = paid = None
    if not x:
        command.emit("error", "payment.refund_mismatch", "Refund notice for an unknown payment", data={"ref": ref, "link_id": link_id})
        err(404, "PAYMENT_NOT_FOUND", "Unknown payment reference.", ref=ref)
    if str(b.get("currency") or x.currency).upper() != x.currency or total > Decimal(paid).quantize(Q):
        command.emit("error", "payment.refund_mismatch", "Refund notice does not match the payment",
                     data={"ref": ref, "refunded_total": str(total), "paid": str(paid), "currency": b.get("currency")})
        err(422, "REFUND_MISMATCH", "The refunded total or currency does not match the payment.", paid=str(paid), currency=x.currency)
    if not _apply(x, total, at):
        return {"ok": True, "duplicate": True, "ref": ref}
    full = full or total >= Decimal(paid).quantize(Q)
    if isinstance(x, Payment):
        x.payment_status = "REFUNDED" if full else "PARTIALLY_REFUNDED"
    else:
        x.status = "refunded" if full else "part_refund"
    if (full or cancel) and isinstance(x, DriverPremiumPayment):
        p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == x.driver_id))).scalar_one_or_none()
        if p and p.premium_until and p.premium_until > now:
            p.premium_until = now
    if (full or cancel) and isinstance(x, VipCustomerPayment):
        u = await db.get(User, x.customer_id)
        if u and u.vip_until and u.vip_until > now:
            u.vip_until = now
    await db.commit()
    command.emit("info", "payment.refunded", "Payment refunded through Phoenix Pay",
                 data={"ref": ref, "link_id": link_id, "refunded_total": str(total), "currency": x.currency, "full": full,
                       "via": b.get("via"), "reason": b.get("reason"), "by": b.get("by")})
    return {"ok": True, "ref": ref, "refunded_total": str(total), "full": full}
