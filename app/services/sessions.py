"""SEC-001: short-lived access tokens + rotating, hashed refresh tokens with reuse detection and revocation.

access_token_minutes (setting, default 0) = 0 keeps the legacy non-expiring access token, so apps that do not yet use the
refresh token keep working. Set it to 30 once the apps call POST /api/auth/token/refresh. Refresh tokens are always issued."""
import hashlib
import secrets
import uuid
from contextvars import ContextVar
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select, update

from ..models import RefreshToken, User, utcnow
from ..security import create_access_token
from . import settings_service

REFRESH_DAYS = 180
request_device: ContextVar[dict | None] = ContextVar("request_device", default=None)  # X-Device-ID (+ model/os/app version) of the current request


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _unauthorized() -> HTTPException:
    return HTTPException(401, {"code": "UNAUTHORIZED", "message": "Session is no longer valid"})


async def _minutes(db) -> int:
    try:
        return max(0, int((await settings_service.get_all(db)).get("access_token_minutes") or 0))
    except (TypeError, ValueError):
        return 0


def _session_replaced() -> HTTPException:
    return HTTPException(401, {"code": "SESSION_REPLACED", "message": "This account was signed in on another device."})


async def claim_device(db, user: User, device_id: str | None = None) -> str | None:
    """DRIVER only: the signing-in device becomes the one active device. A different previous device is signed out
    (all its refresh tokens revoked, driver set offline with the stale location cleared, silent SESSION_REPLACED push).
    Returns the device id for the access-token claim 'did' (None for other roles). Caller commits."""
    hdr = request_device.get() or {}
    dev = ((hdr.get("device_id") or device_id or "").strip() or uuid.uuid4().hex)[:64]
    if user.active_device_id and user.active_device_id != dev:
        if user.active_device_at and (utcnow() - user.active_device_at).total_seconds() < 600:  # C-20261207-08: two phones at once
            from .control_room import violation
            violation("same_driver_two_phones", "Same account on two phones",
                      f"{user.full_name} (#{user.id}) signed in on a second device while the first was active minutes ago.",
                      {"user_id": user.id, "old_device": user.active_device_id[:12], "new_device": dev[:12]}, once_key=str(user.id), every=1800)
        from ..constants import Role
        from .notifications import silent_push
        from .realtime import hub
        hub.replace_driver_streams(user.id, dev)  # every other open stream (web, other phone) is closed
        await silent_push(db, user.id, "SESSION_REPLACED")  # tokens of the old device: read before the new one registers
        await revoke_all(db, user.id)
        if user.role == Role.DRIVER:  # stale coordinates must not feed dispatch
            from . import cache, map_matching
            from .dispatch import force_offline
            await force_offline(db, user.id)
            map_matching.clear_driver(user.id)
            await cache.clear_location(user.id)
    user.active_device_id, user.active_device_at = dev, utcnow()
    info = {k: hdr[k] for k in ("model", "os", "app_version") if hdr.get(k)}
    user.active_device_info = info or None
    return dev


async def issue(db, user: User, device_id: str | None = None, family_id: str | None = None, rotating: bool = False,
                claim: bool = True, psid: str | None = None) -> dict:
    """New access + refresh token pair (caller commits). rotating=True: a refresh of an existing session (no device takeover).
    claim=False (impersonation): joins the current device without signing anyone out."""
    if rotating:
        did = device_id
    elif not claim:
        did = device_id = user.active_device_id
    else:
        did = await claim_device(db, user, device_id)
        device_id = did or device_id
    minutes = await _minutes(db)
    raw = secrets.token_urlsafe(48)
    db.add(RefreshToken(user_id=user.id, family_id=family_id or str(uuid.uuid4()), token_hash=_hash(raw),
                        token_version=user.token_version, device_id=(device_id or None), phoenix_sid=(psid or None),
                        expires_at=utcnow() + timedelta(days=REFRESH_DAYS)))
    out = {"access_token": create_access_token(user.id, user.token_version, minutes, did, psid), "token_type": "bearer",
           "refresh_token": raw}
    if minutes:
        out["expires_in"] = minutes * 60
    return out


async def rotate(db, raw: str) -> dict:
    """Exchange a refresh token for a new pair. A token used twice revokes its whole family."""
    now = utcnow()
    row = (await db.execute(select(RefreshToken).where(RefreshToken.token_hash == _hash(raw or "")).with_for_update())).scalar_one_or_none()
    if not row:
        raise _unauthorized()
    owner = await db.get(User, row.user_id)
    if owner and owner.active_device_id and row.device_id != owner.active_device_id:
        raise _session_replaced()  # the session was taken over by another device: the app must NOT fall back to a silent re-login
    if row.revoked_at or row.expires_at <= now:
        raise _unauthorized()
    if row.used_at:  # reuse of a rotated token: assume theft, kill the family
        await db.execute(update(RefreshToken).where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
                         .values(revoked_at=now))
        await db.commit()
        raise _unauthorized()
    user = await db.get(User, row.user_id)
    if not user or user.token_version != row.token_version or user.account_status in ("BANNED", "DELETED"):
        raise _unauthorized()
    row.used_at = now
    out = await issue(db, user, row.device_id, row.family_id, rotating=True, psid=row.phoenix_sid)
    await db.commit()
    return out


async def revoke_all(db, user_id: int) -> None:
    """Logout / password change / ban: every refresh token of the user stops working (caller commits)."""
    await db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
                     .values(revoked_at=utcnow()))


def logged_out(user: User, data: dict) -> bool:
    """C-20261209-38: True when a Phoenix ID back-channel logout ended the session this access token belongs to.
    Keys: the Phoenix ID sid, '*' (logout without sid: every session of the user) and '-' (tokens issued before sids were stored).
    Only tokens issued BEFORE the logout token's iat are ended, so a fresh sign-in is never killed."""
    lo = user.phoenix_logouts or {}
    if not lo:
        return False
    try:
        iat = int(data.get("iat") or 0)
    except (TypeError, ValueError):
        iat = 0
    psid = data.get("psid")
    keys = ("*", psid) if psid else ("*", "-")
    return any(k in lo and iat < int(lo[k]) for k in keys)
