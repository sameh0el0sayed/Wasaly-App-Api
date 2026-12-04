"""Wasaly VIP (owner 2026-12-04).

Car rules: model year >= vip_min_year (2020) and a mid-size or larger car (Camry, Accord, S-Class ...).
Application: 6 photos taken in the app (outside front/back/left/right, inside front/back). Checks:
  fraud  - the same photo already used (exact or near-identical hash) by another driver or another car, photo of a screen/print,
           different cars across the photos, plate not matching the registered plate, photo edited
  rules  - year below the minimum, car smaller than mid-size
  review - model/colour/year do not clearly match what the driver registered, old photo date, AI unavailable or unsure
Gemini (model from PCC) only reports what it sees; every pass/fail decision is made here on the server."""
import hashlib
import io
import logging
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import DriverProfile, Order, User, Vehicle, VipApplication, VipPhotoHash, VipReport, utcnow
from . import command, settings_service
from .files import get_bytes

log = logging.getLogger("vip")
PHOTO_KINDS = ("front", "back", "left", "right", "interior_front", "interior_back")
SIZE_OK = {"midsize", "fullsize", "large", "luxury", "executive", "suv_midsize", "suv_large"}
VIP_TAGS = {"VIP_NOT_CLEAN", "VIP_NO_SCENT", "VIP_NO_WATER"}
PROMPT = """You are checking photos of one car for a premium ride service in Bahrain.
The driver registered: make={make}, model={model}, year={year}, colour={color}, plate={plate}.
Photos in order: {kinds}.
Answer ONLY with JSON, no text around it:
{{"make": str, "model": str, "year_min": int, "year_max": int, "colour": str,
 "size_class": "economy|compact|midsize|fullsize|luxury|suv_small|suv_midsize|suv_large|van|other",
 "is_luxury": bool, "plate_text": str or null, "same_car_in_all_photos": bool,
 "photo_of_screen_or_print": bool, "looks_edited": bool, "interior_clean": bool,
 "matches_registered_make_model": bool, "confidence": number 0..1, "notes": str (English, short)}}
year_min/year_max = the model-year range this generation of the car was built. Do not guess the plate if not readable."""


def _dhash(data: bytes) -> tuple[str, dict]:
    """64-bit difference hash + a few EXIF fields. Returns ("", {}) when Pillow cannot read the image."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        exif = {}
        try:
            raw = img.getexif()
            exif = {"software": str(raw.get(305) or ""), "datetime": str(raw.get(306) or "")}
        except Exception:  # noqa: BLE001
            pass
        g = img.convert("L").resize((9, 8))
        px = list(g.getdata())
        bits = "".join("1" if px[r * 9 + c] > px[r * 9 + c + 1] else "0" for r in range(8) for c in range(8))
        return f"{int(bits, 2):016x}", exif
    except Exception:  # noqa: BLE001
        return "", {}


def _ham(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1") if a and b else 64


def _norm(x) -> str:
    return "".join(ch for ch in str(x or "").upper() if ch.isalnum())


async def check(db: AsyncSession, app: VipApplication) -> None:
    """Runs every check and sets app.status / reason_codes / fraud / is_luxury. Never raises."""
    s = await settings_service.get_all(db)
    d = app.declared or {}
    reasons: list[str] = []
    fraud: list[str] = []
    review: list[str] = []
    files: list[tuple[str, bytes]] = []
    now = utcnow()
    # 1) duplicates + EXIF
    for kind in PHOTO_KINDS:
        key = (app.photos or {}).get(kind)
        try:
            data = await get_bytes(key)
        except Exception:  # noqa: BLE001
            reasons.append("PHOTO_MISSING")
            continue
        mime = "image/png" if data[:4] == b"\x89PNG" else "image/webp" if data[8:12] == b"WEBP" else "image/jpeg"
        files.append((mime, data))
        sha = hashlib.sha256(data).hexdigest()
        dh, exif = _dhash(data)
        others = (await db.execute(select(VipPhotoHash).where(VipPhotoHash.driver_id != app.driver_id))).scalars().all() if dh else []
        if any(o.sha256 == sha or _ham(o.dhash, dh) <= 5 for o in others):
            fraud.append("PHOTO_USED_BY_ANOTHER_DRIVER")
        if any(x in (exif.get("software") or "").lower() for x in ("photoshop", "lightroom", "snapseed", "picsart", "gimp", "canva")):
            fraud.append("PHOTO_EDITED")
        if exif.get("datetime"):
            try:
                from datetime import datetime
                taken = datetime.strptime(exif["datetime"], "%Y:%m:%d %H:%M:%S")
                if (now.replace(tzinfo=None) - taken).days > 7:
                    review.append("PHOTO_OLD")
            except ValueError:
                pass
        db.add(VipPhotoHash(application_id=app.id, driver_id=app.driver_id, kind=kind, sha256=sha, dhash=dh or "0" * 16, created_at=now))
    if not app.captured_in_app:
        review.append("NOT_CAPTURED_IN_APP")
    # 2) rules from the registered car
    min_year = int(s["vip_min_year"])
    year = int(d.get("year") or 0)
    if year < min_year:
        reasons.append("MODEL_YEAR_TOO_OLD")
    # 3) AI on the photos
    ai = None
    if files and "PHOTO_MISSING" not in reasons:
        try:
            from .ai_review import _gemini_json
            ai = await _gemini_json(PROMPT.format(make=d.get("make"), model=d.get("model"), year=year, color=d.get("color"),
                                                  plate=d.get("plate_number"), kinds=", ".join(PHOTO_KINDS)), files)
        except Exception as e:  # noqa: BLE001
            log.warning("vip AI check failed: %s", type(e).__name__)
            review.append("AI_UNAVAILABLE")
    if ai:
        if ai.get("photo_of_screen_or_print"):
            fraud.append("PHOTO_OF_SCREEN")
        if ai.get("same_car_in_all_photos") is False:
            fraud.append("DIFFERENT_CARS")
        if ai.get("looks_edited"):
            fraud.append("PHOTO_EDITED")
        plate = _norm(ai.get("plate_text"))
        if plate and len(plate) >= 3 and plate not in _norm(d.get("plate_number")) and _norm(d.get("plate_number")) not in plate:
            fraud.append("PLATE_MISMATCH")
        size = str(ai.get("size_class") or "").lower()
        if size and size not in SIZE_OK and not ai.get("is_luxury"):
            reasons.append("CAR_TOO_SMALL")
        try:
            if int(ai.get("year_max") or 9999) < year - 1:  # the car shown was not built in the registered year
                fraud.append("MODEL_YEAR_MISMATCH")
        except (TypeError, ValueError):
            pass
        if ai.get("matches_registered_make_model") is False:
            review.append("MAKE_MODEL_MISMATCH")
        if _norm(ai.get("colour")) and _norm(d.get("color")) and _norm(ai.get("colour"))[:3] != _norm(d.get("color"))[:3]:
            review.append("COLOUR_MISMATCH")
        if float(ai.get("confidence") or 0) < 0.6:
            review.append("AI_NOT_SURE")
        app.is_luxury = bool(ai.get("is_luxury"))
    app.ai_result = ai
    fraud = sorted(set(fraud))
    app.fraud = bool(fraud)
    if fraud or reasons:
        app.status = "REJECTED"
    elif review:
        app.status = "REVIEW"
    else:
        app.status = "APPROVED"
    app.reason_codes = fraud + sorted(set(reasons)) + sorted(set(review))
    if app.status != "REVIEW":
        app.decided_at = now


async def apply_decision(db: AsyncSession, app: VipApplication) -> None:
    """Moves the driver profile / vehicle to the application's result and tells the driver."""
    from .notifications import notify
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == app.driver_id))).scalar_one()
    v = (await db.execute(select(Vehicle).where(Vehicle.driver_id == app.driver_id))).scalar_one_or_none()
    p.vip_status, p.vip_reason = app.status, (app.reason_codes or [None])[0]
    if app.status == "APPROVED":
        p.vip_luxury = bool(app.is_luxury)
        if v:
            v.vehicle_class = "VIP"
        await notify(db, app.driver_id, "VIP_APPROVED", "Wasaly VIP", "Your car is approved for Wasaly VIP. Subscribe to start receiving VIP trips.")
    elif app.status == "REJECTED":
        since = utcnow() - timedelta(days=30)
        n = (await db.execute(select(func.count()).select_from(VipApplication).where(
            VipApplication.driver_id == app.driver_id, VipApplication.status == "REJECTED", VipApplication.created_at >= since))).scalar_one()
        limit = int((await settings_service.get_all(db))["vip_rejections_limit"])
        if n >= limit:
            p.vip_blocked_until = utcnow() + timedelta(days=30)
        if app.fraud:
            command.emit("warning", "driver.vip_fraud", "Wasaly VIP application flagged as fraud",
                         data={"driver_id": app.driver_id, "application_id": app.id, "reasons": app.reason_codes})
            from .payments import notify_admins
            await notify_admins(db, "VIP_FRAUD", "Wasaly VIP: suspected fraud", f"Driver #{app.driver_id}: {', '.join(app.reason_codes or [])}")
        await notify(db, app.driver_id, "VIP_REJECTED", "Wasaly VIP", "Your Wasaly VIP request was not accepted.",
                     data={"reasons": app.reason_codes})
    else:
        from .payments import notify_admins
        await notify_admins(db, "VIP_REVIEW", "Wasaly VIP request to review", f"Driver #{app.driver_id}: {', '.join(app.reason_codes or [])}")


def eligible(p: DriverProfile | None) -> bool:
    """A driver receives VIP trips only with an approved car AND an active premium subscription."""
    return bool(p and p.vip_status == "APPROVED" and p.premium_until and p.premium_until > utcnow())


async def fees(db: AsyncSession) -> tuple[Decimal, Decimal, Decimal]:
    s = await settings_service.get_all(db)
    return Decimal(s["vip_fee"]), Decimal(s["vip_driver_share"]), Decimal(s["vip_new_model_fee"])


async def apply_trip_fee(db: AsyncSession, o: Order) -> None:
    """At trip completion: customer pays trip + VIP fee (+ new-model fee for a current-year luxury car).
    Driver gets vip_driver_share (+ the whole new-model fee); the company keeps the rest of the VIP fee."""
    if (o.vehicle_class or "").upper() != "VIP" or not o.vip_fee:
        return
    fee, share, new_model = await fees(db)
    fee, share = Decimal(o.vip_fee), min(Decimal(o.vip_driver_share if o.vip_driver_share is not None else share), Decimal(o.vip_fee))
    bonus = Decimal(0)
    v = (await db.execute(select(Vehicle).where(Vehicle.driver_id == o.driver_id))).scalar_one_or_none()
    p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == o.driver_id))).scalar_one_or_none()
    if v and p and p.vip_luxury and int(v.year or 0) >= utcnow().year:
        bonus = new_model
    o.vip_fee, o.vip_driver_share = fee + bonus, share + bonus
    o.customer_total = (o.customer_total or 0) + fee + bonus
    o.driver_earning = (o.driver_earning or 0) + share + bonus
    o.commission = (o.commission or 0) + (fee - share)


async def report(db: AsyncSession, o: Order, customer_id: int, tags: list[str]) -> None:
    """VIP checklist from the customer's rating. 3 reports in 30 days suspend VIP until an admin reinstates it."""
    bad = sorted(set(tags) & VIP_TAGS)
    if (o.vehicle_class or "").upper() != "VIP" or not bad or not o.driver_id:
        return
    db.add(VipReport(driver_id=o.driver_id, order_id=o.id, customer_id=customer_id, tags=bad, created_at=utcnow()))
    await db.flush()
    s = await settings_service.get_all(db)
    since = utcnow() - timedelta(days=int(s["vip_reports_days"]))
    n = (await db.execute(select(func.count()).select_from(VipReport).where(VipReport.driver_id == o.driver_id, VipReport.created_at >= since))).scalar_one()
    if n >= int(s["vip_reports_limit"]):
        p = (await db.execute(select(DriverProfile).where(DriverProfile.user_id == o.driver_id))).scalar_one_or_none()
        if p and p.vip_status == "APPROVED":
            p.vip_status, p.vip_reason = "SUSPENDED", "TOO_MANY_REPORTS"
            from .notifications import notify
            from .payments import notify_admins
            await notify(db, o.driver_id, "VIP_SUSPENDED", "Wasaly VIP", "Wasaly VIP is paused after repeated customer reports. The admin will review it.")
            await notify_admins(db, "VIP_SUSPENDED", "Wasaly VIP suspended", f"Driver #{o.driver_id}: {n} reports in {s['vip_reports_days']} days")
            command.emit("warning", "driver.vip_suspended", "Wasaly VIP suspended after reports", data={"driver_id": o.driver_id, "reports": n})


async def declared(db: AsyncSession, u: User) -> tuple[Vehicle | None, dict]:
    v = (await db.execute(select(Vehicle).where(Vehicle.driver_id == u.id))).scalar_one_or_none()
    if not v:
        return None, {}
    return v, {"make": v.make, "model": v.model, "year": v.year, "color": v.color, "plate_number": v.plate_number}
