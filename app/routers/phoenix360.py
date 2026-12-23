"""Legal compliance (C-20261202-01) and Phoenix 360 (C-20261203-01..06) for Wasaly.

App (/api): legal versions + acceptance (16+/21+), marketing consents, export my data, unsubscribe,
Phoenix Store banner proxy, owned store items (themes / QR templates) and the user's choice.
PCC (/control/v1, HMAC): onboarding schema/features/tenants (login via Phoenix ID only), entitlements, store-items.
Billing, contracts, e-signature, invoices, payments and the store checkout are central (PCC + id.phoenixsystems.online)."""
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..constants import AccountStatus, Role
from ..database import get_db
from ..deps import current_user, optional_user
from ..models import (
    Complaint,
    Consent,
    DataExport,
    LegalAcceptance,
    Merchant,
    MerchantMember,
    Notification,
    Order,
    Payment,
    Rating,
    SavedPlace,
    TenantEntitlement,
    User,
    utcnow,
)
from ..security import encrypt, hash_password
from ..serializers import user_public
from ..services import business_types as BTY
from ..services import command
from ..services import fx as FX
from ..services import merchant as M
from ..services import phoenix360 as P
from ..services import theme_spec as TS
from ..services.ratelimit import _hit, client_ip
from .control import actor_dep, body_json, guard, pcc_audit

router = APIRouter(prefix="/api", tags=["legal-phoenix360"])
public_router = APIRouter(prefix="/api/public", tags=["public"])
control_router = APIRouter(prefix="/control/v1", tags=["control"], dependencies=[Depends(guard)])
CHANNELS = ("email", "sms", "whatsapp")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, {"code": code, "message": message, **extra})


# ---------------------------------------------------------------- national days (C-20261209-09) ----------
@public_router.get("/national-day")
async def national_day(region: str | None = None, user: User | None = Depends(optional_user)):
    """Is the user's country celebrating now? Country = phone number prefix, else the device region (?region=BH)."""
    from ..services import national_day as ND
    cc = ND.country_of_phone(user.phone if user else None) or (region or "")[:2]
    return await ND.current(cc)


# ---------------------------------------------------------------- store pages (C-20261208-13) ----------
@public_router.get("/stores/{slug}")
async def public_store(slug: str, db: AsyncSession = Depends(get_db)):
    """Public store card for https://wasaly.phoenixsystems.online/<store-slug>. An old slug answers redirect_to (printed QR codes)."""
    from ..services import store_slug as SS
    m, old = await SS.find(db, slug)
    if not m or not m.is_active:
        err(404, "STORE_NOT_FOUND", "Store not found.")
    ob = m.onboarding or {}
    bt = ob.get("business_type")
    return {"slug": m.slug, "redirect_to": m.slug if old else None, "url": SS.store_url(m), "name": m.name,
            "name_ar": (ob.get("values") or {}).get("business_name_ar"), "logo_url": ob.get("logo_url") or (ob.get("values") or {}).get("logo_url"),
            "business_type": bt, "experience": BTY.experience(bt, ob.get("family"))}


@public_router.get("/business-types")
async def public_business_types():
    """Copy of the ONE PCC catalog (C-20261208-08)."""
    return await BTY.catalog()


@router.get("/merchant/experience")
async def merchant_experience(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """How the merchant/partner side looks for this business type (colors, icon, terms, menu order, type features) + the client's name/logo."""
    ref = await P.tenant_ref_for(db, user)
    m = await db.get(Merchant, ref[4:]) if ref.startswith("biz_") else None
    ob = (m.onboarding or {}) if m else {}
    bt = ob.get("business_type")
    hidden = ob.get("menu_hidden") or []
    order = ob.get("menu_order") or []
    exp = BTY.experience(bt, ob.get("family"))
    menu = [k for k in order if k in exp["menu"]] + [k for k in exp["menu"] if k not in order]
    exp["menu"] = [k for k in menu if k not in hidden]
    return {**exp, "tenant_id": ref, "business": {"name": m.name, "name_ar": (ob.get("values") or {}).get("business_name_ar"),
            "logo_url": ob.get("logo_url") or (ob.get("values") or {}).get("logo_url")} if m else None}


class MenuIn(BaseModel):
    order: list[str] = Field(default_factory=list, max_length=30)
    hidden: list[str] = Field(default_factory=list, max_length=30)


@router.put("/merchant/experience/menu")
async def merchant_menu(body: MenuIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """The owner reorders or hides menu items (C-20261208-08)."""
    ref = await P.tenant_ref_for(db, user)
    m = await db.get(Merchant, ref[4:]) if ref.startswith("biz_") else None
    if not m:
        err(403, "NOT_A_BUSINESS", "Only a business account can change its menu.")
    m.onboarding = {**(m.onboarding or {}), "menu_order": body.order, "menu_hidden": body.hidden}
    await db.commit()
    return await merchant_experience(user, db)


# ---------------------------------------------------------------- company (C-20261207-26) ----------
@public_router.get("/company")
async def company():
    """Legal company details pushed by PCC (unified 'company' section). Never hard-coded in the apps."""
    o = await command.owner_all()
    return {"name": o.get("company_name") or "PHOENIX AI SYSTEMS W.L.L", "name_ar": o.get("company_name_ar"),
            "cr_number": o.get("company_cr_number") or o.get("cr_number"), "legal_form": o.get("company_legal_form"),
            "cr_registered": o.get("company_cr_registered"), "cr_expiry": o.get("company_cr_expiry")}


# ---------------------------------------------------------------- legal ----------
@router.get("/legal")
async def legal(lang: str = "en"):
    idx = await P.legal_index()
    return {"company": idx["company"], "cr": idx["cr"], "contact_email": idx["contact_email"], "versions": idx["versions"],
            "links": {d: P.doc_url(d, lang) for d in P.DOCS}, "index_url": P.LEGAL_PAGES, "account_url": P.ACCOUNT_URL, "store_url": P.STORE_URL}


async def _accepted(db, uid: int) -> dict[str, str]:
    out: dict[str, str] = {}
    for a in (await db.execute(select(LegalAcceptance).where(LegalAcceptance.user_id == uid).order_by(LegalAcceptance.id))).scalars():
        out[a.document] = a.version
    return out


async def _consents(db, uid: int) -> dict[str, bool]:
    rows = {c.channel: c.granted for c in (await db.execute(select(Consent).where(Consent.user_id == uid))).scalars()}
    return {ch: bool(rows.get(ch, False)) for ch in CHANNELS}


@router.get("/legal/status")
async def legal_status(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    idx = await P.legal_index()
    acc = await _accepted(db, user.id)
    docs, needs = [], False
    for d in P.REQUIRED_DOCS:
        cur = idx["versions"].get(d)
        mine = acc.get(d)
        due = cur is not None and (mine is None or P.major(mine) < P.major(cur))
        needs = needs or due or (cur is None and mine is None)
        docs.append({"document": d, "version": cur, "accepted_version": mine, "needs_acceptance": due or (cur is None and mine is None),
                     "url_en": P.doc_url(d, "en"), "url_ar": P.doc_url(d, "ar")})
    return {"needs_acceptance": needs or user.age_confirmed_at is None, "documents": docs, "age_confirmed": user.age_confirmed_at is not None,
            "adult_confirmed": user.adult_confirmed_at is not None, "consents": await _consents(db, user.id), "min_age": 16, "paid_min_age": 21}


class AcceptIn(BaseModel):
    documents: list[str] = Field(default_factory=lambda: list(P.REQUIRED_DOCS))
    age_confirmed: bool = False  # 16+
    adult_confirmed: bool | None = None  # 21+ (payments, business accounts) or guardian approval
    marketing: dict[str, bool] | None = None


@router.post("/legal/accept")
async def legal_accept(body: AcceptIn, request: Request, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if user.age_confirmed_at is None and not body.age_confirmed:
        err(422, "AGE_CONFIRMATION_REQUIRED", "Confirm that you are 16 or older.")
    bad = [d for d in body.documents if d not in P.DOCS]
    if bad:
        err(422, "UNKNOWN_DOCUMENT", "Unknown legal document.", documents=bad)
    idx = await P.legal_index()
    now, ip, ua = utcnow(), client_ip(request), (request.headers.get("user-agent") or "")[:300]
    for d in body.documents:
        db.add(LegalAcceptance(user_id=user.id, document=d, version=idx["versions"].get(d) or "1.0", accepted_at=now, ip=ip, user_agent=ua))
    if body.age_confirmed and user.age_confirmed_at is None:
        user.age_confirmed_at = now
    if body.adult_confirmed and user.adult_confirmed_at is None:
        user.adult_confirmed_at = now
    if body.marketing:
        await _set_consents(db, user.id, body.marketing, "signup")
    await db.commit()
    return await legal_status(user, db)


async def _set_consents(db, uid: int, values: dict, source: str) -> None:
    for ch, granted in values.items():
        if ch not in CHANNELS or not isinstance(granted, bool):
            continue
        row = (await db.execute(select(Consent).where(Consent.user_id == uid, Consent.channel == ch))).scalar_one_or_none()
        if row:
            row.granted, row.source, row.updated_at = granted, source, utcnow()
        else:
            db.add(Consent(user_id=uid, channel=ch, granted=granted, source=source, updated_at=utcnow()))


@router.get("/me/consents")
async def get_consents(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    return {"consents": await _consents(db, user.id)}


@router.put("/me/consents")
async def put_consents(body: dict[str, bool], user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await _set_consents(db, user.id, body, "settings")
    await db.commit()
    return {"consents": await _consents(db, user.id)}


def unsubscribe_sig(uid: int, channel: str) -> str:
    return hmac.new(settings.secret_key.encode(), f"unsub.{uid}.{channel}".encode(), hashlib.sha256).hexdigest()[:32]


def unsubscribe_url(uid: int, channel: str) -> str:
    """One-click link for marketing e-mails (also used as the List-Unsubscribe header)."""
    return f"{settings.public_url.rstrip('/')}/api/public/unsubscribe?u={uid}&c={channel}&s={unsubscribe_sig(uid, channel)}"


async def opt_out(db, uid: int, channel: str, source: str) -> None:
    """Suppression: marketing on this channel is off until the user opts in again (e.g. WhatsApp STOP)."""
    await _set_consents(db, uid, {channel: False}, source)


@public_router.api_route("/unsubscribe", methods=["GET", "POST"], response_class=HTMLResponse)
async def unsubscribe(u: int, c: str, s: str, db: AsyncSession = Depends(get_db)):
    if c not in CHANNELS or not hmac.compare_digest(s, unsubscribe_sig(u, c)):
        err(400, "UNSUBSCRIBE_LINK_INVALID", "This unsubscribe link is not valid.")
    if await db.get(User, u):
        await opt_out(db, u, c, "unsubscribe_link")
        await db.commit()
    return HTMLResponse("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                        "<p style='font-family:sans-serif;padding:24px'>You are unsubscribed. / تم إلغاء الاشتراك.</p>")


# ---------------------------------------------------------------- export my data ----------
_HIDDEN = ("encrypted", "hash", "token", "secret", "password")


def _row(o) -> dict:
    return {c.name: getattr(o, c.name) for c in o.__table__.columns if not any(h in c.name for h in _HIDDEN)}


@router.post("/me/export", status_code=202)
async def request_export(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if await _hit(f"rl:export:{user.id}", 86400) > 3:
        err(429, "RATE_LIMITED", "Too many export requests. Try again tomorrow.")
    raw = secrets.token_urlsafe(32)
    exp = utcnow() + timedelta(hours=24)
    db.add(DataExport(user_id=user.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(), expires_at=exp))
    await db.commit()
    return {"url": f"{settings.public_url.rstrip('/')}/api/public/export/{raw}", "expires_at": exp.isoformat(), "format": "json"}


@public_router.get("/export/{token}")
async def download_export(token: str, db: AsyncSession = Depends(get_db)):
    x = (await db.execute(select(DataExport).where(DataExport.token_hash == hashlib.sha256(token.encode()).hexdigest()))).scalar_one_or_none()
    if not x or x.expires_at < utcnow():
        err(404, "EXPORT_LINK_EXPIRED", "This export link has expired. Request a new one in the app.")
    u = await db.get(User, x.user_id)
    data: dict = {"generated_at": utcnow().isoformat(), "profile": user_public(u)}
    for name, model in (("orders", Order), ("payments", Payment), ("ratings", Rating), ("saved_places", SavedPlace),
                        ("notifications", Notification), ("complaints", Complaint), ("legal_acceptances", LegalAcceptance), ("consents", Consent)):
        cols = model.__table__.columns
        conds = [cols[k] == u.id for k in ("user_id", "customer_id", "driver_id", "rater_id") if k in cols]
        if not conds:
            continue
        rows = (await db.execute(select(model).where(or_(*conds)).limit(5000))).scalars().all()
        data[name] = [_row(r) for r in rows]
    x.downloaded_at = utcnow()
    await db.commit()
    return Response(json.dumps(data, ensure_ascii=False, default=str, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="wasaly-data-{u.id}.json"'})


# C-20261211-06: no plans endpoint in Wasaly; Phoenix 360 (https://id.phoenixsystems.online/billing) is the only plan system.


# ---------------------------------------------------------------- Phoenix Store: banner + owned items ----------
@router.get("/store/banner")
async def store_banner(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ref = await P.tenant_ref_for(db, user)
    st, j = await P.pcc_call("GET", f"/sys360/{command.SYSTEM_CODE}/banners", params={"tenant_id": ref})
    if st != 200 or not isinstance(j, dict):
        return {"rotate_seconds": 8, "hide_hours": 24, "store_url": P.STORE_URL, "items": []}
    j.setdefault("store_url", P.STORE_URL)
    return j


class BannerEventIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=120)
    event: str = Field(pattern="^(impression|click)$")


@router.post("/store/banner-events", status_code=202)
async def banner_event(body: BannerEventIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ref = await P.tenant_ref_for(db, user)
    await P.pcc_call("POST", f"/sys360/{command.SYSTEM_CODE}/banner-events", payload={"item_id": body.item_id, "event": body.event, "tenant_id": ref})
    return {"ok": True}


def _spec(items: list[TenantEntitlement], key: str | None):
    return next((i.spec for i in items if i.item_key == key), None) if key else None


_THEME_WARNED: set = set()  # one alert per tenant/item per process


def _theme_spec(items: list[TenantEntitlement], user: User, ref: str):
    """C-20261213-12: the chosen theme as a safe v1 spec; an unusable spec falls back to the default theme (None)
    and PCC gets one store.theme_invalid event."""
    raw = _spec(items, user.theme_key)
    if raw is None:
        return None
    spec = TS.normalize(raw)
    if spec is None and (ref, user.theme_key) not in _THEME_WARNED:
        _THEME_WARNED.add((ref, user.theme_key))
        command.emit("warning", "store.theme_invalid", "Invalid store theme spec", f"{user.theme_key} for {ref}: default theme used.",
                     {"tenant_id": ref, "key": user.theme_key})
    return spec


@router.get("/me/store")
async def my_store(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ref = await P.tenant_ref_for(db, user)
    items = await P.owned(db, ref)
    page = None
    if ref.startswith("biz_"):
        from ..services import store_slug as SS
        m = await db.get(Merchant, ref[4:])
        if m:
            if not m.slug:
                await SS.ensure_slug(db, m)
                await db.commit()
            ob = m.onboarding or {}
            page = {"url": SS.store_url(m), "slug": m.slug, "name": m.name, "name_ar": (ob.get("values") or {}).get("business_name_ar"),
                    "logo_url": ob.get("logo_url") or (ob.get("values") or {}).get("logo_url")}
    return {"tenant_id": ref, "account_url": P.ACCOUNT_URL, "store_url": P.STORE_URL, "public_page": page,
            "public_url": page["url"] if page else settings.public_url,
            "owned": [{"key": i.item_key, "kind": P.row_kind(i), "spec": TS.normalize(i.spec) if P.row_kind(i) == "theme" else i.spec}
                      for i in items],
            "theme_key": user.theme_key, "qr_key": user.qr_key, "theme_spec": _theme_spec(items, user, ref),
            "qr_spec": _spec(items, user.qr_key)}


class SelectionIn(BaseModel):
    theme_key: str | None = None
    qr_key: str | None = None


@router.put("/me/store/selection")
async def store_selection(body: SelectionIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    items = {i.item_key: i for i in await P.owned(db, await P.tenant_ref_for(db, user))}
    for fld, kind in (("theme_key", "theme"), ("qr_key", "qr")):
        if fld in body.model_fields_set:
            v = getattr(body, fld)
            if v and (v not in items or P.row_kind(items[v]) != kind):
                err(422, "ITEM_NOT_OWNED", "This item is not owned.", key=v)
            setattr(user, fld, v or None)
    await db.commit()
    return await my_store(user, db)


# ---------------------------------------------------------------- PCC: onboarding (C-20261203-02 B, -06 3e) ----------
COUNTRIES = {"BH": "BHD", "SA": "SAR", "AE": "AED", "KW": "KWD", "QA": "QAR", "OM": "OMR", "EG": "EGP"}
ID_CARD = {"BH": "CPR", "SA": "National ID / Iqama", "AE": "Emirates ID", "KW": "Civil ID", "QA": "QID", "OM": "Resident card", "EG": "National ID"}
# Business types: PCC catalog only (C-20261208-08), see services/business_types.py.


async def _schema(country: str) -> dict:
    c = country.upper() if country and country.upper() in COUNTRIES else "BH"
    bt = {"key": "business_type", "required": True, "source": BTY.CATALOG_URL,
          "options": [{"value": k, "label": t.get("en"), "label_ar": t.get("ar"), "family": t["group"]} for k, t in (await BTY.types()).items()]}
    return {
        "system": "wasaly", "country": c, "currency": COUNTRIES[c], "countries": [{"code": k, "currency": v} for k, v in COUNTRIES.items()],
        "account_types": ["company", "individual"],
        "fields": {
            "company": [{"key": "business_name", "required": True, "source": "cr"}, {"key": "business_name_ar", "required": False, "source": "cr"},
                        {"key": "cr_number", "required": False, "source": "cr"}, bt, {"key": "phone", "required": True},
                        {"key": "email", "required": False}, {"key": "area", "required": False}],
            "individual": [{"key": "full_name", "required": True}, bt, {"key": "phone", "required": True}, {"key": "email", "required": False}],
        },
        "id_card": ID_CARD[c],
        "billing": {"central": True, "note": "Phoenix 360: plans, contract, payment requests and receipts are handled by PCC and id.phoenixsystems.online."},
        "login": "Phoenix ID only (pid_user_id); no local password.",
    }


FEATURES = [
    {"key": "delivery_api", "name": "Delivery API (orders, quotes, webhooks)", "name_en": "Delivery API (orders, quotes, webhooks)"},
    {"key": "partner_portal", "name": "Partner portal (team, deliveries, statements)", "name_en": "Partner portal (team, deliveries, statements)"},
    {"key": "live_tracking", "name": "Live tracking links for customers", "name_en": "Live tracking links for customers"},
    {"key": "bulk_orders", "name": "Bulk and scheduled orders", "name_en": "Bulk and scheduled orders"},
    {"key": "corporate_rides", "name": "Corporate rides for staff", "name_en": "Corporate rides for staff"},
]


@control_router.get("/onboarding/schema")
async def onboarding_schema(country: str = "BH"):
    return await _schema(country)


@control_router.get("/onboarding/features")
async def onboarding_features(business_type: str | None = None, country: str = "BH"):
    return {"business_type": business_type, "country": country.upper(), "items": FEATURES,
            "experience": BTY.experience(business_type, (await BTY.types()).get(business_type or "", {}).get("group"))}


async def _merchant(db, tid: str) -> Merchant:
    m = await db.get(Merchant, tid[4:]) if tid.startswith("biz_") else None
    if not m:
        err(404, "TENANT_NOT_FOUND", "Tenant not found.")
    return m


def _tenant(m: Merchant) -> dict:
    return {"tenant_id": P.merchant_ref(m.id), "name": m.name, "phone": m.phone, "account_type": m.account_type, "pid_user_id": m.pid_user_id,
            "status": "active" if m.is_active else "suspended", "country": (m.onboarding or {}).get("country", "BH"),
            "currency": (m.onboarding or {}).get("currency", "BHD"), "business_type": (m.onboarding or {}).get("business_type"), "trial_ends_at": m.trial_ends_at.isoformat() if m.trial_ends_at else None,
            "pid_roles": ["business_owner"], "created_at": m.created_at.isoformat() if m.created_at else None,
            "plan": (m.onboarding or {}).get("plan"), "limits": (m.onboarding or {}).get("limits")}


@control_router.post("/onboarding/tenants", status_code=201)
async def onboarding_tenant(request: Request, a: User = Depends(actor_dep), db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    kind = b.get("account_type") or "company"
    if kind not in ("company", "individual"):
        err(422, "VALIDATION_ERROR", "account_type must be company or individual.", field="account_type")
    pid = str(b.get("pid_user_id") or "").strip()
    if not pid:
        err(422, "FIELD_REQUIRED", "pid_user_id is required.", field="pid_user_id")
    vals = dict(b.get("values")) if isinstance(b.get("values"), dict) else {}
    for k, v in b.items():  # flat body (C-20261203-13 shape): top-level keys fill the values, unknown keys ignored
        if k not in ("values", "billing", "features", "feature_prices", "phoenix_plan", "login_identifier", "pid_user_id") and not isinstance(v, (dict, list)):
            vals.setdefault(k, v)
    login = b.get("login_identifier") if isinstance(b.get("login_identifier"), dict) else {}
    name = str(vals.get("business_name") or vals.get("name") or vals.get("full_name") or vals.get("owner_name") or "").strip()
    if len(name) < 2:
        err(422, "FIELD_REQUIRED", "values.business_name (or full_name) is required.", field="values.business_name")
    btype = str(vals.get("business_type") or "").strip().lower()
    bts = await BTY.types()
    if btype not in bts:
        err(422, "BUSINESS_TYPE_REQUIRED", "Choose a supported business type.", field="business_type")
    country = str(b.get("country") or vals.get("country") or "BH").upper()
    if country not in COUNTRIES:
        err(422, "COUNTRY_NOT_SUPPORTED", "This country is not supported.", field="country")
    currency = str(b.get("currency") or vals.get("currency") or COUNTRIES[country]).upper()
    if currency not in FX.SUPPORTED:  # C-20261223-02: local currency, USD or any Arab currency
        err(422, "CURRENCY_NOT_SUPPORTED", "This currency is not supported.", field="currency")
    existing = (await db.execute(select(Merchant).where(Merchant.pid_user_id == pid))).scalars().first()
    if existing:
        return {**_tenant(existing), "existed": True}
    mid = str(uuid.uuid4())
    hidden = User(full_name=name[:120], phone="M" + mid.replace("-", "")[:12], password_hash=hash_password(secrets.token_urlsafe(24)),
                  role=Role.CUSTOMER, account_status=AccountStatus.APPROVED, phone_verified=True, approved_at=utcnow())
    db.add(hidden)
    await db.flush()
    o = await command.owner_all()
    try:  # C-20261203-08: no free period by default; services start only after payment (PCC sends status active)
        free_days = int(o.get("launch_free_days") or 0)
    except ValueError:
        free_days = 0
    mkind = {"transport": "SHIPPING", "delivery": "AGGREGATOR"}.get(btype, "MERCHANT")
    m = Merchant(id=mid, name=name[:120], phone=(str(vals.get("phone") or vals.get("owner_phone") or login.get("phone") or "")[:32] or None), user_id=hidden.id,
                 api_key_hash=M.hash_key("wk_live_" + secrets.token_urlsafe(32)), signing_secret_encrypted=encrypt(secrets.token_urlsafe(32)),
                 created_by=a.id, kind=mkind, pid_user_id=pid, account_type=kind, is_active=False,
                 trial_ends_at=utcnow() + timedelta(days=free_days) if free_days > 0 else None,
                 onboarding={"values": vals, "billing": b.get("billing"), "features": b.get("features"), "login_identifier": login,
                             "business_type": btype, "family": bts[btype]["group"], "country": country, "currency": currency,
                             "phoenix_plan": b.get("phoenix_plan"), "feature_prices": b.get("feature_prices")})
    db.add(m)
    await db.flush()
    from ..services.store_slug import ensure_slug
    await ensure_slug(db, m)
    owner = (await db.execute(select(User).where(User.phoenix_sub == pid))).scalar_one_or_none()
    if owner:
        db.add(MerchantMember(merchant_id=mid, user_id=owner.id, role="OWNER", is_active=True))
    for f in b.get("features") or []:
        key = f if isinstance(f, str) else (f.get("key") if isinstance(f, dict) else None)
        if key:
            db.add(TenantEntitlement(tenant_ref=P.merchant_ref(mid), item_key=str(key)[:120], kind="feature", source="onboarding", created_at=utcnow()))
    pcc_audit(db, a, "TENANT_ONBOARDED", "merchant", mid, details={"account_type": kind})  # no personal values in the audit
    await db.commit()
    return {**_tenant(m), "existed": False}


@control_router.get("/onboarding/tenants/{tid}")
async def onboarding_tenant_get(tid: str, db: AsyncSession = Depends(get_db)):
    return _tenant(await _merchant(db, tid))


async def set_business_status(db, a: User, tid: str, status: str, b: dict | None = None) -> dict:
    """POST /control/v1/tenants/{biz_...}/status from Phoenix 360 (service on/off, non-payment).
    C-20261206-12: also carries plan (starter|basic|advanced) and limits {systems, users, branches, sanad_conversations,
    sada_minutes, reports, support_hours} (null = unlimited); stored on the tenant and enforced (team size)."""
    m = await _merchant(db, tid)
    if status not in ("active", "suspended"):
        err(422, "VALIDATION_ERROR", "status must be active or suspended.", field="status")
    m.is_active = status == "active"
    b = b or {}
    ob0 = dict(m.onboarding or {})  # C-20261211-39: remember why the service is off (app shows "not in your Phoenix 360 plan"); data kept
    ob0["status_source"] = str(b.get("source") or "pcc")[:40] if status == "suspended" else None
    ob0["status_reason"] = str(b.get("reason") or "")[:80] or None if status == "suspended" else None
    m.onboarding = ob0
    if b.get("plan") in ("starter", "basic", "advanced") or isinstance(b.get("limits"), dict):
        ob = dict(m.onboarding or {})
        if b.get("plan") in ("starter", "basic", "advanced"):
            ob["plan"] = b["plan"]
        if isinstance(b.get("limits"), dict):
            ob["limits"] = b["limits"]
        m.onboarding = ob
    pcc_audit(db, a, "TENANT_STATUS", "merchant", m.id, details={"status": status})
    await db.commit()
    return _tenant(m)


# ---------------------------------------------------------------- PCC: entitlements (C-20261203-04 H, -05 C) ----------
async def _tenant_ref(db, tid: str) -> str:
    if tid.startswith("biz_"):
        return P.merchant_ref((await _merchant(db, tid)).id)
    uid = tid[1:] if tid.startswith("u") else tid
    if not uid.isdigit() or not await db.get(User, int(uid)):
        err(404, "TENANT_NOT_FOUND", "Tenant not found.")
    return f"u{uid}"


@control_router.post("/entitlements/{tenant_id}")
async def entitlements(tenant_id: str, request: Request, a: User = Depends(actor_dep), db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    ref = await _tenant_ref(db, tenant_id)
    raw = list(b.get("store_items") or []) + list(b.get("items") or []) + list(b.get("features") or [])
    have = {i.item_key: i for i in await P.owned(db, ref)}
    added = []
    for it in raw:
        key = it if isinstance(it, str) else (it.get("key") if isinstance(it, dict) else None)
        if not key:
            continue
        key = str(key)[:120]
        spec = it.get("spec") if isinstance(it, dict) and isinstance(it.get("spec"), dict) else None
        # C-20261213-12: developer themes use keys like 'dev_<devid>_<slug>'; the kind comes from the item type or spec.
        kind = P.item_kind(key, (it.get("type") or it.get("kind")) if isinstance(it, dict) else None, spec)
        if kind == "theme" and spec is not None and TS.normalize(spec) is None:
            command.emit("warning", "store.theme_invalid", "Invalid store theme spec", f"{key} for {ref}: default theme used.",
                         {"tenant_id": ref, "key": key})
        if key in have:
            if spec:
                have[key].spec = spec
            if have[key].kind != kind and kind != "feature":
                have[key].kind = kind
            continue
        row = TenantEntitlement(tenant_ref=ref, item_key=key, kind=kind, spec=spec, source=str(b.get("source") or "pcc")[:30],
                                invoice=(str(b["invoice"])[:60] if b.get("invoice") else None), created_at=utcnow())
        db.add(row)
        have[key] = row
        added.append(key)
    pcc_audit(db, a, "ENTITLEMENTS", "tenant", ref, details={"added": added})
    await db.commit()
    return {"tenant_id": ref, "added": added, "owned": sorted(have)}


@control_router.get("/store-items")
async def store_items():
    """The Phoenix Store catalogue is owned by PCC; Wasaly has no own store items to import."""
    return {"items": []}
