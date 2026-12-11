"""Promo sheets (C-20261209-18): PCC promos for Wasaly + a merchant's own promos for its own customers.

PCC source: GET /public/promos?system=wasaly&country=<CC>. Merchant promos need the Phoenix 360 add-on "promo_sheet"
(5 BHD one-time, unlocked by PCC through entitlements). Clients show the sheet once a day per promo and a rotating bar.
"""
import time
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..deps import current_user, optional_user
from ..models import Merchant, MerchantDelivery, MerchantPromo, Order, PromoCode, User, utcnow
from ..services import national_day as ND
from ..services import phoenix360 as P

router = APIRouter(prefix="/api", tags=["promos"])
URL = "https://phoenixsystems.online/control-api/api/v1/public/promos"
ADDON = "promo_sheet"
_cache: dict[str, tuple[float, list]] = {}


def _err(status: int, code: str, msg: str):
    raise HTTPException(status, {"code": code, "message": msg})


async def _pcc(country: str) -> list:
    hit = _cache.get(country)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(URL, params={"system": "wasaly", "country": country})
        v = (r.json() or {}).get("promos") if r.status_code == 200 else None
        if isinstance(v, list):
            _cache[country] = (time.time(), v)
            return v
    except Exception:  # noqa: BLE001
        pass
    return hit[1] if hit else []


def _out(p: MerchantPromo, m: Merchant | None = None) -> dict:
    return {"id": f"m{p.id}", "source": "merchant", "merchant": {"id": m.id, "name": m.name} if m else None, "kind": p.kind,
            "title_en": p.title_en, "title_ar": p.title_ar, "headline_en": p.headline_en, "headline_ar": p.headline_ar,
            "summary_en": p.summary_en, "summary_ar": p.summary_ar, "facts": p.facts or [], "cta_en": p.cta_en, "cta_ar": p.cta_ar,
            "cta_link": p.cta_link, "image_url": p.image_url, "color": p.color,
            "starts_at": p.starts_at.isoformat(), "ends_at": p.ends_at.isoformat()}


@router.get("/public/promos")
async def promos(country: str | None = None, user: User | None = Depends(optional_user), db: AsyncSession = Depends(get_db)):
    """Live promos for this user: PCC's (by country) + those of merchants this user ordered from."""
    cc = (ND.country_of_phone(user.phone if user else None) or country or "BH")[:2].upper()
    now = utcnow()
    out = []
    for p in await _pcc(cc):
        try:
            if datetime.fromisoformat(str(p.get("ends_at")).replace("Z", "+00:00")) <= now:
                continue
        except ValueError:
            continue
        out.append({**p, "id": f"p{p.get('id')}", "source": "pcc"})
    # Owner 2026-12-09: every live Wasaly promo code is also an ad; tapping it opens booking with the code applied.
    codes = (await db.execute(select(PromoCode).where(PromoCode.is_active.is_(True),
                                                      (PromoCode.starts_at.is_(None)) | (PromoCode.starts_at <= now),
                                                      (PromoCode.ends_at.is_(None)) | (PromoCode.ends_at > now))
                              .order_by(PromoCode.ends_at.is_(None), PromoCode.ends_at).limit(5))).scalars().all()
    for c in codes:  # English here; the apps translate through the i18n keys (no Arabic in code)
        facts = [{"label_en": "Discount", "label_key": "v70.code.f.discount", "value": f"{c.percent}%"},
                 {"label_en": "Code", "label_key": "v70.code.f.code", "value": c.code}]
        if c.min_order_amount:
            facts.append({"label_en": "Minimum order", "label_key": "v70.code.f.min", "value": f"{c.min_order_amount:.3f} BHD"})
        if c.ends_at:
            facts.append({"label_en": "Valid until", "label_key": "v70.code.f.until", "value": c.ends_at.date().isoformat()})
        out.append({"id": f"c{c.id}", "source": "code", "kind": "discount", "color": "#FF6B35",
                    "title_en": f"Use code {c.code}", "headline_en": f"{c.percent}% off", "summary_en": f"{c.percent}% off your trip with code {c.code}",
                    "cta_en": "Book with this code",
                    "keys": {"title": "v70.code.title", "headline": "v70.code.headline", "summary": "v70.code.summary", "cta": "v70.code.cta"},
                    "args": [c.code, str(c.percent)], "facts": facts, "cta_link": f"promo:{c.code}",
                    "starts_at": c.starts_at.isoformat() if c.starts_at else None, "ends_at": c.ends_at.isoformat() if c.ends_at else None})
    if user:
        mids = select(MerchantDelivery.merchant_id).join(Order, Order.id == MerchantDelivery.order_id).where(Order.customer_id == user.id)
        rows = (await db.execute(select(MerchantPromo, Merchant).join(Merchant, Merchant.id == MerchantPromo.merchant_id)
                                 .where(MerchantPromo.merchant_id.in_(mids), MerchantPromo.starts_at <= now, MerchantPromo.ends_at > now)
                                 .order_by(MerchantPromo.ends_at))).all()
        out += [_out(p, m) for p, m in rows]
    return {"country": cc, "promos": out}


class Fact(BaseModel):
    label_en: str = Field(max_length=40)
    label_ar: str | None = Field(default=None, max_length=40)
    value: str = Field(max_length=40)


class PromoIn(BaseModel):
    kind: str = Field(default="discount", pattern="^(discount|ad|update)$")
    title_en: str = Field(min_length=1, max_length=120)
    title_ar: str | None = Field(default=None, max_length=120)
    headline_en: str = Field(min_length=1, max_length=120)
    headline_ar: str | None = Field(default=None, max_length=120)
    summary_en: str = Field(min_length=1, max_length=160)
    summary_ar: str | None = Field(default=None, max_length=160)
    facts: list[Fact] = Field(default_factory=list, max_length=4)
    cta_en: str | None = Field(default=None, max_length=60)
    cta_ar: str | None = Field(default=None, max_length=60)
    cta_link: str | None = Field(default=None, max_length=500)
    image_url: str | None = Field(default=None, max_length=500)
    color: str | None = Field(default=None, pattern="^#[0-9A-Fa-f]{6}$")
    starts_at: datetime
    ends_at: datetime


async def _merchant(db, user: User) -> tuple[Merchant, bool]:
    ref = await P.tenant_ref_for(db, user)
    m = await db.get(Merchant, ref[4:]) if ref.startswith("biz_") else None
    if not m:
        _err(403, "NOT_A_BUSINESS", "Only a business account can manage promos.")
    unlocked = any(i.item_key == ADDON for i in await P.owned(db, ref))
    return m, unlocked


@router.get("/merchant/promos")
async def my_promos(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    m, unlocked = await _merchant(db, user)
    rows = (await db.execute(select(MerchantPromo).where(MerchantPromo.merchant_id == m.id).order_by(MerchantPromo.ends_at.desc()))).scalars().all()
    return {"unlocked": unlocked, "addon": {"key": ADDON, "price": "5.000", "currency": "BHD", "store_url": f"{P.STORE_URL}?item={ADDON}"},
            "promos": [_out(p) for p in rows]}


async def _save(db, user: User, body: PromoIn, pid: int | None = None):
    m, unlocked = await _merchant(db, user)
    if not unlocked:
        _err(402, "ADDON_REQUIRED", "The Promo sheet add-on is required.")
    if body.ends_at <= body.starts_at:
        _err(422, "INVALID_DATES", "The end must be after the start.")
    p = await db.get(MerchantPromo, pid) if pid else MerchantPromo(merchant_id=m.id, created_at=utcnow())
    if not p or p.merchant_id != m.id:
        _err(404, "PROMO_NOT_FOUND", "Promo not found.")
    for k, v in body.model_dump().items():
        setattr(p, k, [f.model_dump() if hasattr(f, "model_dump") else f for f in v] if k == "facts" else v)
    db.add(p)
    await db.commit()
    return _out(p)


@router.post("/merchant/promos")
async def create_promo(body: PromoIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await _save(db, user, body)


@router.put("/merchant/promos/{pid}")
async def update_promo(pid: int, body: PromoIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return await _save(db, user, body, pid)


@router.delete("/merchant/promos/{pid}")
async def delete_promo(pid: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    m, _ = await _merchant(db, user)
    p = await db.get(MerchantPromo, pid)
    if not p or p.merchant_id != m.id:
        _err(404, "PROMO_NOT_FOUND", "Promo not found.")
    await db.delete(p)
    await db.commit()
    return {"ok": True}
