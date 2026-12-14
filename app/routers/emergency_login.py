"""Emergency sign-in (C-20261209-27).

Normal sign-in is Phoenix ID only; the apps ship no email/password/OTP code at all. Classic phone + password works
only while PCC says so (GET /public/emergency-login?system=wasaly -> {"allowed": true}: Phoenix ID down or the owner's
emergency switch), and only through this server-rendered page. Rate limits, lockout and audit stay on.
After a good sign-in the page hands the app a one-time code (60 s) that it swaps for the session.
"""
import html
import secrets
import time

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..database import get_db
from ..schemas import LoginIn
from ..services.audit import audit
from ..services.ratelimit import limit

URL = "https://phoenixsystems.online/control-api/api/v1/public/emergency-login"
_cache = {"at": 0.0, "v": False}
_codes: dict[str, tuple[float, dict]] = {}

page_router = APIRouter(tags=["emergency-login"])
router = APIRouter(prefix="/api", tags=["emergency-login"])


async def allowed() -> bool:
    """Owner order 2026-12-14: Phoenix ID is the ONLY way in. If Phoenix ID is down, nobody signs in.
    No emergency / password / passkey sign-in, whatever PCC or local settings say."""
    return False


async def _allowed_legacy() -> bool:  # kept for reference only, never called
    if time.time() - _cache["at"] < 20:
        return _cache["v"]
    v = None
    try:
        async with httpx.AsyncClient(timeout=4) as c:
            r = await c.get(URL, params={"system": "wasaly"})
        if r.status_code == 200:
            v = bool((r.json() or {}).get("allowed"))
    except Exception:  # noqa: BLE001
        v = None
    if v is None:
        from ..services import phoenix_id as _pid
        ok, why = await _pid.local_login_state()
        v = ok and why in ("phoenix_id_down", "emergency", "maintenance")
    _cache.update(at=time.time(), v=v)
    return v


async def require_allowed() -> None:
    if not await allowed():
        raise HTTPException(403, {"code": "CLASSIC_LOGIN_DISABLED", "message": "Sign in with Phoenix ID."})


@router.get("/auth/emergency/status")
async def status():
    """The sign-in screen shows the small "Emergency sign-in" link only while this is true."""
    return {"allowed": await allowed()}


def _page(msg: str = "") -> str:
    err = f'<p class="e">{html.escape(msg)}</p>' if msg else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Wasaly emergency sign-in</title>
<style>body{{margin:0;background:#F2F2F7;font-family:-apple-system,system-ui,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center}}
form{{background:#fff;border-radius:20px;padding:24px;width:min(360px,90vw)}}h1{{font-size:20px;margin:0 0 4px}}p{{color:#8E8E93;font-size:13px;margin:0 0 16px}}
input{{width:100%;box-sizing:border-box;height:44px;border:1px solid #E5E5EA;border-radius:12px;padding:0 12px;font-size:16px;margin-bottom:10px}}
button{{width:100%;height:44px;border:0;border-radius:22px;background:#0A3FD8;color:#fff;font-size:16px}}.e{{color:#FF3B30}}</style></head>
<body><form method="post" autocomplete="on"><h1>Emergency sign-in</h1><p>Available only while Phoenix ID sign-in is unavailable.</p>{err}
<input name="phone" type="tel" placeholder="Phone" autocomplete="username" required>
<input name="password" type="password" placeholder="Password" autocomplete="current-password" required>
<button type="submit">Sign in</button></form></body></html>"""


@page_router.get("/auth/emergency", response_class=HTMLResponse, include_in_schema=False)
async def emergency_page():
    if not await allowed():
        raise HTTPException(404)
    return HTMLResponse(_page(), headers={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"})


@page_router.post("/auth/emergency", include_in_schema=False, dependencies=[Depends(limit("emergency_login", 10, 300))])
async def emergency_submit(request: Request, phone: str = Form(...), password: str = Form(...),
                           db: AsyncSession = Depends(get_db)):
    if not await allowed():
        raise HTTPException(404)
    from .auth import login
    try:
        data = await login(LoginIn(phone=phone, password=password), request, db)
    except HTTPException as e:
        d = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
        return HTMLResponse(_page(str(d.get("message") or "Sign-in failed.")), status_code=e.status_code)
    except Exception:  # noqa: BLE001  (bad phone format etc.)
        return HTMLResponse(_page("Sign-in failed."), status_code=400)
    uid = (data.get("user") or {}).get("id")
    audit(db, uid, "EMERGENCY_LOGIN", "user", uid, details={"ip": request.client.host if request.client else None})
    await db.commit()
    code = secrets.token_urlsafe(24)
    now = time.time()
    for k in [k for k, (t, _) in _codes.items() if now - t > 60]:
        _codes.pop(k, None)
    _codes[code] = (now, data)
    return RedirectResponse(f"{settings.public_url.rstrip('/')}/app/auth/emergency-done?code={code}", status_code=303)


class ExchangeIn(BaseModel):
    code: str = Field(min_length=10, max_length=100)


@router.post("/auth/emergency/exchange", dependencies=[Depends(limit("emergency_exchange", 20, 300))])
async def exchange(body: ExchangeIn):
    """One-time code from the emergency page -> the normal login payload (single use, 60 s)."""
    hit = _codes.pop(body.code, None)
    if not hit or time.time() - hit[0] > 60:
        raise HTTPException(401, {"code": "INVALID_TOKEN", "message": "The sign-in link has expired."})
    return hit[1]
