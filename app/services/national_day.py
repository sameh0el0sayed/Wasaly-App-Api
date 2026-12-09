"""Arab national days (C-20261209-09). The catalog (dates, colors, occasions) is owned by PCC; Wasaly only reads it
and computes the window in the country's own time zone: 00:00 on month/day -> 00:00 after `days` full days."""
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

URL = "https://phoenixsystems.online/control-api/api/v1/public/national-days"
_cache: dict = {"at": 0.0, "v": None}
# Dial code -> country (user's country from the phone number when the profile has none).
DIAL = {"973": "BH", "974": "QA", "966": "SA", "971": "AE", "965": "KW", "968": "OM", "20": "EG", "962": "JO", "964": "IQ",
        "963": "SY", "961": "LB", "970": "PS", "967": "YE", "249": "SD", "218": "LY", "216": "TN", "213": "DZ", "212": "MA",
        "222": "MR", "252": "SO", "253": "DJ", "269": "KM"}


async def catalog() -> list[dict]:
    if _cache["v"] is not None and time.time() - _cache["at"] < 3600:
        return _cache["v"]
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(URL)
        v = (r.json() or {}).get("countries") if r.status_code == 200 else None
        if isinstance(v, list):
            _cache.update(at=time.time(), v=v)
    except Exception:  # noqa: BLE001
        pass
    return _cache["v"] or []


def country_of_phone(phone: str | None) -> str | None:
    d = "".join(ch for ch in (phone or "") if ch.isdigit()).lstrip("0")
    for n in (3, 2):
        if d[:n] in DIAL:
            return DIAL[d[:n]]
    return None


def window(c: dict, now: datetime | None = None) -> tuple[datetime, datetime] | None:
    tz = ZoneInfo(c.get("tz") or "UTC")
    now = (now or datetime.now(tz)).astimezone(tz)
    for y in (now.year - 1, now.year):  # a window may start late in the previous year
        try:
            start = datetime(y, int(c["month"]), int(c["day"]), tzinfo=tz)
        except (KeyError, ValueError):
            return None
        end = start + timedelta(days=int(c.get("days") or 4))
        if start <= now < end:
            return start, end
    return None


async def current(country: str | None) -> dict:
    cc = (country or "").upper()
    for c in await catalog():
        if c.get("code") == cc:
            w = window(c)
            if w:
                return {"active": True, "code": cc, "occasion_en": c.get("occasion_en"), "occasion_ar": c.get("occasion_ar"),
                        "color": c.get("color"), "starts_at": w[0].isoformat(), "ends_at": w[1].isoformat()}
            break
    return {"active": False, "code": cc or None}
