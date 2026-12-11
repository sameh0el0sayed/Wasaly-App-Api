import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from .constants import AccountStatus, Role
from .database import get_db
from .i18n import DEFAULT_LANGUAGE, parse_accept_language
from .models import User, utcnow
from .security import decode_access_token

bearer = HTTPBearer(auto_error=False)
TOUCH_EVERY_SECONDS = 30  # do not write on every request


async def touch_last_seen(user: User) -> None:
    """Any authenticated request = the user is active. Own short session so GET requests (which never commit) count too."""
    now = utcnow()
    if user.last_seen_at and (now - user.last_seen_at).total_seconds() < TOUCH_EVERY_SECONDS:
        return
    try:
        from sqlalchemy import update

        from .database import SessionLocal
        async with SessionLocal() as s:
            await s.execute(update(User).where(User.id == user.id).values(last_seen_at=now))
            await s.commit()
        user.__dict__["last_seen_at"] = now
    except Exception:  # noqa  activity tracking must never break a request
        pass


async def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                       db: AsyncSession = Depends(get_db)) -> User:
    """Any authenticated user, any account status (so pending users can see their review state)."""
    if not creds:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, {"code": "UNAUTHORIZED", "message": "Not authenticated"})
    try:
        data = decode_access_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, {"code": "UNAUTHORIZED", "message": "Invalid or expired token"})
    user = await db.get(User, int(data["sub"]))
    from .services.sessions import logged_out
    if not user or user.token_version != data.get("tv") or logged_out(user, data):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, {"code": "UNAUTHORIZED", "message": "Session is no longer valid"})
    if user.active_device_id and data.get("did") != user.active_device_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, {"code": "SESSION_REPLACED", "message": "This account was signed in on another device."})
    from .services import modes
    await modes.deny_end_user(user)  # emergency lockdown: only admins keep a session
    await touch_last_seen(user)
    return user


def request_lang(request: Request) -> str:
    """Language of this request: Accept-Language (ar|en), else the signed-in user's saved language is NOT consulted here
    (errors/notes follow the header; notifications follow the user's saved language). Default: ar."""
    return parse_accept_language(request.headers.get("accept-language")) or DEFAULT_LANGUAGE


async def optional_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                        db: AsyncSession = Depends(get_db)) -> User | None:
    """For public endpoints that personalise when a valid token is sent (never raises)."""
    if not creds:
        return None
    try:
        data = decode_access_token(creds.credentials)
        user = await db.get(User, int(data["sub"]))
    except Exception:  # noqa
        return None
    from .services.sessions import logged_out
    return user if user and user.token_version == data.get("tv") and user.account_status != AccountStatus.DELETED and not logged_out(user, data) else None


async def approved_user(user: User = Depends(current_user)) -> User:
    if user.account_status != AccountStatus.APPROVED:
        raise HTTPException(status.HTTP_403_FORBIDDEN, {"code": "ACCOUNT_NOT_APPROVED",
                                                        "account_status": user.account_status,
                                                        "reason": user.status_reason})
    return user


async def customer_user(user: User = Depends(approved_user)) -> User:
    if user.role != Role.CUSTOMER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Customers only")
    return user


async def driver_user(user: User = Depends(approved_user)) -> User:
    if user.role != Role.DRIVER or not user.driver_profile:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Drivers only")
    return user


async def admin_user(user: User = Depends(approved_user)) -> User:
    if user.role not in Role.ADMINS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    return user


async def ai_review_user(user: User = Depends(approved_user)) -> User:
    """AI role can review account documents and BenefitPay proofs, with no general admin access."""
    if user.role not in {Role.AI, Role.ADMIN, Role.SUPER_ADMIN}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "AI review permission required")
    return user


async def super_admin_user(user: User = Depends(admin_user)) -> User:
    if user.role != Role.SUPER_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Super admin permission required")
    return user


def paging(limit: int = 50, offset: int = 0) -> tuple[int, int]:
    return max(1, min(limit, 200)), max(0, offset)
