"""Phoenix Connect -> Wasaly deliveries (C-20261216-05).

Restaurants on Dukkan (and other Connect channels) send ready orders here through the PCC system call
(same signed /control/v1 auth as every PCC route; PCC calls /control/v1/api/v1/connect/...).
Each Connect account gets one hidden merchant account; the order runs through the normal merchant delivery flow
(nearest driver, tracking link, outbox with retries). Status callbacks go to the Connect callback URL signed with
the per-delivery hook_secret (X-Connect-Timestamp / X-Connect-Signature)."""
import logging
import re
import secrets
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..constants import AccountStatus, Role
from ..database import get_db
from ..deps import super_admin_user
from ..models import Merchant, MerchantDelivery, User, utcnow
from ..security import encrypt, hash_password
from ..services import merchant as M
from ..services.audit import audit
from .control import guard
from .merchant_api import DeliveryRequest, Point, create_delivery

log = logging.getLogger("wasaly.connect")
router = APIRouter(prefix="/control/v1", tags=["connect"], dependencies=[Depends(guard)])
admin_router = APIRouter(prefix="/api/v1/admin/connect", tags=["connect-admin"])
NS = uuid.UUID("6f1c2a4e-9d3b-4c1e-8a7f-2b5d0e9c3a10")
LATLNG = re.compile(r"(-?\d{1,2}\.\d{3,})\s*,\s*(-?\d{1,3}\.\d{3,})")


def err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


class ConnectDeliveryIn(BaseModel):
    connect_order_id: str = Field(min_length=1, max_length=64)
    connect_account: str = Field(min_length=1, max_length=64)
    channel: str | None = Field(default=None, max_length=40)
    external_id: str | None = Field(default=None, max_length=80)
    branch: Any = None  # name, or {name, address, phone, lat, lng}
    pickup_ready: bool = True
    customer: dict | None = None  # {name, phone}
    dropoff: Any = None  # address text, or {address, lat, lng}
    items: Any = None
    notes: str | None = Field(default=None, max_length=500)
    totals: dict | None = None
    payment: dict | None = None  # {method, status}
    callback: str = Field(min_length=8, max_length=500)
    hook_secret: str = Field(min_length=8, max_length=200)


def _coord(d: dict | None, text: str | None) -> tuple[float, float] | None:
    for a, b in (("lat", "lng"), ("latitude", "longitude")):
        if d and d.get(a) is not None and d.get(b) is not None:
            try:
                return float(d[a]), float(d[b])
            except (TypeError, ValueError):
                pass
    m = LATLNG.search(text or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


async def geocode(text: str) -> tuple[float, float] | None:
    """Address text -> coordinates in Bahrain (OpenStreetMap). None when not found or unreachable."""
    try:
        async with httpx.AsyncClient(timeout=6, headers={"User-Agent": "WasalyApp/1.0 (phoenixsystems.online)"}) as c:
            r = await c.get("https://nominatim.openstreetmap.org/search", params={"q": text, "format": "json", "limit": 1, "countrycodes": "bh"})
        j = r.json() if r.status_code == 200 else []
        return (float(j[0]["lat"]), float(j[0]["lon"])) if j else None
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return None


def _summary(items: Any) -> str | None:
    if isinstance(items, list):
        parts = []
        for i in items[:30]:
            if isinstance(i, dict):
                parts.append(f"{i.get('qty') or i.get('quantity') or 1}x {i.get('name') or i.get('title') or '-'}")
            else:
                parts.append(str(i))
        return ", ".join(parts)[:500] or None
    return str(items)[:500] if items else None


def _total(t: dict | None) -> Decimal | None:
    for k in ("total", "grand_total", "amount"):
        if t and t.get(k) is not None:
            try:
                return Decimal(str(t[k])).quantize(Decimal("0.001"))
            except InvalidOperation:
                return None
    return None


async def account_merchant(db: AsyncSession, account: str, branch_name: str | None) -> Merchant:
    """One hidden merchant per Connect account (deterministic id), created on first use."""
    mid = str(uuid.uuid5(NS, f"connect:{account}"))
    m = await db.get(Merchant, mid)
    if m:
        return m
    name = (branch_name or f"Connect {account}")[:120]
    user = User(full_name=name, phone="M" + mid.replace("-", "")[:12], password_hash=hash_password(secrets.token_urlsafe(24)),
                role=Role.CUSTOMER, account_status=AccountStatus.APPROVED, phone_verified=True, approved_at=utcnow())
    db.add(user)
    await db.flush()
    m = Merchant(id=mid, name=name, user_id=user.id, api_key_hash=M.hash_key("connect:" + secrets.token_urlsafe(32)),
                 signing_secret_encrypted=encrypt(secrets.token_urlsafe(32)), kind="MERCHANT", onboarding={"connect_account": account})
    db.add(m)
    from ..services.store_slug import ensure_slug
    await ensure_slug(db, m)
    audit(db, None, "CONNECT_MERCHANT_CREATED", "merchant", mid, details={"account": account})
    await db.commit()
    return m


def _branch_point(m: Merchant, branch: Any) -> tuple[str | None, Point]:
    b = branch if isinstance(branch, dict) else {"name": branch} if branch else {}
    name = (b.get("name") or "").strip() or None
    saved = ((m.onboarding or {}).get("branches") or {})
    s = saved.get(name or "") or (next(iter(saved.values())) if len(saved) == 1 else None) or {}
    c = _coord(b, b.get("address")) or _coord(s, None)
    if not c:
        raise err(422, "BRANCH_LOCATION_MISSING", "The branch location is not known. Send branch lat/lng or save the branch location in Wasaly.")
    return name, Point(name=(name or m.name)[:120], phone=(b.get("phone") or s.get("phone")), address=(b.get("address") or s.get("address") or name),
                       lat=Decimal(str(c[0])), lng=Decimal(str(c[1])))


@router.get("/api/v1/connect/ping")
@router.get("/connect/ping")
async def ping():
    return {"ok": True}


@router.post("/api/v1/connect/deliveries")
@router.post("/connect/deliveries")
async def connect_delivery(body: ConnectDeliveryIn, request: Request, db: AsyncSession = Depends(get_db)):
    if not M.safe_webhook_url(body.callback):
        raise err(422, "INVALID_CALLBACK_URL", "The callback URL is not allowed.")
    prev = (await db.execute(select(MerchantDelivery).where(MerchantDelivery.connect_order_id == body.connect_order_id))).scalar_one_or_none()
    m = await account_merchant(db, body.connect_account, body.branch.get("name") if isinstance(body.branch, dict) else body.branch)
    if not m.is_active:
        raise err(403, "CONNECT_ACCOUNT_DISABLED", "Wasaly deliveries are turned off for this account.")
    if prev:  # idempotent: the same Connect order always returns the same delivery
        d = await M.build_delivery(db, prev)
        return {"delivery_id": prev.id, "tracking_url": d["tracking_url"], "eta_minutes": d["eta_minutes"], "status": d["status"]}
    bname, pickup = _branch_point(m, body.branch)
    drop = body.dropoff if isinstance(body.dropoff, dict) else {"address": body.dropoff}
    text = str(drop.get("address") or drop.get("text") or "").strip()
    c = _coord(drop, text) or (await geocode(text) if text else None)
    if not c:
        raise err(422, "DROPOFF_LOCATION_NOT_FOUND", "The delivery address could not be located. Send dropoff lat/lng.")
    cust = body.customer or {}
    paid = str((body.payment or {}).get("status") or "").lower() == "paid"
    total = _total(body.totals)
    dr = DeliveryRequest(
        external_ref=body.connect_order_id, external_number=(body.external_id or None), merchant_name=bname,
        sub_merchant_ref=bname, pickup=pickup,
        dropoff=Point(name=(cust.get("name") or None), phone=(cust.get("phone") or None), address=text[:300] or None,
                      lat=Decimal(str(c[0])), lng=Decimal(str(c[1]))),
        items_summary=_summary(body.items), order_total=total, notes=body.notes, webhook_url=body.callback,
        cash_to_collect=None if paid else total)
    out = (await create_delivery(dr, request, m, db))["data"]
    md = await db.get(MerchantDelivery, out["id"])
    md.connect_order_id, md.hook_secret_encrypted, md.is_ready = body.connect_order_id, encrypt(body.hook_secret), body.pickup_ready
    await db.commit()
    log.info("connect delivery %s for order %s (account %s)", md.id, body.connect_order_id, body.connect_account)
    return {"delivery_id": md.id, "tracking_url": out.get("tracking_url"), "eta_minutes": out.get("eta_minutes"), "status": out.get("status")}


class BranchIn(BaseModel):
    connect_account: str = Field(min_length=1, max_length=64)
    branch: str = Field(min_length=1, max_length=80)
    lat: Decimal
    lng: Decimal
    address: str | None = Field(default=None, max_length=300)
    phone: str | None = Field(default=None, max_length=32)


@admin_router.put("/branches")
async def save_branch(body: BranchIn, admin: User = Depends(super_admin_user), db: AsyncSession = Depends(get_db)):
    """Saves a restaurant branch pickup location for a Connect account (used when Connect sends only the branch name)."""
    m = await account_merchant(db, body.connect_account, body.branch)
    ob = dict(m.onboarding or {})
    br = dict(ob.get("branches") or {})
    br[body.branch] = {"lat": str(body.lat), "lng": str(body.lng), "address": body.address, "phone": body.phone}
    ob["branches"] = br
    m.onboarding = ob
    audit(db, admin.id, "CONNECT_BRANCH_SAVED", "merchant", m.id, details={"branch": body.branch})
    await db.commit()
    return {"success": True, "data": {"merchant_id": m.id, "branches": br}}
