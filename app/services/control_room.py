"""PCC Control Room feed (C-20261207-08): activity.* (who is doing what, no alert) and violation.* (alert).
Both go through the existing signed ingest (command.emit): fire-and-forget, never blocks the request.
Never send passwords, card data, OTP codes or message contents."""
import time

from . import command
from .sessions import request_device

_last: dict[str, float] = {}


def _once(key: str, seconds: int) -> bool:
    now = time.time()
    if now - _last.get(key, 0) < seconds:
        return False
    _last[key] = now
    if len(_last) > 20000:  # keep memory small
        for k in [k for k, t in _last.items() if now - t > 3600]:
            _last.pop(k, None)
    return True


def _device() -> str | None:
    h = request_device.get() or {}
    return (h.get("model") or h.get("os") or None) if isinstance(h, dict) else None


def activity(user, kind: str, title: str, tenant: str | None = None, flag: str = "ok") -> None:
    """At most once per user per minute."""
    if not user or not _once(f"a:{user.id}", 60):
        return
    command.emit("info", f"activity.{kind}", title, None,
                 {"user": {"id": user.id, "name": user.full_name, "role": str(user.role)}, "tenant": tenant, "device": _device(),
                  "place": None, "flag": flag})


def violation(kind: str, title: str, body: str, data: dict, severity: str = "warning", once_key: str | None = None, every: int = 600) -> None:
    if once_key and not _once(f"v:{kind}:{once_key}", every):
        return
    command.emit(severity, f"violation.{kind}", title, body, data)
