"""Daily user-experience sample (C-20261211-29).

The app asks once for consent (off until the user agrees; withdraw any time in Settings). With consent it uploads small
batches (screens, taps, rage taps, stuck UI, errors, logs, network, GPS track) merged here per user and Bahrain day.
Between 02:00 and 05:00 Bahrain the background job sends PCC one ux.daily event with 20 random consenting users of the
previous day. Never stored or sent: passwords, OTP codes, tokens, card numbers, message contents.
"""
import random
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..deps import current_user
from ..models import User, UxDay, utcnow
from ..services import command

router = APIRouter(prefix="/api/ux", tags=["ux"])
MAX_LOG = 2000
MAX_GPS = 2880
_SECRET = re.compile(r"(?i)(password|passcode|otp|token|secret|authorization|bearer)\S*|\b\d{13,19}\b")


def _day(dt=None) -> str:
    return (dt or utcnow()).astimezone(ZoneInfo(settings.timezone)).date().isoformat()


def _clean(v):
    if isinstance(v, str):
        return _SECRET.sub("[removed]", v)[:500]
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items() if not _SECRET.fullmatch(str(k) or "")}
    return v


class ConsentIn(BaseModel):
    consent: bool


@router.get("/consent")
async def get_consent(user: User = Depends(current_user)):
    return {"consent": user.ux_consent, "asked": user.ux_consent is not None}


@router.put("/consent")
async def set_consent(body: ConsentIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    user.ux_consent = body.consent
    await db.commit()
    return {"consent": user.ux_consent}


@router.post("/batch")
async def batch(body: dict, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Merge one batch from the app into today's record (ignored without consent)."""
    if not user.ux_consent:
        return {"ok": True, "stored": False}
    body = _clean(body)
    day = _day()
    row = (await db.execute(select(UxDay).where(UxDay.user_id == user.id, UxDay.day == day))).scalar_one_or_none()
    if not row:
        row = UxDay(user_id=user.id, day=day, data={})
        db.add(row)
    d = dict(row.data or {})
    for k in ("device", "os", "network"):
        if isinstance(body.get(k), dict):
            d[k] = {**(d.get(k) or {}), **body[k]}
    d["sessions"] = int(d.get("sessions") or 0) + int(body.get("sessions") or 0)
    d["gps"] = ((d.get("gps") or []) + list(body.get("gps") or []))[-MAX_GPS:]
    d["crashes"] = ((d.get("crashes") or []) + list(body.get("crashes") or []))[-200:]
    screens = {s["name"]: s for s in (d.get("screens") or []) if isinstance(s, dict) and s.get("name")}
    lines = sum(len(s.get("log") or []) for s in screens.values())
    for s in body.get("screens") or []:
        if not isinstance(s, dict) or not s.get("name"):
            continue
        cur = screens.setdefault(s["name"], {"name": s["name"], "views": 0, "seconds": 0, "taps": 0, "rage_taps": 0, "stuck": 0,
                                             "stuck_detail": [], "errors": [], "log": []})
        for k in ("views", "seconds", "taps", "rage_taps", "stuck"):
            cur[k] = int(cur.get(k) or 0) + int(s.get(k) or 0)
        cur["stuck_detail"] = (cur["stuck_detail"] + list(s.get("stuck_detail") or []))[-100:]
        cur["errors"] = (cur["errors"] + list(s.get("errors") or []))[-100:]
        room = max(0, MAX_LOG - lines)
        new = list(s.get("log") or [])[:room]
        lines += len(new)
        cur["log"] = cur["log"] + new
    d["screens"] = list(screens.values())
    row.data = d
    await db.commit()
    return {"ok": True, "stored": True}


async def daily_send(db: AsyncSession) -> None:
    """02:00-05:00 Bahrain (called from the night window): one ux.daily event with 20 random consenting users of yesterday."""
    day = _day(utcnow() - timedelta(days=1))
    rows = (await db.execute(select(UxDay, User).join(User, User.id == UxDay.user_id)
                             .where(UxDay.day == day, UxDay.sent.is_(False), User.ux_consent.is_(True)))).all()
    if not rows:
        return
    from ..services import phoenix360 as P
    pick = random.sample(rows, min(20, len(rows)))
    users = []
    for row, u in pick:
        try:
            tenant = await P.tenant_ref_for(db, u)
        except Exception:  # noqa: BLE001
            tenant = None
        d = row.data or {}
        users.append({"consent": True,
                      "account": {"id": str(u.id), "name": u.full_name, "role": str(u.role), "tenant_id": tenant, "plan": None,
                                  "created_at": u.created_at.isoformat() if u.created_at else None, "language": getattr(u, "language", None) or "en"},
                      "device": d.get("device") or {}, "os": d.get("os") or {}, "network": d.get("network") or {},
                      "gps": d.get("gps") or [], "screens": d.get("screens") or [], "sessions": d.get("sessions") or 0,
                      "crashes": d.get("crashes") or []})
    for row, _ in rows:
        row.sent = True
    await db.commit()
    command.emit("info", "ux.daily", "UX sample", data={"day": day, "users": users})


async def cleanup(db: AsyncSession) -> None:
    """Keep 14 days locally (PCC keeps the sample 90 days)."""
    from sqlalchemy import delete
    await db.execute(delete(UxDay).where(UxDay.day < _day(utcnow() - timedelta(days=14))))
