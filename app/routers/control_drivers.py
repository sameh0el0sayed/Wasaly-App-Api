"""C-20261214-18: Wasaly drivers and their subscription (the premium driver plan) for PCC (Wasaly workspace > Drivers).

  GET  /control/v1/drivers?q=&status=&page=&page_size=   q: name, phone or plate; status: active|pending|suspended|blocked
  GET  /control/v1/drivers/{id}                          the driver + documents, subscription_history, payments, trips_recent, notes
  POST /control/v1/drivers/{id}/subscription             {action: renew|suspend|activate|change_plan, days?, plan?, reason?}

A driver's subscription is the premium driver plan (routers/premium.py): paid on Phoenix Pay links (driver_premium_payments),
active while driver_profiles.premium_until is in the future. Suspension keeps the time left (premium_remaining_seconds) and
gives it back on activate. Data Wasaly does not have is null / [] (never invented). Money: numbers with 3 decimals (BHD).
Earnings exclude finance_test (test period) and is_test (stress test) orders.
"""
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..constants import AccountStatus, Role
from ..constants import OrderStatus as S
from ..database import get_db
from ..i18n import localize
from ..models import DriverPremiumPayment, DriverProfile, DriverServiceArea, Order, Rating, ServiceArea, User, Vehicle, utcnow
from ..services import command
from ..services.finance_test import real
from ..services.notifications import notify
from .control import actor_dep, body_json, guard, iso, m, pcc_audit
from .premium import PLANS

router = APIRouter(prefix="/control/v1", tags=["control"], dependencies=[Depends(guard)])
TZ = ZoneInfo("Asia/Bahrain")
STATUS = {AccountStatus.APPROVED: "active", AccountStatus.PENDING_APPROVAL: "pending", AccountStatus.NEEDS_CORRECTION: "pending",
          AccountStatus.SUSPENDED: "suspended", AccountStatus.BANNED: "blocked", AccountStatus.REJECTED: "blocked",
          AccountStatus.DELETED: "blocked"}
STATUS_BACK: dict[str, list[str]] = {}
for _k, _v in STATUS.items():
    STATUS_BACK.setdefault(_v, []).append(_k)
PLAN_NAMES = {k: f"Premium {n} month{'s' if n > 1 else ''}" for k, (n, _p) in PLANS.items()}


def _err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


def _month_start() -> datetime:
    now = datetime.now(TZ)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def _periods(paid: list[DriverPremiumPayment]) -> list[dict]:
    """Paid periods in payment order, chained like payments/confirmed does (a payment during a period extends it)."""
    out, end = [], None
    for x in sorted(paid, key=lambda r: r.paid_at or r.created_at):
        at = x.paid_at or x.created_at
        start = end if end and end > at else at
        new_run = not end or at > end
        end = start + timedelta(days=30 * x.months)
        out.append({"row": x, "start": start, "end": end, "new_run": new_run})
    return out


def _subscription(p: DriverProfile | None, paid: list[DriverPremiumPayment], now: datetime) -> dict:
    if not p:
        return {"plan": None, "plan_name": None, "status": "none", "price": None, "currency": "BHD", "started_at": None, "ends_at": None,
                "auto_renew": False}
    per = _periods(paid)
    last = per[-1]["row"] if per else None
    plan = p.premium_plan or (last.plan_key if last else None)
    started = next((x["start"] for x in reversed(per) if x["new_run"]), None)
    if p.premium_suspended_at:
        status, ends = "suspended", p.premium_suspended_at + timedelta(seconds=p.premium_remaining_seconds or 0)
    elif p.premium_until and p.premium_until > now:
        status, ends = "active", p.premium_until
    elif p.premium_until or per:
        status, ends = "expired", p.premium_until
    else:
        status, ends = "none", None
    price = last.amount if last and last.plan_key == plan else (PLANS[plan][1] if plan in PLANS else None)
    return {"plan": plan, "plan_name": PLAN_NAMES.get(plan) if plan else None, "status": status, "price": m(price) if price is not None else None,
            "currency": "BHD", "started_at": iso(started) if status != "none" else None, "ends_at": iso(ends),
            "auto_renew": False}  # Wasaly has no automatic renewal: every period is paid on its own Phoenix Pay link


async def _bulk(db: AsyncSession, ids: list[int]) -> dict:
    if not ids:
        return {}
    ms = _month_start()
    done = (Order.driver_id.in_(ids), Order.order_status == S.COMPLETED, Order.is_test.is_(False))
    ratings = dict((await db.execute(select(Rating.ratee_id, func.avg(Rating.stars)).where(Rating.ratee_id.in_(ids)).group_by(Rating.ratee_id))).all())
    total = dict((await db.execute(select(Order.driver_id, func.count()).where(*done).group_by(Order.driver_id))).all())
    month_at = func.coalesce(Order.completed_at, Order.created_at)
    month = {r[0]: (r[1], r[2]) for r in (await db.execute(
        select(Order.driver_id, func.count(), func.sum(func.coalesce(Order.driver_earning, 0)))
        .where(*done, month_at >= ms).group_by(Order.driver_id))).all()}
    earn = {r[0]: r[1] for r in (await db.execute(
        select(Order.driver_id, func.sum(func.coalesce(Order.driver_earning, 0)))
        .where(*done, month_at >= ms, real(Order)).group_by(Order.driver_id))).all()}
    areas: dict[int, list[str]] = {}
    for did, name in (await db.execute(select(DriverServiceArea.driver_id, ServiceArea.name).join(ServiceArea, ServiceArea.id == DriverServiceArea.service_area_id)
                                       .where(DriverServiceArea.driver_id.in_(ids), ServiceArea.deleted_at.is_(None)))).all():
        areas.setdefault(did, []).append(name)
    paid: dict[int, list] = {}
    for x in (await db.execute(select(DriverPremiumPayment).where(DriverPremiumPayment.driver_id.in_(ids), DriverPremiumPayment.status == "paid"))).scalars():
        paid.setdefault(x.driver_id, []).append(x)
    return {"ratings": ratings, "total": total, "month": month, "earn": earn, "areas": areas, "paid": paid}


def driver_out(u: User, b: dict, now: datetime) -> dict:
    p, v = u.driver_profile, u.vehicle
    r = b.get("ratings", {}).get(u.id)
    return {"id": str(u.id), "name": u.full_name, "phone": u.phone, "photo_url": u.profile_photo or u.kyc_picture,
            "status": STATUS.get(u.account_status, "pending"), "online": bool(p and p.is_online),
            "vehicle": {"type": v.vehicle_type, "plate": v.plate_number, "model": " ".join(str(x) for x in (v.make, v.model, v.year) if x),
                        "color": v.color} if v else None,
            "area": ", ".join(sorted(b.get("areas", {}).get(u.id, []))) or None,
            "rating": round(float(r), 2) if r is not None else None,
            "trips_total": int(b.get("total", {}).get(u.id) or 0), "trips_month": int((b.get("month", {}).get(u.id) or (0, 0))[0] or 0),
            "earnings_month": m(b.get("earn", {}).get(u.id)), "wallet_balance": m(u.wallet_balance),
            "joined_at": iso(u.created_at), "last_seen_at": iso(u.last_seen_at),
            "subscription": _subscription(p, b.get("paid", {}).get(u.id, []), now)}


def _base():
    return select(User).join(DriverProfile, DriverProfile.user_id == User.id).where(User.role == Role.DRIVER)


@router.get("/drivers")
async def drivers(q: str | None = None, status: str | None = None, page: int = 1, page_size: int = 50, db: AsyncSession = Depends(get_db)):
    page, page_size = max(1, page), min(max(1, page_size), 200)
    stmt = _base()
    if status:
        if status not in STATUS_BACK:
            _err(422, "INVALID_STATUS", "Status must be active, pending, suspended or blocked.")
        stmt = stmt.where(User.account_status.in_(STATUS_BACK[status]))
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.outerjoin(Vehicle, Vehicle.driver_id == User.id).where(
            or_(User.full_name.ilike(like), User.phone.ilike(like), Vehicle.plate_number.ilike(like)))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0
    rows = (await db.execute(stmt.order_by(User.id.desc()).limit(page_size).offset((page - 1) * page_size))).scalars().unique().all()
    b, now = await _bulk(db, [u.id for u in rows]), utcnow()
    return {"items": [driver_out(u, b, now) for u in rows], "total": total, "page": page, "page_size": page_size}


async def _driver(db: AsyncSession, did: str) -> User:
    uid = did[1:] if did.startswith("u") else did
    u = await db.get(User, int(uid)) if uid.isdigit() else None
    if not u or u.role != Role.DRIVER or not u.driver_profile:
        _err(404, "DRIVER_NOT_FOUND", "Driver not found.")
    return u


def _doc_status(review: str | None, expiry: date | None, present: bool = True) -> str:
    if not present:
        return "missing"
    if expiry and expiry < datetime.now(TZ).date():
        return "expired"
    return (review or "uploaded").lower()


async def driver_full(db: AsyncSession, u: User) -> dict:
    now = utcnow()
    b = await _bulk(db, [u.id])
    out = driver_out(u, b, now)
    p, v = u.driver_profile, u.vehicle
    docs = [{"type": "DRIVING_LICENSE", "status": _doc_status("uploaded", p.license_expiry_date, bool(p.license_document)), "expires_at": iso_d(p.license_expiry_date)},
            {"type": "ID_CARD", "status": _doc_status("uploaded", u.cpr_expiry_date, bool(u.cpr_photo)), "expires_at": iso_d(u.cpr_expiry_date)}]
    for d in (v.documents if v else []):
        docs.append({"type": d.document_type, "status": _doc_status(d.review_status, d.expiry_date), "expires_at": iso_d(d.expiry_date)})
    history = [{"plan_name": PLAN_NAMES.get(x["row"].plan_key, x["row"].plan_key), "price": m(x["row"].total), "vat": m(x["row"].vat),
                "paid_at": iso(x["row"].paid_at), "period_start": iso(x["start"]), "period_end": iso(x["end"]), "method": x["row"].method,
                "receipt_no": x["row"].receipt_no, "finance_test": bool(x["row"].finance_test)}
               for x in reversed(_periods(b.get("paid", {}).get(u.id, [])))]
    pays = (await db.execute(select(DriverPremiumPayment).where(DriverPremiumPayment.driver_id == u.id)
                             .order_by(DriverPremiumPayment.created_at.desc()).limit(50))).scalars().all()
    trips = (await db.execute(select(Order).where(Order.driver_id == u.id, Order.is_test.is_(False))
                              .order_by(Order.id.desc()).limit(20))).scalars().all()
    notes = [x for x in (u.status_reason and f"Account: {u.status_reason}",
                         p.premium_suspend_reason and f"Subscription suspended: {p.premium_suspend_reason}") if x]
    return {**out, "documents": docs, "subscription_history": history,
            "payments": [{"amount": m(x.total), "method": x.method, "status": x.status, "at": iso(x.paid_at or x.created_at),
                          "reference": x.receipt_no or x.link_id or x.id} for x in pays],
            "trips_recent": [{"id": str(o.id), "at": iso(o.created_at), "from": o.pickup_address, "to": o.destination_address,
                              "fare": m(o.customer_total or o.final_price or o.agreed_price) if (o.customer_total or o.final_price or o.agreed_price) is not None else None,
                              "status": o.order_status} for o in trips],
            "notes": "\n".join(notes) or None, "debt_balance": m(p.debt_balance)}


def iso_d(d: date | None) -> str | None:
    return d.isoformat() if d else None


@router.get("/drivers/{did}")
async def driver_detail(did: str, db: AsyncSession = Depends(get_db)):
    return await driver_full(db, await _driver(db, did))


async def _tell(db: AsyncSession, u: User, ntype: str, title_en: str, body_en: str, reason: str | None = None) -> None:
    """The driver's saved language (en default); en+ar pairs in app/i18n.py. The reason is the owner's own text."""
    lang = u.language if u.language in ("en", "ar") else "en"
    msg = localize(body_en, lang) + (f" {localize('Reason', lang)}: {reason}" if reason else "")
    await notify(db, u.id, ntype, localize(title_en, lang), msg)


@router.post("/drivers/{did}/subscription")
async def driver_subscription(did: str, request: Request, a: User = Depends(actor_dep), db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    action = str(b.get("action") or "")
    if action not in ("renew", "suspend", "activate", "change_plan"):
        _err(422, "INVALID_ACTION", "Action must be renew, suspend, activate or change_plan.")
    u = await _driver(db, did)
    p = u.driver_profile
    now = utcnow()
    plan = p.premium_plan
    if not plan:
        last = (await db.execute(select(DriverPremiumPayment.plan_key).where(DriverPremiumPayment.driver_id == u.id, DriverPremiumPayment.status == "paid")
                                 .order_by(DriverPremiumPayment.paid_at.desc()).limit(1))).scalar_one_or_none()
        plan = last
    days = None
    if action in ("renew", "activate") and b.get("days") not in (None, ""):
        try:
            days = int(b["days"])
        except (TypeError, ValueError):
            days = 0
        if not 1 <= days <= 365:
            _err(422, "INVALID_DAYS", "Days must be a whole number from 1 to 365.")
    period = 30 * PLANS[plan][0] if plan in PLANS else 30
    reason = str(b.get("reason") or "").strip()[:300]
    before = _subscription(p, [], now)["status"]
    details: dict = {"action": action, "before": before}
    if action == "renew":
        add = timedelta(days=days or period)
        if p.premium_suspended_at:
            p.premium_remaining_seconds = (p.premium_remaining_seconds or 0) + int(add.total_seconds())
        else:
            p.premium_until = max(p.premium_until or now, now) + add
            p.premium_notified_days = None
        details["days"] = add.days
    elif action == "suspend":
        if not reason:
            _err(422, "REASON_REQUIRED", "A reason is required to suspend a subscription.", field="reason")
        if p.premium_suspended_at:
            _err(409, "ALREADY_SUSPENDED", "The subscription is already suspended.")
        if not (p.premium_until and p.premium_until > now):
            _err(409, "NO_ACTIVE_SUBSCRIPTION", "The driver has no active subscription to suspend.")
        p.premium_remaining_seconds = int((p.premium_until - now).total_seconds())
        p.premium_suspended_at, p.premium_suspend_reason, p.premium_until = now, reason, now
        details["reason"] = reason
    elif action == "activate":
        if p.premium_suspended_at:
            p.premium_until = now + timedelta(seconds=p.premium_remaining_seconds or 0)
            p.premium_suspended_at = p.premium_suspend_reason = p.premium_remaining_seconds = None
        elif not (p.premium_until and p.premium_until > now):
            p.premium_until = now + timedelta(days=days or period)
            details["days"] = days or period
        p.premium_notified_days = None
    else:  # change_plan
        new = str(b.get("plan") or "")
        if new not in PLANS:
            _err(422, "PLAN_INVALID", "Unknown premium plan.", plans=list(PLANS))
        p.premium_plan = new
        details["plan"] = [plan, new]
    pcc_audit(db, a, f"DRIVER_SUBSCRIPTION_{action.upper()}", "user", u.id, reason or None,
              {**details, "pcc_actor": request.headers.get("x-phoenix-actor", "")[:100]})
    if action == "suspend":
        await _tell(db, u, "PREMIUM_SUSPENDED", "Your premium subscription was suspended", "Wasaly suspended your premium subscription.", reason)
    elif action == "activate" and before != "active":
        await _tell(db, u, "PREMIUM_ACTIVE", "Your premium subscription is active again", "You are a premium driver again.")
    await db.commit()
    command.emit("info", f"driver.subscription_{action}", f"Driver subscription: {action}", None, {"driver_id": u.id, **details})
    await db.refresh(u)
    await db.refresh(p)
    return await driver_full(db, u)
