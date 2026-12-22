"""Countries from PCC (C-20261218-02/03): the unified push carries 'countries' {active, profiles}; the public copy
GET /control-api/api/v1/public/countries is read at start and every 10 minutes. Never hard-code a country, rate or account.
A country is usable only while it is in 'active' (Egypt is prepared but off until the owner switches it on in PCC)."""
import time

import httpx

URL = "https://phoenixsystems.online/control-api/api/v1/public/countries"
DEFAULT = "BH"
_STATE: dict = {"at": 0.0, "data": {"active": [DEFAULT], "profiles": {}}}


def put(data) -> None:
    """Called from the unified settings push."""
    if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
        _STATE.update(at=time.time(), data={"active": list(data.get("active") or [DEFAULT]), "profiles": data["profiles"]})


async def get() -> dict:
    if time.time() - _STATE["at"] > 600:
        _STATE["at"] = time.time()
        try:
            async with httpx.AsyncClient(timeout=4) as c:
                r = await c.get(URL)
            if r.status_code == 200:
                put(r.json())
        except (httpx.HTTPError, ValueError):
            pass
    return _STATE["data"]


async def is_active(code: str | None) -> bool:
    return (code or DEFAULT).upper() in (await get())["active"]


async def profile(code: str | None) -> dict:
    """The country's profile while it is active; Bahrain's otherwise (an inactive country changes nothing)."""
    d = await get()
    c = (code or DEFAULT).upper()
    if c not in d["active"]:
        c = DEFAULT
    return d["profiles"].get(c) or {"code": c}


async def rides_allowed(code: str | None) -> bool:
    w = (await profile(code)).get("wasaly") or {}
    return w.get("rides", True) is not False and w.get("mode") != "delivery_only"


def from_phone(phone: str | None) -> str:
    return "EG" if (phone or "").startswith("+20") else DEFAULT
