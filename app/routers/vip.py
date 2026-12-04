"""Wasaly VIP: driver application (photos -> AI + fraud checks), status, and the admin review queue."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..deps import admin_user, driver_user
from ..models import DriverProfile, UploadedFile, User, VipApplication, VipReport, utcnow
from ..security import create_file_token
from ..services import settings_service
from ..services import vip as V
from ..services.audit import audit
from ..services.files import assert_owned

router = APIRouter(prefix="/api/driver/vip", tags=["vip"])
admin_router = APIRouter(prefix="/api/admin/vip", tags=["admin-vip"])


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


def _app(a: VipApplication | None, admin: bool = False) -> dict | None:
    if not a:
        return None
    out = {"id": a.id, "status": a.status, "reason_codes": a.reason_codes or [], "fraud": a.fraud, "is_luxury": a.is_luxury,
           "declared": a.declared, "created_at": a.created_at.isoformat() if a.created_at else None,
           "decided_at": a.decided_at.isoformat() if a.decided_at else None}
    if admin:
        out.update(driver_id=a.driver_id, ai_result=a.ai_result, captured_in_app=a.captured_in_app,
                   photos={k: {"file_key": v, "token": create_file_token(v)} for k, v in (a.photos or {}).items()})
    return out


async def _profile(db, user: User) -> DriverProfile:
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == user.id))).scalar_one_or_none()
    if not p:
        err(403, "DRIVER_ONLY", "Only drivers can use this.")
    return p


@router.get("")
async def vip_status(user: User = Depends(driver_user), db: AsyncSession = Depends(get_db)):
    p = await _profile(db, user)
    s = await settings_service.get_all(db)
    v, decl = await V.declared(db, user)
    last = (await db.execute(select(VipApplication).where(VipApplication.driver_id == user.id).order_by(VipApplication.id.desc()).limit(1))).scalar_one_or_none()
    blocked = p.vip_blocked_until if p.vip_blocked_until and p.vip_blocked_until > utcnow() else None
    year_ok = bool(v and int(v.year or 0) >= int(s["vip_min_year"]))
    return {"status": p.vip_status or "NONE", "reason": p.vip_reason, "luxury": bool(p.vip_luxury), "vehicle": decl,
            "eligible_for_trips": V.eligible(p), "premium_until": p.premium_until.isoformat() if p.premium_until else None,
            "requirements": {"min_year": int(s["vip_min_year"]), "size": "midsize_or_larger", "photos": list(V.PHOTO_KINDS),
                             "fee": s["vip_fee"], "driver_share": s["vip_driver_share"], "new_model_fee": s["vip_new_model_fee"]},
            "can_apply": bool(v) and year_ok and not blocked and (p.vip_status or "NONE") not in ("APPROVED", "REVIEW", "PENDING"),
            "year_ok": year_ok, "blocked_until": blocked.isoformat() if blocked else None, "last_application": _app(last)}


class ApplyIn(BaseModel):
    photos: dict[str, str] = Field(description="kind -> file_key; kinds: front, back, left, right, interior_front, interior_back")
    captured_in_app: bool = False


@router.post("/apply", status_code=201)
async def vip_apply(body: ApplyIn, user: User = Depends(driver_user), db: AsyncSession = Depends(get_db)):
    p = await _profile(db, user)
    v, decl = await V.declared(db, user)
    if not v:
        err(409, "VEHICLE_REQUIRED", "Register your car first.")
    if p.vip_blocked_until and p.vip_blocked_until > utcnow():
        err(409, "VIP_BLOCKED", "Too many rejected requests. Try again later.", until=p.vip_blocked_until.isoformat())
    if (p.vip_status or "") in ("APPROVED", "REVIEW", "PENDING"):
        err(409, "VIP_ALREADY_REQUESTED", "You already have an approved or pending Wasaly VIP request.")
    missing = [k for k in V.PHOTO_KINDS if not body.photos.get(k)]
    if missing:
        err(422, "VIP_PHOTOS_REQUIRED", "Take all the car photos.", missing=missing)
    fresh = True
    for k in V.PHOTO_KINDS:
        await assert_owned(db, user.id, body.photos[k])
        f = await db.get(UploadedFile, body.photos[k])
        if not f or not f.created_at or utcnow() - f.created_at > timedelta(minutes=30):
            fresh = False  # live capture: photos must be taken during this request
    a = VipApplication(driver_id=user.id, vehicle_id=v.id, declared=decl, photos={k: body.photos[k] for k in V.PHOTO_KINDS},
                       captured_in_app=body.captured_in_app and fresh, status="PENDING", created_at=utcnow())
    db.add(a)
    await db.flush()
    await V.check(db, a)
    await V.apply_decision(db, a)
    await db.commit()
    return _app(a)


# ---------------------------------------------------------------- admin ----------
@admin_router.get("/applications")
async def admin_list(status: str | None = "REVIEW", user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    q = select(VipApplication).order_by(VipApplication.id.desc()).limit(200)
    if status:
        q = q.where(VipApplication.status == status.upper())
    rows = (await db.execute(q)).scalars().all()
    names = {u.id: u.full_name for u in (await db.execute(select(User).where(User.id.in_({r.driver_id for r in rows} or {0})))).scalars()}
    return {"items": [{**_app(r, admin=True), "driver_name": names.get(r.driver_id)} for r in rows]}


class DecideIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=300)


@admin_router.post("/applications/{app_id}/decide")
async def admin_decide(app_id: int, body: DecideIn, user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    a = await db.get(VipApplication, app_id)
    if not a:
        err(404, "NOT_FOUND", "Application not found.")
    a.status = "APPROVED" if body.approve else "REJECTED"
    a.decided_by, a.decided_at = user.id, utcnow()
    if not body.approve and not a.reason_codes:
        a.reason_codes = ["REJECTED_BY_ADMIN"]
    audit(db, user.id, "VIP_DECIDED", "vip_application", a.id, f"{a.status} {body.note or ''}".strip())
    await V.apply_decision(db, a)
    await db.commit()
    return _app(a, admin=True)


@admin_router.post("/drivers/{driver_id}/reinstate")
async def admin_reinstate(driver_id: int, user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == driver_id))).scalar_one_or_none()
    if not p or p.vip_status != "SUSPENDED":
        err(409, "VIP_NOT_SUSPENDED", "This driver is not suspended from Wasaly VIP.")
    p.vip_status, p.vip_reason = "APPROVED", None
    audit(db, user.id, "VIP_REINSTATED", "user", driver_id, None)
    await db.commit()
    return {"ok": True}


@admin_router.get("/reports")
async def admin_reports(user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(VipReport).order_by(VipReport.id.desc()).limit(200))).scalars().all()
    return {"items": [{"id": r.id, "driver_id": r.driver_id, "order_id": r.order_id, "tags": r.tags, "created_at": r.created_at.isoformat()} for r in rows]}
