"""Public user profile (C-20261213-02): https://wasaly.phoenixsystems.online/u/{pid}, pid = Phoenix ID sub.

Viewable without sign-in. Public by default (owner order), with per-field toggles; only what the user switched on is shown.
Never shown unless switched on: phone. Never shown at all: e-mail, address, IDs, balances, history.
Off -> {"status": "private"} (the page says "Profile is private", HTTP 200, noindex). Unknown pid -> 404.
Rate-limited and cached 60 s.
"""
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..deps import current_user
from ..models import Merchant, User
from ..services.ratelimit import limit

router = APIRouter(prefix="/api", tags=["public-profile"])
# field -> default when the user never changed it
FIELDS = {"photo": True, "business": True, "services": True, "ratings": True, "phone": False, "search_visible": False}
_cache: dict[str, tuple[float, dict]] = {}


def _fields(u: User) -> dict:
    return {**FIELDS, **{k: bool(v) for k, v in (u.public_fields or {}).items() if k in FIELDS}}


@router.get("/public/profile/{pid}", dependencies=[Depends(limit("public_profile", 60, 60))])
async def public_profile(pid: str, db: AsyncSession = Depends(get_db)):
    pid = pid.strip()[:64]
    hit = _cache.get(pid)
    if hit and time.time() - hit[0] < 60:
        if hit[1].get("status") == "not_found":
            raise HTTPException(404, {"code": "PROFILE_NOT_FOUND", "message": "Profile not found."})
        return hit[1]
    u = (await db.execute(select(User).where(User.phoenix_sub == pid))).scalar_one_or_none()
    if not u or u.account_status in ("DELETED", "deleted"):
        _cache[pid] = (time.time(), {"status": "not_found"})
        raise HTTPException(404, {"code": "PROFILE_NOT_FOUND", "message": "Profile not found."})
    if not u.public_profile:
        out = {"status": "private", "index": False}
    else:
        f = _fields(u)
        out = {"status": "ok", "index": f["search_visible"], "name": u.full_name, "role": str(u.role).lower(),
               "member_since": u.created_at.date().isoformat() if u.created_at else None}
        if f["photo"] and u.profile_photo:
            from ..security import create_file_token
            out["photo_url"] = f"{settings.public_url.rstrip('/')}/api/files/download/{create_file_token(u.profile_photo, minutes=10)}"
        if f["business"]:
            from ..services.store_slug import store_url
            ms = (await db.execute(select(Merchant).where(Merchant.pid_user_id == pid, Merchant.is_active.is_(True)).limit(3))).scalars().all()
            out["businesses"] = [{"name": m.name, "url": store_url(m) if m.slug else None,
                                  "business_type": (m.onboarding or {}).get("business_type")} for m in ms]
        if f["services"]:
            out["services"] = ["rides" if str(u.role).lower() == "driver" else "customer"]
        if f["ratings"]:
            from .ratings import stats_for
            st = await stats_for(db, u)
            out["rating"] = {"avg": st.get("rating_avg"), "count": st.get("ratings_count")}
        if f["phone"] and u.phone:
            out["phone"] = u.phone
    _cache[pid] = (time.time(), out)
    return out


class PublicIn(BaseModel):
    public: bool | None = None
    fields: dict[str, bool] | None = None


@router.get("/me/public-profile")
async def my_public(user: User = Depends(current_user)):
    base = settings.public_url.rstrip("/")
    return {"public": user.public_profile, "fields": _fields(user),
            "url": f"{base}/u/{user.phoenix_sub}" if user.phoenix_sub else None}


@router.put("/me/public-profile")
async def set_public(body: PublicIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if body.public is not None:
        user.public_profile = body.public
    if body.fields:
        user.public_fields = {**(user.public_fields or {}), **{k: bool(v) for k, v in body.fields.items() if k in FIELDS}}
    await db.commit()
    if user.phoenix_sub:
        _cache.pop(user.phoenix_sub, None)
    return await my_public(user)
