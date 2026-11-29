"""Super-admin stress test (synthetic orders through every stage). See app/services/stress_test.py."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..deps import super_admin_user
from ..models import StressTestRun, User
from ..serializers import dt
from ..services import stress_test as svc
from ..services.audit import audit

router = APIRouter(prefix="/api/admin/stress-tests", tags=["admin"])


class StartIn(BaseModel):
    size: int
    mode: Literal["burst", "ramp"] = "burst"
    service_key: str | None = None


def _summary(r: StressTestRun) -> dict:
    res = r.result or {}
    return {"id": r.id, "status": r.status, "size": r.size, "mode": r.mode, "started_at": dt(r.started_at), "finished_at": dt(r.finished_at),
            "abort_reason": r.abort_reason, "totals": res.get("totals"), "breaking_point": res.get("breaking_point"), "cleanup": res.get("cleanup")}


@router.post("", status_code=201)
async def start(body: StartIn, admin: User = Depends(super_admin_user), db: AsyncSession = Depends(get_db)):
    st = await svc.start(db, admin, body.size, body.mode, body.service_key)
    audit(db, admin.id, "STRESS_TEST_START", "stress_test", st.run_id, details={"size": body.size, "mode": body.mode})
    await db.commit()
    return {"id": st.run_id, "status": "RUNNING", "size": st.size, "mode": st.mode, "started_at": st.started_at.isoformat()}


@router.get("")
async def history(admin: User = Depends(super_admin_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(StressTestRun).order_by(StressTestRun.id.desc()).limit(20))).scalars().all()
    live = svc.current()
    items = []
    for r in rows:
        s = _summary(r)
        if live and live.run_id == r.id:
            v = live.view()
            s.update(status=v["status"], totals=v["totals"], breaking_point=v.get("breaking_point"), cleanup=v["cleanup"])
        items.append(s)
    return {"items": items}


@router.get("/{run_id}")
async def status(run_id: int, admin: User = Depends(super_admin_user), db: AsyncSession = Depends(get_db)):
    live = svc.current()
    if live and live.run_id == run_id:
        return live.view()
    r = await db.get(StressTestRun, run_id)
    if not r:
        raise HTTPException(404, {"code": "STRESS_NOT_FOUND", "message": "Stress test not found."})
    v = dict(r.result or {})
    v.update(id=r.id, status=r.status, size=r.size, mode=r.mode, started_at=dt(r.started_at), finished_at=dt(r.finished_at))
    if r.abort_reason:
        v["abort_reason"] = r.abort_reason
    v.setdefault("current_stage", None)
    v.setdefault("progress", {"done": 0, "total": 0})
    v.setdefault("stages", [])
    v.setdefault("totals", {"ok": 0, "failed": 0, "error_codes": {}})
    v.setdefault("server", {"cpu_peak_pct": 0, "mem_peak_pct": 0, "db_pool_peak": 0, "load_peak": 0})
    v.setdefault("cleanup", {"status": "FAILED" if r.status == "FAILED" else "DONE", "deleted_rows": 0})
    return v


@router.post("/{run_id}/stop")
async def stop(run_id: int, admin: User = Depends(super_admin_user), db: AsyncSession = Depends(get_db)):
    live = svc.current()
    if not live or live.run_id != run_id:
        if not await db.get(StressTestRun, run_id):
            raise HTTPException(404, {"code": "STRESS_NOT_FOUND", "message": "Stress test not found."})
        return {"status": "ABORTED"}  # already finished: nothing to stop
    await svc.stop(live)
    audit(db, admin.id, "STRESS_TEST_STOP", "stress_test", run_id)
    await db.commit()
    return {"status": "ABORTED"}
