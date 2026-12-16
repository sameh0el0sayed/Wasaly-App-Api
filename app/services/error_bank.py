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


NOT_FAULTS = {"MAINTENANCE_MODE", "SERVICE_STOPPED", "SYSTEM_STOPPED"}


def is_fault(path: str, status: int, code: str | None) -> bool:
    return status in (500, 502, 503, 504) and bool(code) and code not in NOT_FAULTS and "/control/v1" not in path


def classify(exc: BaseException) -> str:
    mod = type(exc).__module__ or ""
    if mod.startswith(("sqlalchemy", "asyncpg")):
        return "DATABASE_UNAVAILABLE"
    if mod.startswith(("httpx", "httpcore")):
        return "UPSTREAM_UNAVAILABLE"
    return "INTERNAL_ERROR"
