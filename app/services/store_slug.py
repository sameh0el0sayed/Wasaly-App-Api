"""Store slugs for every public link and QR code (C-20261208-13).

https://wasaly.phoenixsystems.online/<store-slug>[/...]: the slug is the store's name in lowercase Latin letters with
dashes (Arabic transliterated), unique; on a clash the area is added, a number only when still needed. A renamed store
keeps its old slugs in slug_aliases, so printed QR codes redirect forever.
"""
import re
import unicodedata

from sqlalchemy import select

from ..models import Merchant

AR = {"ا": "a", "أ": "a", "إ": "i", "آ": "a", "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh", "د": "d", "ذ": "dh",
      "ر": "r", "ز": "z", "س": "s", "ش": "sh", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q",
      "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "ة": "a", "و": "w", "ي": "y", "ى": "a", "ئ": "e", "ؤ": "o", "ء": "", "ـ": ""}
# First path segments the web, API and old links already use.
RESERVED = {"api", "admin", "u", "control", "webhooks", "t", "r", "health", "healthz", "auth", "assets", "legal", "privacy", "terms",
            "store", "stores", "pos", "wasaly", "wasaly-api", "wasaly-admin", "delivery-api", "docs", "openapi.json", "pay", "app"}


def slugify(name: str) -> str:
    words = []
    for w in (name or "").split():
        if w.startswith("ال") and len(w) > 2:
            w = "al-" + w[2:]
        words.append("".join(AR.get(ch, ch) for ch in w))
    s = unicodedata.normalize("NFKD", " ".join(words)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return re.sub(r"-{2,}", "-", s)[:60].strip("-")


async def _taken(db, me: str | None) -> set[str]:
    rows = (await db.execute(select(Merchant.id, Merchant.slug, Merchant.slug_aliases))).all()
    out = set(RESERVED)
    for mid, slug, aliases in rows:
        if mid == me:
            out.update(aliases or [])  # own old slugs stay redirects; never reuse them as the current slug of another
            continue
        if slug:
            out.add(slug)
        out.update(aliases or [])
    return out


async def ensure_slug(db, m: Merchant) -> str:
    """Give the merchant a slug if it has none (or its name changed). Old slug -> slug_aliases."""
    base = slugify(m.name) or "store"
    if m.slug and (m.slug == base or m.slug.startswith(base + "-")):
        return m.slug
    taken = await _taken(db, m.id)
    area = slugify(str((m.onboarding or {}).get("area") or (m.onboarding or {}).get("city") or ""))
    cands = [base] + ([f"{base}-{area}"] if area else []) + [f"{base}-{n}" for n in range(2, 500)]
    new = next(c for c in cands if c not in taken or c in (m.slug_aliases or []))
    if m.slug and m.slug != new:
        m.slug_aliases = sorted({*(m.slug_aliases or []), m.slug} - {new})
    m.slug = new
    return new


async def find(db, slug: str) -> tuple[Merchant | None, bool]:
    """(merchant, is_old_slug)."""
    s = (slug or "").strip().lower()[:80]
    m = (await db.execute(select(Merchant).where(Merchant.slug == s))).scalar_one_or_none()
    if m:
        return m, False
    for m in (await db.execute(select(Merchant).where(Merchant.slug_aliases.isnot(None)))).scalars():
        if s in (m.slug_aliases or []):
            return m, True
    return None, False


async def backfill(db) -> int:
    n = 0
    for m in (await db.execute(select(Merchant).where(Merchant.slug.is_(None)))).scalars().all():
        await ensure_slug(db, m)
        await db.flush()
        n += 1
    if n:
        await db.commit()
    return n


def store_url(m: Merchant, *rest: str) -> str:
    from ..config import settings
    return "/".join([settings.public_url.rstrip("/"), m.slug or "", *rest]).rstrip("/")
