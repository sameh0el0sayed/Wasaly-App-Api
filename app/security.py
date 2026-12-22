import base64
import hashlib
import hmac
import re
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet

from .config import settings

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


@lru_cache
def _fernet() -> Fernet:
    key = settings.fernet_key.encode() if settings.fernet_key else \
        base64.urlsafe_b64encode(hashlib.sha256(settings.secret_key.encode()).digest())
    return Fernet(key)


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def cpr_hash(cpr: str) -> str:
    """Deterministic keyed hash: lets us enforce uniqueness / search without decrypting."""
    return hmac.new(settings.secret_key.encode(), cpr.encode(), hashlib.sha256).hexdigest()


def normalize_phone(raw: str) -> str:
    """Bahrain +973 (8 digits) or Egypt +20 (C-20261218-02: 01xxxxxxxxx, 10 digits after the 0)."""
    s = re.sub(r"[\s\-()]", "", raw or "")
    for prefix in ("+20", "0020"):
        if s.startswith(prefix):
            rest = s[len(prefix):]
            if re.fullmatch(r"1[0125]\d{8}", rest):
                return "+20" + rest
            raise ValueError("Phone must be a valid Egyptian mobile number (01xxxxxxxxx)")
    if re.fullmatch(r"01[0125]\d{8}", s):  # local Egyptian format
        return "+20" + s[1:]
    for prefix in ("+973", "00973", "973"):
        if s.startswith(prefix) and len(s) == len(prefix) + 8:
            s = s[len(prefix):]
            break
    if not re.fullmatch(r"\d{8}", s):
        raise ValueError("Phone must be a valid Bahraini number (8 digits)")
    return "+973" + s


def validate_cpr(cpr: str) -> str:
    cpr = (cpr or "").strip()
    if not re.fullmatch(r"\d{9}", cpr):
        raise ValueError("CPR must be exactly 9 digits")
    return cpr


def _now() -> datetime:
    return datetime.now(UTC)


def create_access_token(user_id: int, token_version: int, minutes: int = 0, did: str | None = None, psid: str | None = None) -> str:
    """minutes=0 -> legacy non-expiring token (validity decided only by token_version); >0 -> short-lived token (used with refresh tokens)."""
    life = timedelta(minutes=minutes) if minutes and minutes > 0 else timedelta(days=36500)
    payload = {"sub": str(user_id), "tv": token_version, "typ": "access", "iat": _now(), "exp": _now() + life}
    if did:
        payload["did"] = did  # driver: the device this session belongs to
    if psid:
        payload["psid"] = psid  # Phoenix ID session id: back-channel logout ends only this session
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    data = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
    if data.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return data


def create_file_token(file_key: str, minutes: int = 5) -> str:
    return jwt.encode({"key": file_key, "typ": "file", "exp": _now() + timedelta(minutes=minutes)},
                      settings.secret_key, algorithm="HS256")


def decode_file_token(token: str) -> str:
    data = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
    if data.get("typ") != "file":
        raise jwt.InvalidTokenError("wrong token type")
    return data["key"]
