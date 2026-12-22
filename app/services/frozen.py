"""C-20261218-01 frozen screen: maintenance answers 503 MAINTENANCE with the return time; browser page requests get the
frozen HTML screen. Not a fault (never sent to the errors bank). Self-watch: maintenance longer than 3 h sends one critical
maintenance.too_long event to PCC; the system never switches maintenance off by itself."""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi.responses import HTMLResponse, JSONResponse

from . import command

BAHRAIN = ZoneInfo("Asia/Bahrain")
FREEZE_URL = "https://phoenixsystems.online/control-api/api/v1/public/freeze"
BRAND = "FFC93C"  # Wasaly gold (PCC brand colour)
APP = "Wasaly"
PING = "/wasaly-api/health"
_HTML = (Path(__file__).resolve().parent.parent / "assets" / "freeze_screen.html").read_text(encoding="utf-8")
_FREEZE: dict = {"at": 0.0, "data": None}
_WATCH: dict = {"since": None, "alerted": False}


async def _freeze() -> dict | None:
    if time.time() - _FREEZE["at"] > 300:  # refresh every 5 minutes
        _FREEZE["at"] = time.time()
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(FREEZE_URL)
            _FREEZE["data"] = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            pass
    return _FREEZE["data"]


def _parse(v) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=ZoneInfo("UTC"))
    except (TypeError, ValueError):
        return None


async def back_at(until: str | None) -> datetime | None:
    """PCC's 'until'; else backup_at + 1 h when the backup freeze is active; else None ('Back in a few minutes')."""
    d = _parse(until) if until else None
    if d:
        return d
    f = await _freeze()
    if f and f.get("active") and (b := _parse(f.get("backup_at"))):
        return b + timedelta(hours=1)
    return None


def watch(on: bool) -> None:
    if not on:
        _WATCH.update(since=None, alerted=False)
        return
    if _WATCH["since"] is None:
        _WATCH["since"] = time.time()
    elif not _WATCH["alerted"] and time.time() - _WATCH["since"] > 3 * 3600:
        _WATCH["alerted"] = True
        command.emit("critical", "maintenance.too_long", "Wasaly has been in maintenance for more than 3 hours",
                     data={"since": datetime.fromtimestamp(_WATCH["since"], BAHRAIN).isoformat()})


def _wants_html(accept: str) -> bool:
    a = (accept or "").lower()
    return "text/html" in a and "application/json" not in a.split(",")[0]


async def response(accept: str, until: str | None):
    watch(True)
    d = await back_at(until)
    iso = d.isoformat() if d else None
    headers = {"Retry-After": "600", "Cache-Control": "no-store"}
    if _wants_html(accept):
        hhmm = d.astimezone(BAHRAIN).strftime("%H:%M") if d else ""
        html = (_HTML.replace("__COLOR__", BRAND).replace("__APP__", APP).replace("__TIME__", hhmm)
                .replace("__BACK__", iso or "").replace("__PING__", PING))
        return HTMLResponse(html, status_code=503, headers=headers)
    when = f"we are back at {iso}" if iso else "we are back in a few minutes"
    return JSONResponse({"detail": f"The system is under maintenance; {when}.", "code": "MAINTENANCE", "status": 503,
                         "maintenance": True, "back_at": iso}, status_code=503, headers=headers)


# ---- C-20261218-01 rule 4: browser page requests never get JSON ----
_ERR = (Path(__file__).resolve().parent.parent / "assets" / "error_page.html").read_text(encoding="utf-8")
_PAGES = {int(k): (v["icon"], v["title_en"], v["line_en"], v["title_ar"], v["line_ar"]) for k, v in json.loads(
    (Path(__file__).resolve().parent.parent / "assets" / "error_pages.json").read_text(encoding="utf-8")).items()}  # texts live in the asset


def wants_page(method: str, accept: str) -> bool:
    return method in ("GET", "HEAD") and _wants_html(accept)


def error_page(status: int, error_no: str | None = None) -> HTMLResponse:
    key = status if status in _PAGES else (500 if status >= 500 else 400)
    icon, t_en, l_en, t_ar, l_ar = _PAGES[key]
    no = f'<div class="no" dir="ltr">Error {error_no}</div>' if error_no and status >= 500 else ""
    html = (_ERR.replace("__ICON__", icon).replace("__TITLE_EN__", t_en).replace("__LINE_EN__", l_en)
            .replace("__TITLE_AR__", t_ar).replace("__LINE_AR__", l_ar).replace("__ERRNO__", no))
    return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})
