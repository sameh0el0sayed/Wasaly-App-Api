"""Phoenix 360 helpers (C-20261202-01, C-20261203-01..06): central legal versions, PCC sys360 calls, tenant refs, entitlements."""
import json
import logging
import time

import httpx
from sqlalchemy import select

from ..models import Merchant, MerchantMember, TenantEntitlement, User
from . import command

log = logging.getLogger("phoenix360")
LEGAL_URL = "https://phoenixsystems.online/control-api/api/v1/public/legal"
LEGAL_PAGES = "https://phoenixsystems.online/legal"
ACCOUNT_URL = "https://id.phoenixsystems.online/"
STORE_URL = "https://id.phoenixsystems.online/store"
REQUIRED_DOCS = ("terms", "privacy")
DOCS = ("privacy", "terms", "refunds", "cookies", "subprocessors", "accessibility", "delete-account")
_legal_cache: dict = {"at": 0.0, "v": None}


def major(version: str | None) -> int:
    try:
        return int(str(version or "0").lstrip("vV").split(".")[0])
    except ValueError:
        return 0


def _versions_from(index) -> dict[str, str]:
    """Lenient parser: {documents|docs|items: [{slug|doc|key|id, version}]} or {<doc>: {version}}."""
    out: dict[str, str] = {}
    if not isinstance(index, dict):
        return out
    for k in ("documents", "docs", "items"):
        if isinstance(index.get(k), list):
            for d in index[k]:
                if isinstance(d, dict):
                    slug = d.get("slug") or d.get("doc") or d.get("key") or d.get("id")
                    if slug and d.get("version"):
                        out[str(slug)] = str(d["version"])
    for doc in DOCS:
        v = index.get(doc)
        if isinstance(v, dict) and v.get("version"):
            out.setdefault(doc, str(v["version"]))
    return out


async def legal_index() -> dict:
    """{company, cr, contact_email, versions: {doc: version}, pages_url}. Cached 10 minutes; never raises."""
    if _legal_cache["v"] and time.time() - _legal_cache["at"] < 600:
        return _legal_cache["v"]
    v = {"company": None, "cr": None, "contact_email": None, "versions": {}, "pages_url": LEGAL_PAGES}
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(LEGAL_URL)
            idx = r.json() if r.status_code == 200 else {}
            v.update(company=idx.get("company"), cr=idx.get("cr"), contact_email=idx.get("contact_email"), versions=_versions_from(idx))
            for doc in REQUIRED_DOCS:
                if doc not in v["versions"]:
                    d = await c.get(f"{LEGAL_URL}/{doc}", params={"lang": "en"})
                    if d.status_code == 200 and d.json().get("version"):
                        v["versions"][doc] = str(d.json()["version"])
    except Exception:  # noqa: BLE001 - legal source down: keep the last good copy
        log.warning("legal index fetch failed", exc_info=True)
        if _legal_cache["v"]:
            return _legal_cache["v"]
    _legal_cache.update(at=time.time(), v=v)
    return v


def doc_url(doc: str, lang: str = "en") -> str:
    return f"{LEGAL_PAGES}/{doc}" + ("?lang=ar" if lang == "ar" else "")


# ---------------------------------------------------------------- PCC sys360 (HMAC, same signing as ingest) ----------
async def pcc_call(method: str, path: str, params: dict | None = None, payload: dict | None = None) -> tuple[int, dict]:
    """path is relative to /api/v1 and signed WITHOUT the query string. Returns (status, json) or (0, {}) when PCC is not linked."""
    link = await command.get_link()
    if not link or not link["enabled"]:
        return 0, {}
    body = json.dumps(payload, separators=(",", ":")).encode() if payload is not None else b""
    ts = str(int(time.time()))
    headers = {"X-Phoenix-Key": link["key_id"], "X-Phoenix-Timestamp": ts, "X-Phoenix-Signature": command.sign(link["secret"], method, path, body, ts)}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.request(method, f"{link['command_url'].rstrip('/')}/api/v1{path}", params=params, content=body or None, headers=headers)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}
    except Exception as e:  # noqa: BLE001
        log.warning("PCC %s %s failed: %s", method, path, type(e).__name__)
        return 0, {}


# ---------------------------------------------------------------- tenants ----------
def merchant_ref(mid: str) -> str:
    return f"biz_{mid}"


async def tenant_ref_for(db, user: User) -> str:
    """The Phoenix 360 tenant of a user: the business they own/belong to, else the user themself."""
    row = (await db.execute(select(MerchantMember.merchant_id).where(MerchantMember.user_id == user.id, MerchantMember.is_active.is_(True))
                            .order_by(MerchantMember.id).limit(1))).first()
    return merchant_ref(row[0]) if row else f"u{user.id}"


def item_kind(key: str, typ: str | None = None, spec=None) -> str:
    if typ in ("addon", "theme", "qr"):
        return typ
    p = key.split(".", 1)[0]
    if p in ("addon", "theme", "qr"):
        return p
    from .theme_spec import looks_like_theme
    return "theme" if looks_like_theme(spec) else "feature"


def row_kind(row) -> str:
    """Kind of a stored entitlement; older rows of developer themes ('dev_...') were saved as 'feature'."""
    return item_kind(row.item_key, row.kind if row.kind != "feature" else None, row.spec)


async def owned(db, tenant_ref: str) -> list[TenantEntitlement]:
    return list((await db.execute(select(TenantEntitlement).where(TenantEntitlement.tenant_ref == tenant_ref)
                                  .order_by(TenantEntitlement.id))).scalars())


async def attach_pending(db, user: User) -> None:
    """At Phoenix ID login: businesses created by PCC for this Phoenix ID account get this user as OWNER member."""
    if not user.phoenix_sub:
        return
    mids = (await db.execute(select(Merchant.id).where(Merchant.pid_user_id == user.phoenix_sub))).scalars().all()
    for mid in mids:
        exists = (await db.execute(select(MerchantMember.id).where(MerchantMember.merchant_id == mid, MerchantMember.user_id == user.id))).first()
        if not exists:
            db.add(MerchantMember(merchant_id=mid, user_id=user.id, role="OWNER", is_active=True))
