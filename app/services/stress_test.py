"""Admin stress test: synthetic orders driven through the real endpoint functions, with a safety monitor and a full cleanup.

Runs inside the single API worker (no extra process, container or replica). Everything created carries is_test=true.
"""
import asyncio
import logging
import os
import re
import time
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..constants import AccountStatus, OfferStatus, Role
from ..database import Base, SessionLocal, engine
from ..models import DriverProfile, DriverServiceArea, DriverWorkSession, OrderOffer, StressTestRun, User, Vehicle, utcnow
from ..schemas import ArrivedIn, DriverLocationIn, OrderCreateIn, StartTripIn
from .geo import find_area
from .test_ctx import is_test_ctx

log = logging.getLogger("stress_test")

STAGES = ["create", "accept", "arrived", "picked_up", "in_transit", "completed"]
RAMP_STEPS = [10, 50, 100, 250, 500, 1000]
SIZES = (10, 100, 1000)
MANAMA = (26.2285, 50.5860)  # fixed pickup point; test drivers belong to the service area that covers it
TZ = ZoneInfo("Asia/Bahrain")

CPU_LIMIT, CPU_SECONDS = 90.0, 10
MEM_LIMIT = 85.0
POOL_SECONDS = 5
ERROR_RATE_ABORT = 0.20
RAMP_ERROR_RATE, RAMP_P95_MS = 0.05, 5000
SETUP_FAIL_RATE = 0.05


def in_window(now=None) -> bool:
    h = (now or utcnow()).astimezone(TZ).hour
    return 2 <= h < 5


def pct(vals: list[float], p: float) -> int:
    if not vals:
        return 0
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(len(s) * p / 100 - 1e-9))] if p < 100 else s[-1])


class State:
    """Live view of the current run (the DB row only gets snapshots)."""

    def __init__(self, run_id: int, size: int, mode: str, started_at, service_key: str | None):
        self.run_id, self.size, self.mode, self.started_at, self.service_key = run_id, size, mode, started_at, service_key
        self.status = "RUNNING"
        self.finished_at = None
        self.abort_reason: str | None = None
        self.current_stage: str | None = None
        self.done = 0
        self.total = 0
        self.stage_data: dict[str, dict] = {}
        self.steps: list[dict] = []
        self.ok = 0
        self.failed = 0
        self.codes: dict[str, int] = {}
        self.cpu_peak = self.mem_peak = self.load_peak = 0.0
        self.pool_peak = 0
        self.breaking: dict | None = None
        self.cleanup = {"status": "PENDING", "deleted_rows": 0}
        self.setup = {"status": "PENDING", "done": 0, "total": 0, "duration_ms": 0, "errors": {}}
        self.concurrency = max(1, settings.db_pool_size - 2)  # the real app always keeps >= 2 pooled connections
        self.stop = asyncio.Event()
        self.settled = asyncio.Event()  # set when the status is final (cleanup may still run)
        self.task: asyncio.Task | None = None
        self.monitor: asyncio.Task | None = None

    def add_result(self, stage: str, ok: bool, ms: float, code: str | None, sample: dict | None = None) -> None:
        d = self.stage_data.setdefault(stage, {"ok": 0, "failed": 0, "ms": [], "t0": time.monotonic(), "t1": time.monotonic()})
        if not ok and sample is not None and len(d.setdefault("samples", [])) < 5:
            d["samples"].append(sample)
        d["ok" if ok else "failed"] += 1
        d["ms"].append(ms)
        d["t1"] = time.monotonic()
        self.done += 1
        if ok:
            self.ok += 1
        else:
            self.failed += 1
            self.codes[code or "UNKNOWN"] = self.codes.get(code or "UNKNOWN", 0) + 1

    def stages_view(self) -> list[dict]:
        out = []
        for s in STAGES:
            d = self.stage_data.get(s)
            if not d:
                continue
            span = max(d["t1"] - d["t0"], 0.001)
            out.append({"stage": s, "ok": d["ok"], "failed": d["failed"], "p50_ms": pct(d["ms"], 50), "p95_ms": pct(d["ms"], 95),
                        "max_ms": pct(d["ms"], 100), "rps": round((d["ok"] + d["failed"]) / span, 1), "samples": list(d.get("samples", []))})
        return out

    def view(self) -> dict:
        v = {"id": self.run_id, "status": self.status, "size": self.size, "mode": self.mode, "started_at": self.started_at.isoformat(),
             "finished_at": self.finished_at.isoformat() if self.finished_at else None, "current_stage": self.current_stage,
             "progress": {"done": self.done, "total": self.total}, "stages": self.stages_view(),
             "totals": {"ok": self.ok, "failed": self.failed, "error_codes": dict(self.codes)},
             "server": {"cpu_peak_pct": round(self.cpu_peak, 1), "mem_peak_pct": round(self.mem_peak, 1), "db_pool_peak": self.pool_peak,
                        "load_peak": round(self.load_peak, 2)},
             "cleanup": dict(self.cleanup), "steps": self.steps, "setup": dict(self.setup),
             "effective_concurrency": self.concurrency}
        if self.abort_reason:
            v["abort_reason"] = self.abort_reason
        if self.breaking:
            v["breaking_point"] = self.breaking
        return v


_state: State | None = None


def current() -> State | None:
    return _state


def is_running() -> bool:
    return _state is not None and (_state.task is not None and not _state.task.done() or _state.cleanup["status"] == "PENDING")


# ---------------- server monitor ----------------
def _cpu_times() -> tuple[float, float]:
    with open("/proc/stat") as f:
        p = [float(x) for x in f.readline().split()[1:]]
    return sum(p), p[3] + (p[4] if len(p) > 4 else 0)  # total, idle+iowait


def _mem_pct() -> float:
    m: dict[str, float] = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            m[k] = float(v.split()[0])
    return 100.0 * (1 - m["MemAvailable"] / m["MemTotal"])


def _pool_used() -> tuple[int, int]:
    pool = engine.pool
    try:
        cap = pool.size() + max(pool._max_overflow, 0)  # noqa: SLF001
        return pool.checkedout(), cap
    except Exception:  # noqa: BLE001
        return 0, 0


async def _monitor(st: State) -> None:
    """1 s samples. Aborts the run on: CPU > 90 % for 10 s, memory > 85 %, DB pool exhausted for 5 s, error rate > 20 %."""
    try:
        t_prev, i_prev = _cpu_times()
    except Exception:  # noqa: BLE001
        t_prev = i_prev = 0.0
    hot = full = 0
    while not st.stop.is_set():
        await asyncio.sleep(1)
        try:
            t, i = _cpu_times()
            cpu = 100.0 * (1 - (i - i_prev) / max(t - t_prev, 1e-9))
            t_prev, i_prev = t, i
            mem = _mem_pct()
            load = os.getloadavg()[0]
        except Exception:  # noqa: BLE001
            cpu = mem = load = 0.0
        used, cap = _pool_used()
        st.cpu_peak, st.mem_peak, st.load_peak, st.pool_peak = max(st.cpu_peak, cpu), max(st.mem_peak, mem), max(st.load_peak, load), max(st.pool_peak, used)
        hot = hot + 1 if cpu > CPU_LIMIT else 0
        full = full + 1 if cap and used >= cap else 0
        calls = st.ok + st.failed
        reason = None
        if hot >= CPU_SECONDS:
            reason = "CPU_OVER_90_PCT_FOR_10S"
        elif mem > MEM_LIMIT:
            reason = "MEMORY_OVER_85_PCT"
        elif full >= POOL_SECONDS:
            reason = "DB_POOL_EXHAUSTED_5S"
        elif calls >= 20 and st.failed / calls > ERROR_RATE_ABORT and st.mode == "burst":
            reason = "ERROR_RATE_OVER_20_PCT"
        if reason:
            st.abort_reason = reason
            st.stop.set()
            if st.task:
                st.task.cancel()
            return


# ---------------- synthetic data ----------------
class SetupFailed(Exception):
    pass


BATCH = 50  # rows per setup statement group, strictly one batch at a time (the runner must not starve the API of DB connections)


def _setup_code(e: BaseException) -> str:
    return "SETUP_" + _code(e)


async def _setup(st: State, run_id: int, step: int, n: int, area_id: int) -> list[tuple[int, int]]:
    """Phase 'setup' (not part of any stage result): n customers + n approved drivers (vehicle, service area, already online in LIVE mode
    at the test point) created with bulk inserts in small sequential batches. Returns [(customer_id, driver_id)]."""
    t0 = time.monotonic()
    st.setup = {"status": "RUNNING", "done": 0, "total": n, "duration_ms": 0, "errors": {}}
    st.current_stage = "setup"
    pairs: list[tuple[int, int]] = []
    failed = 0
    expiry = date.today() + timedelta(days=365)
    now = utcnow()
    for lo in range(0, n, BATCH):
        idx = range(lo, min(n, lo + BATCH))
        try:
            async with SessionLocal() as db:
                cs = [User(full_name=f"TEST-Customer-{i}", phone=f"TEST-C{run_id}-{step}-{i}"[:20], password_hash="!", role=Role.CUSTOMER,
                           account_status=AccountStatus.APPROVED, is_test=True, kyc_level="verified_plus", language="en") for i in idx]
                ds = [User(full_name=f"TEST-Driver-{i}", phone=f"TEST-D{run_id}-{step}-{i}"[:20], password_hash="!", role=Role.DRIVER,
                           account_status=AccountStatus.APPROVED, is_test=True, kyc_level="verified_plus", language="en", location_consent=True) for i in idx]
                db.add_all(cs + ds)
                await db.flush()
                db.add_all([DriverProfile(user_id=d.id, license_number_encrypted="TEST", license_expiry_date=expiry, driver_status=AccountStatus.APPROVED,
                                          is_online=True, mode="LIVE", last_lat=MANAMA[0], last_lng=MANAMA[1]) for d in ds])
                db.add_all([Vehicle(driver_id=d.id, make="TEST", model="TEST", year=2022, color="TEST", plate_number=f"T{run_id}-{step}-{i}"[:20],
                                    passenger_capacity=4, vehicle_status=AccountStatus.APPROVED, photos={}) for i, d in zip(idx, ds, strict=True)])
                db.add_all([DriverServiceArea(driver_id=d.id, service_area_id=area_id) for d in ds])
                db.add_all([DriverWorkSession(driver_id=d.id, online_at=now) for d in ds])
                await db.commit()
                pairs += [(c.id, d.id) for c, d in zip(cs, ds, strict=True)]
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            failed += len(idx)
            c = _setup_code(e)
            st.setup["errors"][c] = st.setup["errors"].get(c, 0) + len(idx)
        st.setup["done"] = min(n, lo + BATCH)
        st.setup["duration_ms"] = round((time.monotonic() - t0) * 1000)
    if pairs:  # readiness probe: a synthetic driver must pass the same checks as a real one (approved, vehicle, online, in the service area)
        from .dispatch import work_blockers
        async with SessionLocal() as db:
            probe = await db.get(User, pairs[0][1])
            why = work_blockers(probe) if probe else ["DRIVER_MISSING"]
            if why or not probe.driver_profile.is_online or probe.vehicle.vehicle_class != "STANDARD":
                st.setup["errors"]["DRIVER_NOT_READY"] = n
                log.error("stress setup: synthetic driver not ready: %s", why)
                failed = n
    st.setup["status"] = "FAILED" if failed > n * SETUP_FAIL_RATE else "DONE"
    if st.setup["status"] == "FAILED":
        raise SetupFailed()
    return pairs


def _code(e: BaseException) -> str:
    """Stable UPPER_SNAKE code: the API error code when there is one, else the exception class without Python naming noise."""
    if isinstance(e, HTTPException):
        d = e.detail
        if isinstance(d, dict) and d.get("code"):
            return str(d["code"])
        return f"HTTP_{e.status_code}"
    name = type(e).__name__
    if isinstance(e, asyncio.TimeoutError) or "timeout" in name.lower():
        return "TIMEOUT"
    from sqlalchemy.exc import DBAPIError, SQLAlchemyError
    if isinstance(e, DBAPIError):  # never split class names into letters: DB errors have their own stable codes
        pg = str(getattr(e.orig, "sqlstate", None) or getattr(getattr(e.orig, "__cause__", None), "sqlstate", None) or "")
        if pg.startswith("23"):
            return "DB_CONSTRAINT"
        if pg in ("55P03", "40P01", "40001", "57014"):
            return "DB_LOCK_TIMEOUT"
        return "DB_ERROR"
    if isinstance(e, SQLAlchemyError):
        return "DB_ERROR"
    name = re.sub(r"(Error|Exception)$", "", name) or name
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper() or "UNKNOWN"


async def _timed(st: State, stage: str, sem: asyncio.Semaphore, fn, ctx: dict | None = None) -> tuple[bool, object]:
    async with sem:
        t0 = time.perf_counter()
        try:
            r = await fn()
            ok, out, code = True, r, None
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # noqa: BLE001
            ok, out, code = False, e, _code(e)
            log.error("stress %s failed (%s) ctx=%s", stage, code, ctx, exc_info=e)
        sample = None if ok else {**(ctx or {}), "code": code, "message": (str(getattr(out, "orig", None) or out) or type(out).__name__)[:300]}
        st.add_result(stage, ok, (time.perf_counter() - t0) * 1000, code, sample)
        return ok, out


async def _as(user_id: int, fn):
    """Runs fn(user, db) in its own session, exactly like one request."""
    async with SessionLocal() as db:
        u = await db.get(User, user_id)
        return await fn(u, db)


async def _step(st: State, run_id: int, step_no: int, n: int, area_id: int) -> dict:
    from ..routers import driver as drv
    from ..routers import orders as ords
    st.stage_data = {}
    st.total = n * len(STAGES)
    st.done = 0
    pairs = await _setup(st, run_id, step_no, n, area_id)
    n = len(pairs)
    sem = asyncio.Semaphore(st.concurrency)  # all tasks are released together; the semaphore decides how many hit the DB at once

    alive = list(range(n))  # indexes still progressing
    order_ids: dict[int, int] = {}

    async def run_stage(stage: str, make):
        nonlocal alive
        st.current_stage = stage
        st.stage_data[stage] = {"ok": 0, "failed": 0, "ms": [], "t0": time.monotonic(), "t1": time.monotonic()}
        results = await asyncio.gather(*[_timed(st, stage, sem, make(i), {"order_id": order_ids.get(i), "driver_id": pairs[i][1]}) for i in alive])
        alive = [i for i, (ok, _) in zip(alive, results, strict=True) if ok]
        return results

    def create(i: int):
        async def f():
            cid, did = pairs[i]
            body = OrderCreateIn(service_type="PERSON", passenger_count=1, pickup_address="TEST pickup", pickup_latitude=MANAMA[0] + i * 1e-6,
                                 pickup_longitude=MANAMA[1], destination_address="TEST destination", destination_latitude=MANAMA[0] + 0.03,
                                 destination_longitude=MANAMA[1] + 0.02, preferred_driver_id=did, choose_driver=False,
                                 client_request_id=f"TEST-{run_id}-{step_no}-{i}")
            r = await _as(cid, lambda u, db: ords.create_order(body, u, db))
            order_ids[i] = r["id"]
        return f

    def accept(i: int):
        async def f():
            async def g(u, db):
                oid = None
                for _ in range(50):  # the offer is written by dispatch: wait for it (max 5 s)
                    oid = (await db.execute(select(OrderOffer.id).where(OrderOffer.order_id == order_ids[i], OrderOffer.driver_id == u.id,
                                                                        OrderOffer.offer_status == OfferStatus.PENDING))).scalars().first()
                    if oid is not None:
                        break
                    await db.rollback()
                    await asyncio.sleep(0.1)
                if oid is None:
                    raise HTTPException(404, {"code": "OFFER_NOT_FOUND"})
                return await drv.accept_offer(oid, u, db)
            await _as(pairs[i][1], g)
        return f

    def arrived(i: int):
        async def f():
            await _as(pairs[i][1], lambda u, db: drv.on_the_way(order_ids[i], u, db))
            await _as(pairs[i][1], lambda u, db: drv.arrived_at_pickup(order_ids[i], u, db))
        return f

    def picked(i: int):
        async def f():
            await _as(pairs[i][1], lambda u, db: drv.start_trip(order_ids[i], StartTripIn(), u, db))
        return f

    def transit(i: int):
        async def f():
            body = DriverLocationIn(lat=MANAMA[0] + 0.015, lng=MANAMA[1] + 0.01, speed_kmh=40, heading=45)
            await _as(pairs[i][1], lambda u, db: drv.driver_location(body, u, db))
        return f

    def complete(i: int):
        async def f():
            await _as(pairs[i][1], lambda u, db: drv.arrived_at_destination(order_ids[i], ArrivedIn(), u, db))
        return f

    for stage, mk in (("create", create), ("accept", accept), ("arrived", arrived), ("picked_up", picked), ("in_transit", transit), ("completed", complete)):
        await run_stage(stage, mk)
    allms = [x for d in st.stage_data.values() for x in d["ms"]]
    calls = sum(d["ok"] + d["failed"] for d in st.stage_data.values())
    fails = sum(d["failed"] for d in st.stage_data.values())
    return {"step_size": n, "ok": calls - fails, "failed": fails, "error_rate": round(fails / calls, 4) if calls else 0.0,
            "p95_ms": pct(allms, 95), "stages": st.stages_view()}


# ---------------- cleanup ----------------
def _conds() -> dict:
    """For every table: SQL condition selecting the rows that belong to test users/orders (via FK chains)."""
    memo: dict = {}
    md = Base.metadata

    def cond(t, visiting):
        if t.name in ("users", "orders"):
            return t.c.is_test.is_(True)
        if t.name in memo:
            return memo[t.name]
        if t.name in visiting:
            return None
        visiting = visiting | {t.name}
        parts = []
        for fk in t.foreign_keys:
            parent = fk.column.table
            if parent is t:
                continue
            pc = cond(parent, visiting)
            if pc is not None:
                parts.append(fk.parent.in_(select(fk.column).where(pc)))
        memo[t.name] = or_(*parts) if parts else None
        return memo[t.name]

    return {t.name: (t, cond(t, frozenset())) for t in md.sorted_tables}


async def cleanup() -> dict:
    """Batch-deletes every is_test row, children first. FK cycles are broken by nulling nullable FKs of the test rows; tables are retried for up to 6 passes."""
    deleted, failed = 0, False
    conds = _conds()
    async with SessionLocal() as db:
        for tname in ("orders", "users"):
            t, c = conds[tname]
            for col in t.columns:
                if col.foreign_keys and col.nullable:
                    try:
                        async with db.begin_nested():
                            await db.execute(update(t).where(c).values({col.name: None}))
                    except Exception:  # noqa: BLE001
                        log.debug("null-out skipped %s.%s", tname, col.name)
        await db.commit()
    order = [n for n in reversed([t.name for t in Base.metadata.sorted_tables]) if n not in ("users", "orders")] + ["orders", "users"]
    order = [n for n in order if conds[n][1] is not None]
    pending = list(order)
    for _ in range(6):
        retry = []
        for name in pending:
            t, c = conds[name]
            pk = list(t.primary_key.columns)
            try:
                while True:
                    async with SessionLocal() as db:
                        if len(pk) == 1:
                            ids = (await db.execute(select(pk[0]).where(c).limit(500))).scalars().all()
                            if not ids:
                                break
                            r = await db.execute(delete(t).where(pk[0].in_(ids)))
                        else:
                            r = await db.execute(delete(t).where(c))
                        await db.commit()
                        deleted += r.rowcount or 0
                        if len(pk) != 1:
                            break
            except IntegrityError:
                retry.append(name)
            except Exception:  # noqa: BLE001
                log.exception("stress cleanup failed on %s", name)
                retry.append(name)
        pending = retry
        if not pending:
            break
    failed = bool(pending)
    return {"status": "FAILED" if failed else "DONE", "deleted_rows": deleted}


# ---------------- run ----------------
async def _persist(st: State) -> None:
    async with SessionLocal() as db:
        row = await db.get(StressTestRun, st.run_id)
        if row:
            row.status, row.finished_at, row.abort_reason, row.result = st.status, st.finished_at, st.abort_reason, st.view()
            await db.commit()


async def _execute(st: State) -> None:
    async with SessionLocal() as db:
        area = await find_area(db, *MANAMA)
    if not area:
        raise RuntimeError("NO_SERVICE_AREA_AT_TEST_POINT")
    steps = [st.size] if st.mode == "burst" else [x for x in RAMP_STEPS if x <= st.size]
    for no, n in enumerate(steps):
        info = await _step(st, st.run_id, no, n, area.id)
        st.steps.append(info)
        await cleanup()  # keep the table small between ramp steps
        if st.mode == "ramp" and (info["error_rate"] > RAMP_ERROR_RATE or info["p95_ms"] > RAMP_P95_MS):
            st.breaking = {"step_size": n, "reason": "ERROR_RATE_OVER_5_PCT" if info["error_rate"] > RAMP_ERROR_RATE else "P95_OVER_5S"}
            break


async def _main(st: State) -> None:
    is_test_ctx.set(True)
    st.monitor = asyncio.create_task(_monitor(st))
    try:
        await _execute(st)
        st.status = "COMPLETED"
    except asyncio.CancelledError:
        st.status = "ABORTED"
        st.abort_reason = st.abort_reason or "STOPPED_BY_ADMIN"
    except SetupFailed:
        st.status, st.abort_reason = "FAILED", "STRESS_SETUP_FAILED"
    except Exception as e:  # noqa: BLE001
        log.exception("stress test failed")
        st.status, st.abort_reason = "FAILED", _code(e)
    st.stop.set()
    st.current_stage = None
    st.finished_at = utcnow()
    try:
        await _persist(st)
    except Exception:  # noqa: BLE001
        log.exception("stress persist")
    st.settled.set()  # status is final: the stop endpoint can answer while the cleanup below keeps running
    try:
        st.cleanup = await cleanup()
    except Exception:  # noqa: BLE001
        log.exception("stress cleanup")
        st.cleanup = {"status": "FAILED", "deleted_rows": 0}
    try:
        await _persist(st)
    except Exception:  # noqa: BLE001
        log.exception("stress persist")


async def start(db, admin: User, size: int, mode: str, service_key: str | None) -> State:
    global _state
    if size not in SIZES:
        raise HTTPException(422, {"code": "STRESS_SIZE_NOT_ALLOWED", "message": "This test size is not allowed."})
    if size > 100 and not in_window():
        raise HTTPException(409, {"code": "STRESS_OUTSIDE_WINDOW", "message": "1000 orders are allowed only between 02:00 and 05:00 Bahrain time."})
    if is_running():
        raise HTTPException(409, {"code": "STRESS_ALREADY_RUNNING", "message": "A stress test is already running."})
    stale = (await db.execute(select(StressTestRun).where(StressTestRun.status == "RUNNING"))).scalars().all()
    for r in stale:  # a run left behind by a restart: close it, the cleanup below removes its data
        r.status, r.finished_at, r.abort_reason = "FAILED", utcnow(), "SERVER_RESTARTED"
    row = StressTestRun(size=size, mode=mode, status="RUNNING", started_by=admin.id, started_at=utcnow())
    db.add(row)
    await db.commit()
    st = State(row.id, size, mode, row.started_at, service_key)
    _state = st
    if stale:
        await cleanup()
    st.task = asyncio.create_task(_main(st))
    return st


async def stop(st: State) -> None:
    if st.task and not st.task.done():
        st.abort_reason = st.abort_reason or "STOPPED_BY_ADMIN"
        st.stop.set()
        st.task.cancel()
        try:
            await asyncio.wait_for(st.settled.wait(), timeout=2)
        except TimeoutError:
            pass
