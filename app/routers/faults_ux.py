"""Admin 'Faults & UX' (C-20261216-07): every fault with its PCC bank number, who, which device, the screen and the
last 30 steps before it; plus UX signals (time per screen, slow screens, repeated taps, abandoned flows).
No passwords, OTPs, card numbers, keys or message contents are stored; phones are masked in lists."""
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..deps import admin_user, super_admin_user
from ..models import AppErrorLog, AppEvent, User, utcnow
from ..services import command, error_bank
from ..services.audit import audit
from ..services.phoenix360 import pcc_call

router = APIRouter(prefix="/api/admin/faults-ux", tags=["faults-ux"])
TRAIL = 30


def mask(phone: str | None) -> str | None:
    p = phone or ""
    return p if len(p) < 7 else p[:4] + "*" * (len(p) - 7) + p[-3:]


def _screen(ctx) -> str | None:
    if isinstance(ctx, dict):
        for k in ("screen", "route", "path"):
            if ctx.get(k):
                return str(ctx[k])[:120]
    return None


@router.get("/faults")
async def faults(limit: int = Query(100, ge=1, le=300), offset: int = Query(0, ge=0), level: str | None = None,
                 q: str | None = None, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    stmt = select(AppErrorLog)
    if level:
        stmt = stmt.where(AppErrorLog.level == level)
    if q:
        stmt = stmt.where(AppErrorLog.source.ilike(f"%{q}%") | AppErrorLog.error_type.ilike(f"%{q}%") | AppErrorLog.message.ilike(f"%{q}%"))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(AppErrorLog.id.desc()).limit(limit).offset(offset))).scalars().all()
    uids = {r.user_id for r in rows if r.user_id}
    users = {u.id: u for u in (await db.execute(select(User).where(User.id.in_(uids)))).scalars()} if uids else {}
    items = []
    for r in rows:
        code = error_bank.app_code(r.source, r.error_type)
        u = users.get(r.user_id)
        trail_q = select(AppEvent).where(AppEvent.created_at <= r.created_at, AppEvent.created_at >= r.created_at - timedelta(minutes=15))
        if r.user_id:
            trail_q = trail_q.where(AppEvent.user_id == r.user_id)
        elif r.device_id:
            trail_q = trail_q.where(AppEvent.device_id == r.device_id)
        else:
            trail_q = None
        trail = []
        if trail_q is not None:
            ev = (await db.execute(trail_q.order_by(AppEvent.id.desc()).limit(TRAIL))).scalars().all()
            trail = [{"at": e.created_at.isoformat(), "event": e.name, "screen": e.screen} for e in reversed(ev)]
        ctx = r.context if isinstance(r.context, dict) else {}
        items.append({
            "id": r.id, "at": r.created_at.isoformat(), "level": r.level, "code": code,
            "error_no": (error_bank._BANK.get(code) or {}).get("error_no"), "source": r.source, "error_type": r.error_type,
            "message": r.message[:500],
            "user": {"id": u.id, "name": u.full_name, "role": str(u.role), "phone": mask(u.phone)} if u else None,
            "device": {"platform": r.platform, "model": r.model, "os": r.os_name, "os_version": r.os_version,
                       "app_version": r.app_version, "locale": r.locale, "device_id": r.device_id,
                       "screen_size": ctx.get("screen_size"), "network": ctx.get("network"), "battery": ctx.get("battery")},
            "screen": _screen(ctx) or (trail[-1]["screen"] if trail else None), "trail": trail})
    return {"total": total, "items": items}


async def ux_summary(db: AsyncSession, days: int) -> dict:
    a = utcnow() - timedelta(days=days)
    ev = (await db.execute(select(AppEvent.session_id, AppEvent.name, AppEvent.screen, AppEvent.props, AppEvent.client_ts,
                                  AppEvent.created_at).where(AppEvent.created_at >= a, AppEvent.session_id.is_not(None))
                           .order_by(AppEvent.session_id, AppEvent.id).limit(200000))).all()
    time_on: dict[str, float] = defaultdict(float)
    views: dict[str, int] = defaultdict(int)
    slow: dict[str, list[int]] = defaultdict(list)
    rage: dict[str, int] = defaultdict(int)
    taps: dict[str, int] = defaultdict(int)
    started: dict[str, set] = defaultdict(set)
    done: dict[str, set] = defaultdict(set)
    last: dict[str, tuple] = {}
    for sid, name, screen, props, cts, created in ev:
        t = cts or created
        p = props if isinstance(props, dict) else {}
        if name == "screen_view" and screen:
            prev = last.get(sid)
            if prev and 0 < (t - prev[1]).total_seconds() < 1800:
                time_on[prev[0]] += (t - prev[1]).total_seconds()
            last[sid] = (screen, t)
            views[screen] += 1
            if isinstance(p.get("load_ms"), (int, float)):
                slow[screen].append(int(p["load_ms"]))
        elif name == "rage_tap":
            rage[screen or "?"] += 1
        elif name == "screen_leave" and isinstance(p.get("taps"), int):
            taps[screen or "?"] += p["taps"]
        elif name == "flow_start" and p.get("flow"):
            started[str(p["flow"])].add(sid)
        elif name == "flow_done" and p.get("flow"):
            done[str(p["flow"])].add(sid)
    screens = [{"screen": s, "views": v, "avg_seconds": round(time_on[s] / v, 1) if v else 0, "taps": taps.get(s, 0),
                "rage_taps": rage.get(s, 0), "avg_load_ms": round(sum(slow[s]) / len(slow[s])) if slow.get(s) else None}
               for s, v in sorted(views.items(), key=lambda x: -x[1])[:60]]
    flows = [{"flow": f, "started": len(st), "finished": len(done[f] & st), "abandoned": len(st - done[f])}
             for f, st in sorted(started.items(), key=lambda x: -len(x[1]))]
    problems = sorted([{"screen": s, "rage_taps": n} for s, n in rage.items()], key=lambda x: -x["rage_taps"])[:3]
    return {"days": days, "screens": screens, "flows": flows, "top_ux_problems": problems,
            "slow_screens": sorted([x for x in screens if x["avg_load_ms"]], key=lambda x: -x["avg_load_ms"])[:5]}


@router.get("/ux")
async def ux(days: int = Query(7, ge=1, le=90), admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    return await ux_summary(db, days)


class BankEdit(BaseModel):
    cause: str | None = Field(default=None, max_length=1000)
    fix: str | None = Field(default=None, max_length=1000)
    user_action_en: str | None = Field(default=None, max_length=300)
    user_action_ar: str | None = Field(default=None, max_length=300)
    title_en: str | None = Field(default=None, max_length=200)
    title_ar: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, pattern="^(new|known|solved)$")


@router.patch("/bank/{error_no}")
async def edit_bank(error_no: str, body: BankEdit, admin: User = Depends(super_admin_user), db: AsyncSession = Depends(get_db)):
    """Edits a fault's texts in the PCC errors bank."""
    data = body.model_dump(exclude_none=True)
    st, j = await pcc_call("PATCH", f"/sys360/{command.SYSTEM_CODE}/errors/{error_no}", payload=data)
    if st not in (200, 201):
        raise HTTPException(503, {"code": "ERRORS_BANK_UNAVAILABLE", "message": "The PCC errors bank did not accept the change."})
    for code, e in error_bank._BANK.items():
        if e.get("error_no") == error_no:
            error_bank._BANK[code] = {**e, **data}
    audit(db, admin.id, "ERRORS_BANK_EDITED", "error", error_no, details={"fields": sorted(data)})
    await db.commit()
    return {"success": True, "data": j}


async def daily_summary(db: AsyncSession) -> None:
    """Daily PCC summary (C-20261216-07): new faults, top 5 faults by count, top 3 UX problems."""
    a = utcnow() - timedelta(days=1)
    rows = (await db.execute(select(AppErrorLog.source, AppErrorLog.error_type, func.count()).where(AppErrorLog.created_at >= a)
                             .group_by(AppErrorLog.source, AppErrorLog.error_type).order_by(func.count().desc()).limit(5))).all()
    older = {error_bank.app_code(s, t) for s, t in (await db.execute(select(AppErrorLog.source, AppErrorLog.error_type)
                                                                       .where(AppErrorLog.created_at < a).distinct())).all()}
    top = [{"code": error_bank.app_code(s, t), "count": n} for s, t, n in rows]
    ux = await ux_summary(db, 1)
    data = {"new_faults": [x["code"] for x in top if x["code"] not in older], "top_faults": top,
            "top_ux_problems": ux["top_ux_problems"], "slow_screens": ux["slow_screens"][:3]}
    command.emit("info", "faults_ux.daily", "Wasaly daily faults and UX summary", data=data)
