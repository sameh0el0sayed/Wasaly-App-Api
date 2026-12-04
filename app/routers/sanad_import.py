"""Sanad -> Wasaly accounts (owner 2026-12-05). Sanad collects drivers and customers on WhatsApp / web, verifies the phone,
the MOI ownership certificate and the plate, keeps the consent, then PUSHES each person here. Upsert by phone (E.164),
external_id = Sanad id. Imported drivers start PENDING_APPROVAL and finish Phoenix ID KYC + licence in the app; nothing is
auto-approved. No CPR or certificate image is received. Photos come as HTTPS signed URLs and are copied at once."""
import secrets
import uuid
from datetime import date, datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..constants import AccountStatus, Role
from ..database import get_db
from ..models import DriverProfile, SanadLink, SavedPlace, ServiceArea, UploadedFile, User, Vehicle, utcnow
from ..security import encrypt, hash_password, normalize_phone
from ..services import command
from ..services.files import ALLOWED, MAGIC, put_bytes
from .control import body_json, guard

router = APIRouter(prefix="/control/v1/sanad", tags=["control"], dependencies=[Depends(guard)])
VEHICLE_TYPES = {"SEDAN": 4, "HATCHBACK": 4, "SUV": 6, "VAN": 7, "PICKUP": 2}
MAX_PHOTO = 8 * 1024 * 1024


class ItemError(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None):
        self.status, self.code, self.message, self.field = status, code, message, field


def _need(d: dict, key: str, path: str = ""):
    v = d.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        raise ItemError(422, "VALIDATION_ERROR", f"{path}{key} is required.", f"{path}{key}")
    return v


def _ts(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


async def _photo(db, owner_id: int, url: str | None, kind: str) -> str | None:
    """Copies a Sanad signed URL into Wasaly storage. Returns the file_key or None (caller adds a warning)."""
    if not url or not str(url).startswith("https://"):
        return None
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as c:
            r = await c.get(str(url))
        data = r.content if r.status_code == 200 else b""
    except Exception:  # noqa: BLE001
        return None
    sniffed = next((t for sig, t in MAGIC.items() if data.startswith(sig)), None)
    if not data or len(data) > MAX_PHOTO or sniffed not in ALLOWED or sniffed == "application/pdf":
        return None
    key = f"sanad_{kind}/{uuid.uuid4().hex}{ALLOWED[sniffed]}"
    await put_bytes(key, data, sniffed)
    db.add(UploadedFile(file_key=key, owner_id=owner_id, original_name=f"sanad-{kind}", content_type=sniffed, size=len(data)))
    return key


async def _account(db, b: dict, role: str) -> tuple[User, bool, SanadLink]:
    ext = str(_need(b, "external_id"))[:80]
    try:
        phone = normalize_phone(str(_need(b, "phone")))
    except ValueError:
        raise ItemError(422, "VALIDATION_ERROR", "phone is not a valid number.", "phone") from None
    _need(b, "consent_at")
    lang = b.get("lang") if b.get("lang") in ("en", "ar") else "en"
    name = str(b.get("full_name") or b.get("name") or "").strip()[:120]
    if len(name) < 2:
        raise ItemError(422, "VALIDATION_ERROR", "full_name is required.", "full_name")
    u = (await db.execute(select(User).where(User.phone == phone))).scalar_one_or_none()
    created = False
    if u:
        if u.account_status == AccountStatus.BANNED:
            raise ItemError(403, "ACCOUNT_BANNED", "This phone belongs to a banned account.")
        if u.role != role:
            raise ItemError(409, "PHONE_ROLE_CONFLICT", f"This phone is already a {u.role.lower()} account.", "phone")
    else:
        u = User(full_name=name, phone=phone, password_hash=hash_password(secrets.token_urlsafe(24)), role=role, phone_verified=True,
                 account_status=AccountStatus.PENDING_APPROVAL if role == Role.DRIVER else AccountStatus.APPROVED, language=lang)
        db.add(u)
        await db.flush()
        created = True
    link = (await db.execute(select(SanadLink).where(SanadLink.kind == role.lower(), SanadLink.external_id == ext))).scalar_one_or_none()
    if link and link.user_id != u.id:
        raise ItemError(409, "EXTERNAL_ID_CONFLICT", "This external_id is linked to another phone.", "external_id")
    if not link:
        link = SanadLink(kind=role.lower(), external_id=ext, user_id=u.id, created_at=utcnow())
        db.add(link)
    link.updated_at = utcnow()
    return u, created, link


async def _areas(db, names) -> tuple[list[str], list[str]]:
    if not names:
        return [], []
    if names == ["*"] or names == "*":
        return ["*"], []
    known = {a.name.lower(): a.name for a in (await db.execute(select(ServiceArea).where(ServiceArea.is_active.is_(True)))).scalars()}
    ok = [known[str(n).strip().lower()] for n in names if str(n).strip().lower() in known]
    return ok, (["AREA_UNKNOWN"] if len(ok) < len(names) else [])


async def upsert_driver(db, b: dict) -> dict:
    v = _need(b, "vehicle")
    if not isinstance(v, dict):
        raise ItemError(422, "VALIDATION_ERROR", "vehicle must be an object.", "vehicle")
    for k in ("make", "model", "year", "colour", "plate_number"):
        _need(v, k, "vehicle.")
    ver = b.get("verification") if isinstance(b.get("verification"), dict) else {}
    if ver.get("ownership_certificate") != "verified":
        raise ItemError(422, "VALIDATION_ERROR", "verification.ownership_certificate must be verified.", "verification.ownership_certificate")
    plate = str(v["plate_number"]).strip().upper()[:20]
    u, created, link = await _account(db, b, Role.DRIVER)
    other = (await db.execute(select(Vehicle).where(func.upper(Vehicle.plate_number) == plate, Vehicle.driver_id != u.id))).scalar_one_or_none()
    if other:
        raise ItemError(409, "PLATE_IN_USE", "This plate is registered to another driver.", "vehicle.plate_number")
    warnings: list[str] = []
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == u.id))).scalar_one_or_none()
    lic = str(b.get("licence_number") or "")
    exp = None
    try:
        exp = date.fromisoformat(str(b.get("licence_expiry"))) if b.get("licence_expiry") else None
    except ValueError:
        warnings.append("LICENCE_EXPIRY_INVALID")
    if not p:
        # Licence is completed in the app (Phoenix ID KYC + licence photos): placeholder values keep corrections open.
        p = DriverProfile(user_id=u.id, license_number_encrypted=encrypt(lic), license_expiry_date=exp or date(2000, 1, 1),
                          has_open_corrections=not (lic and exp), driver_status=AccountStatus.PENDING_APPROVAL)
        db.add(p)
    elif lic and exp:
        p.license_number_encrypted, p.license_expiry_date = encrypt(lic), exp
    pu = _ts(b.get("premium_until"))
    if b.get("tier") == "premium" and pu and (not p.premium_until or pu > p.premium_until):
        p.premium_until = pu  # PCC payment confirmation stays the source of truth; VIP trips still need the in-app car check
    vt = str(b.get("vehicle_type") or "SEDAN").upper()
    if vt not in VEHICLE_TYPES:
        warnings.append("VEHICLE_TYPE_UNKNOWN")
        vt = "SEDAN"
    seats = int(b.get("seats") or VEHICLE_TYPES[vt])
    car = (await db.execute(select(Vehicle).where(Vehicle.driver_id == u.id))).scalar_one_or_none()
    if not car:
        car = Vehicle(driver_id=u.id, passenger_capacity=seats)
        db.add(car)
    car.make, car.model, car.year, car.color = str(v["make"])[:60], str(v["model"])[:60], int(v["year"]), str(v["colour"])[:30]
    car.plate_number, car.vehicle_type, car.seats, car.passenger_capacity = plate, vt, seats, seats
    photos = b.get("photos") if isinstance(b.get("photos"), dict) else {}
    if photos.get("personal") and not u.profile_photo:
        u.profile_photo = await _photo(db, u.id, photos.get("personal"), "personal") or u.profile_photo
        if not u.profile_photo:
            warnings.append("PHOTO_FAILED")
    car_photo = await _photo(db, u.id, photos.get("car"), "car") if photos.get("car") else None
    if photos.get("car") and not car_photo:
        warnings.append("PHOTO_FAILED")
    areas, w = await _areas(db, b.get("areas"))
    warnings += w
    wh = b.get("working_hours") if isinstance(b.get("working_hours"), dict) else None
    link.data = {**(link.data or {}), "areas": areas, "working_hours": wh, "car_photo": car_photo or (link.data or {}).get("car_photo"),
                 "verification": {k: ver.get(k) for k in ("ownership_certificate", "plate_matches_photo", "make_matches_photo")},
                 "cert_owner_name_en": ver.get("cert_owner_name_en"), "cert_owner_name_ar": ver.get("cert_owner_name_ar"),
                 "plate_type": v.get("plate_type"), "licence_from_sanad": bool(lic and exp),
                 "emergency_contact": b.get("emergency_contact"), "consent_at": b.get("consent_at"),
                 "phone_verified_at": b.get("phone_verified_at")}
    await db.flush()
    command.emit("info", "driver.imported", "Driver imported from Sanad", data={"user_id": u.id, "external_id": link.external_id, "created": created})
    return {"wasaly_user_id": u.id, "external_id": link.external_id, "phone": u.phone, "role": "driver", "status": u.account_status,
            "created": created, "warnings": sorted(set(warnings))}


async def upsert_customer(db, b: dict) -> dict:
    _need(b, "source")
    u, created, link = await _account(db, b, Role.CUSTOMER)
    warnings: list[str] = []
    text_places = {}
    for label, key in (("HOME", "home"), ("WORK", "work")):
        pl = b.get(key)
        if not pl:
            continue
        pl = pl if isinstance(pl, dict) else {"text": str(pl)}
        if pl.get("lat") is not None and pl.get("lng") is not None:
            row = (await db.execute(select(SavedPlace).where(SavedPlace.user_id == u.id, SavedPlace.label == label))).scalars().first()
            if not row:
                row = SavedPlace(user_id=u.id, label=label, name=label.title(), address="", latitude=0, longitude=0)
                db.add(row)
            row.address, row.latitude, row.longitude = str(pl.get("text") or "")[:300], float(pl["lat"]), float(pl["lng"])
        else:
            text_places[key] = str(pl.get("text") or "")[:300]  # the customer pins it on the map once
            warnings.append("PLACE_WITHOUT_LOCATION")
    areas, w = await _areas(db, [b["area"]] if b.get("area") else [])
    warnings += w
    link.data = {**(link.data or {}), "source": b.get("source"), "area": areas[0] if areas else None, "places_text": text_places,
                 "consent_at": b.get("consent_at"), "phone_verified_at": b.get("phone_verified_at")}
    await db.flush()
    command.emit("info", "customer.imported", "Customer imported from Sanad", data={"user_id": u.id, "external_id": link.external_id, "created": created})
    return {"wasaly_user_id": u.id, "external_id": link.external_id, "phone": u.phone, "role": "customer", "status": u.account_status,
            "created": created, "warnings": sorted(set(warnings))}


async def _one(db, fn, b: dict) -> dict:
    try:
        async with db.begin_nested():
            return await fn(db, b)
    except ItemError as e:
        return {"external_id": b.get("external_id"), "error": {"code": e.code, "message": e.message, "field": e.field, "status": e.status}}


@router.post("/drivers")
async def import_driver(request: Request, db: AsyncSession = Depends(get_db)):
    r = await _one(db, upsert_driver, await body_json(request))
    if "error" in r:
        raise HTTPException(r["error"]["status"], {k: v for k, v in r["error"].items() if k != "status"})
    await db.commit()
    return r


@router.post("/customers")
async def import_customer(request: Request, db: AsyncSession = Depends(get_db)):
    r = await _one(db, upsert_customer, await body_json(request))
    if "error" in r:
        raise HTTPException(r["error"]["status"], {k: v for k, v in r["error"].items() if k != "status"})
    await db.commit()
    return r


@router.post("/bulk")
async def import_bulk(request: Request, db: AsyncSession = Depends(get_db)):
    b = await body_json(request)
    drivers, customers = list(b.get("drivers") or []), list(b.get("customers") or [])
    if len(drivers) + len(customers) > 100:
        raise HTTPException(422, {"code": "BULK_TOO_LARGE", "message": "At most 100 items per call."})
    out = {"drivers": [await _one(db, upsert_driver, d) for d in drivers if isinstance(d, dict)],
           "customers": [await _one(db, upsert_customer, c) for c in customers if isinstance(c, dict)]}
    await db.commit()
    return out


@router.get("/enums")
async def enums(db: AsyncSession = Depends(get_db)):
    areas = (await db.execute(select(ServiceArea.name).where(ServiceArea.is_active.is_(True)).order_by(ServiceArea.name))).scalars().all()
    return {"areas": list(areas) + ["*"], "vehicle_types": list(VEHICLE_TYPES), "driver_status": [AccountStatus.PENDING_APPROVAL, AccountStatus.APPROVED,
            AccountStatus.NEEDS_CORRECTION, AccountStatus.REJECTED, AccountStatus.SUSPENDED], "tiers": ["normal", "premium"], "lang": ["en", "ar"],
            "sources": ["web", "whatsapp", "driver"], "photo": {"formats": ["jpeg", "png", "webp"], "max_mb": 8, "transport": "https signed url"}}
