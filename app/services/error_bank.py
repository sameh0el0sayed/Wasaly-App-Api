"""PCC errors bank (C-20261216-06): every fault gets a 10-character number issued by PCC; users see only that number,
the bank's user action and its public link. Texts live in seeds/error_bank.json (English + Arabic), never in code."""
import asyncio
import json
import logging
import time
from pathlib import Path

from . import command
from .phoenix360 import pcc_call

log = logging.getLogger("wasaly.errors")
_SEED = Path(__file__).resolve().parent.parent.parent / "seeds" / "error_bank.json"
_BANK: dict[str, dict] = {}  # code -> {error_no, url, user_action_en, user_action_ar, ...}
_STATE = {"loaded_at": 0.0, "loading": False}
REFRESH_S = 6 * 3600


def _texts(code: str) -> dict:
    try:
        seed = json.loads(_SEED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seed = {}
    if code in seed:
        return seed[code]
    base = seed.get("INTERNAL_ERROR") or {}
    return {**base, "message": code.replace("_", " ").capitalize(), "cause": f"The Wasaly API answered {code}.",
            "fix": "Read the API log line with this error number and the code path that raises it."}


async def refresh() -> None:
    """Cache this system's bank entries (and learn from the others) at most every 6 hours."""
    if _STATE["loading"]:
        return
    _STATE["loading"] = True
    try:
        st, j = await pcc_call("GET", f"/sys360/{command.SYSTEM_CODE}/errors", params={"all": "true"})
        items = j.get("items") if isinstance(j, dict) else j
        if st == 200 and isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and it.get("code") and (it.get("system") in (None, command.SYSTEM_CODE)):
                    _BANK[it["code"]] = it
        _STATE["loaded_at"] = time.time()
    finally:
        _STATE["loading"] = False


async def report(code: str, detail: str) -> dict:
    """Reports a fault and returns the bank entry ({error_no, url, user_action_en, user_action_ar} or {} when PCC is unreachable)."""
    if time.time() - _STATE["loaded_at"] > REFRESH_S:
        _STATE["loaded_at"] = time.time()  # one refresh at a time, even for parallel faults
        asyncio.create_task(refresh())
    t = _texts(code)
    payload = {"code": code, "message": t.get("message") or code, "detail": detail[:800], "title_en": t.get("title_en"),
               "title_ar": t.get("title_ar"), "user_action_en": t.get("user_action_en"), "user_action_ar": t.get("user_action_ar"),
               "cause": t.get("cause"), "fix": t.get("fix"), "auto_fix": t.get("auto_fix"), "status": "known"}
    try:
        st, j = await asyncio.wait_for(pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/errors", payload=payload), 3)
    except TimeoutError:
        st, j = 0, {}
    if st in (200, 201) and isinstance(j, dict) and j.get("error_no"):
        _BANK[code] = {**_BANK.get(code, {}), **j}
        return _BANK[code]
    return _BANK.get(code, {})


def public_body(code: str, status: int, entry: dict) -> dict:
    """What the user sees: only 'Error <number>' + the bank's user action + its link (code alone when PCC gave no number)."""
    t = _texts(code)
    no = entry.get("error_no")
    ua_en = entry.get("user_action_en") or t.get("user_action_en") or "Please try again."
    return {"detail": f"Error {no or code}. {ua_en}", "code": code, "status": status, "error_no": no, "error_url": entry.get("url"),
            "user_action_en": ua_en, "user_action_ar": entry.get("user_action_ar") or t.get("user_action_ar")}


NOT_FAULTS = {"MAINTENANCE", "MAINTENANCE_MODE", "SERVICE_STOPPED", "SYSTEM_STOPPED"}


def is_fault(path: str, status: int, code: str | None) -> bool:
    return status in (500, 502, 503, 504) and bool(code) and code not in NOT_FAULTS and "/control/v1" not in path


def classify(exc: BaseException) -> str:
    mod = type(exc).__module__ or ""
    if mod.startswith(("sqlalchemy", "asyncpg")):
        return "DATABASE_UNAVAILABLE"
    if mod.startswith(("httpx", "httpcore")):
        return "UPSTREAM_UNAVAILABLE"
    return "INTERNAL_ERROR"


# ---- C-20261216-07 / -08: backfill the shared bank and forward app error reports ----
_HISTORY = _SEED.parent / "error_bank_history.json"
_SENT: dict[str, float] = {}  # code -> last report time (one report per code per hour)
BACKFILL_KEY = "errors_bank_backfill_v1"


def _snake(s: str | None, n: int) -> str:
    out = "".join(ch if ch.isalnum() else "_" for ch in (s or "").upper())
    return "_".join(p for p in out.split("_") if p)[:n] or "ERROR"


def app_code(source: str | None, error_type: str | None) -> str:
    """Stable bank code for an app error report: APP_<SOURCE>_<TYPE>."""
    return f"APP_{_snake(source, 24)}_{_snake(error_type, 32)}"


def _app_item(code: str, level: str, sample: str, count: int, first_seen) -> dict:
    t = _texts("INTERNAL_ERROR")
    return {"code": code, "message": f"App {level}: {code[4:].replace('_', ' ').lower()}", "detail": sample[:800],
            "title_en": t.get("title_en"), "title_ar": t.get("title_ar"), "user_action_en": t.get("user_action_en"),
            "user_action_ar": t.get("user_action_ar"), "cause": "Reported by the Wasaly app (customer, driver, admin or web).",
            "fix": "Open Admin > App errors filtered by this source and type; fix the screen or call at the root.", "auto_fix": None,
            "status": "new", "first_seen": first_seen.isoformat() if first_seen else None, "count": int(count)}


async def backfill(db) -> int:
    """Sends every known fault (incident history, upstream 5xx codes, grouped app error reports) once; safe to resend."""
    from sqlalchemy import func, select

    from ..models import AppErrorLog
    from . import settings_service
    if (await settings_service.get_all(db)).get(BACKFILL_KEY) == "done":
        return 0
    try:
        items = json.loads(_HISTORY.read_text(encoding="utf-8")).get("items", [])
    except (OSError, ValueError):
        items = []
    rows = (await db.execute(select(AppErrorLog.source, AppErrorLog.error_type, func.max(AppErrorLog.level), func.count(),
                                    func.min(AppErrorLog.created_at), func.max(AppErrorLog.message))
                             .group_by(AppErrorLog.source, AppErrorLog.error_type))).all()
    merged: dict[str, dict] = {}
    for src, typ, lvl, cnt, first, msg in rows:
        code = app_code(src, typ)
        if code in merged:
            merged[code]["count"] += int(cnt)
        else:
            merged[code] = _app_item(code, lvl or "error", f"{src} / {typ}: {msg or ''}", cnt, first)
    items += list(merged.values())
    for i in range(0, len(items), 500):
        st, _ = await pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/errors/bulk", payload={"items": items[i:i + 500]})
        if st not in (200, 201):
            log.warning("errors bank backfill: PCC answered %s, retry later", st)
            return 0
    await settings_service.set_value(db, BACKFILL_KEY, "done", None)
    await db.commit()
    log.info("errors bank backfill: %s faults sent", len(items))
    return len(items)


async def forward_app_errors(batch: list[tuple[str, str, str]]) -> None:
    """batch: (code, level, sample). Each code goes to the bank at most once an hour per API process."""
    now = time.time()
    for code, _level, sample in batch:
        if now - _SENT.get(code, 0) < 3600:
            continue
        _SENT[code] = now
        try:
            await report(code, sample)
        except Exception:  # noqa: BLE001 - reporting must never break the app error endpoint
            log.warning("errors bank: report of %s failed", code)
