"""Phoenix Connect section (C-20261207-05): read-only proxy for the admin app. The Connect key comes from PCC
(unified config section "connect": api_key), never from the app. Connect errors are passed through with their codes."""
import httpx
from fastapi import APIRouter, Depends, HTTPException

from ..deps import admin_user
from ..models import User
from ..services import command

router = APIRouter(prefix="/api/admin/connect", tags=["connect"])
BASE = "https://phoenixsystems.online/control-api/connect/v1"


async def _get(path: str, params: dict | None = None) -> dict:
    o = await command.owner_all()
    key = o.get("connect_api_key") or o.get("connect_key")
    if not key:
        raise HTTPException(409, {"code": "CONNECT_NOT_LINKED", "message": "Phoenix Connect is not linked yet. PCC sends the key."})
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(f"{BASE}{path}", params=params, headers={"Authorization": f"Bearer {key}", "X-Api-Key": key})
    except Exception:  # noqa: BLE001
        raise HTTPException(503, {"code": "CONNECT_UNAVAILABLE", "message": "Phoenix Connect is not reachable. Try again later."}) from None
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code >= 400:
        code = (j.get("code") or (j.get("detail") or {}).get("code") if isinstance(j.get("detail"), dict) else j.get("code")) or "CONNECT_ERROR"
        raise HTTPException(r.status_code, {"code": code, "message": str(j.get("message") or j.get("detail") or "Phoenix Connect error.")[:300]})
    return j


@router.get("/providers")
async def providers(user: User = Depends(admin_user)):
    return await _get("/providers", {"system": "wasaly"})


@router.get("/me")
async def me(user: User = Depends(admin_user)):
    return await _get("/me")
