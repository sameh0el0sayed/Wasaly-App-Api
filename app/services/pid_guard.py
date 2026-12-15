"""C-20261214-16: Phoenix ID down = Wasaly stops (fail closed, never fail open).

watch_loop() GETs <issuer>/.well-known/openid-configuration every 30 s (timeout 5 s). Phoenix ID is DOWN after 3 failed checks
in a row and UP again after 2 good checks in a row (no flapping). The start state is UP so a cold start is not blocked before
the first checks.

While DOWN, PhoenixIdGuardMiddleware answers 503 PHOENIX_ID_UNAVAILABLE to every request (signed-in sessions too) except
/health*, /control/v1/* (PCC), GET /api/public/phoenix-id/status and the app dictionary/config (the app must render its
message). Background jobs that charge money, send customer messages or change customer data skip their tick while down()
is true and continue when UP (they work from the database state, so nothing is lost or duplicated).

Self-watch: every transition logs one English line and emits a PCC event (PHOENIX_ID_DOWN / PHOENIX_ID_UP). The watcher
itself is watched: ensure_running() (called by /health and by the middleware) restarts a dead or stalled loop and emits
phoenix_id.watch_restarted.
"""
import asyncio
import logging
import time

import httpx
from fastapi.responses import JSONResponse

log = logging.getLogger("phoenix_id.guard")
if not log.handlers:  # the transition lines also reach the container log (docker logs), not only PCC's /control/v1/logs ring
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)

INTERVAL = 30
TIMEOUT = 5
DOWN_AFTER = 3
UP_AFTER = 2
STALE_AFTER = INTERVAL * 3 + TIMEOUT  # no check finished for this long -> the loop is restarted
MESSAGE = "Phoenix ID is unavailable. Please try again shortly."

STATE: dict = {"down": False, "since": time.time(), "fails": 0, "oks": 0, "last_check": None, "last_ok": None, "last_error": None,
               "checks": 0, "restarts": 0}
_task: dict = {"t": None, "beat": time.time()}

# Paths that keep working while Phoenix ID is down (matched on the path with and without the /api prefix).
OPEN_PREFIXES = ("/health", "/control/v1")
OPEN_EXACT = ("/public/phoenix-id/status", "/app/translations", "/app-config")


def down() -> bool:
    """Cheap sync check for background jobs and the middleware."""
    return bool(STATE["down"])


def since_iso() -> str:
    from datetime import UTC, datetime
    return datetime.fromtimestamp(STATE["since"], UTC).isoformat()


def status() -> dict:
    return {"phoenix_id": "down" if STATE["down"] else "up", "since": since_iso()}


def is_open(path: str) -> bool:
    p = path[4:] if path.startswith("/api/") else path
    if p.startswith(OPEN_PREFIXES) or path.startswith(OPEN_PREFIXES):
        return True
    return any(p == x or p.startswith(x + "/") for x in OPEN_EXACT)


def unavailable_body() -> dict:
    return {"detail": MESSAGE, "code": "PHOENIX_ID_UNAVAILABLE", "status": 503, "message": MESSAGE}


def record(ok: bool, error: str | None = None) -> str | None:
    """Feed one check result; returns 'down' / 'up' on a transition, else None."""
    now = time.time()
    STATE["checks"] += 1
    STATE["last_check"] = now
    if ok:
        STATE.update(oks=STATE["oks"] + 1, fails=0, last_ok=now, last_error=None)
        if STATE["down"] and STATE["oks"] >= UP_AFTER:
            STATE.update(down=False, since=now)
            _announce("up")
            return "up"
    else:
        STATE.update(fails=STATE["fails"] + 1, oks=0, last_error=(error or "error")[:200])
        if not STATE["down"] and STATE["fails"] >= DOWN_AFTER:
            STATE.update(down=True, since=now)
            _announce("down")
            return "down"
    return None


def _announce(kind: str) -> None:
    from . import command
    if kind == "down":
        log.error("PHOENIX_ID_DOWN Phoenix ID failed %s checks in a row (%s); Wasaly answers 503 PHOENIX_ID_UNAVAILABLE",
                  DOWN_AFTER, STATE["last_error"])
        command.emit("critical", "phoenix_id.down", "PHOENIX_ID_DOWN: Phoenix ID is unavailable; Wasaly is stopped (fail closed)",
                     STATE["last_error"], {"code": "PHOENIX_ID_DOWN", "since": since_iso(), "error": STATE["last_error"]})
    else:
        log.warning("PHOENIX_ID_UP Phoenix ID answered %s checks in a row; Wasaly is open again", UP_AFTER)
        command.emit("info", "phoenix_id.up", "PHOENIX_ID_UP: Phoenix ID is back; Wasaly is open again", None,
                     {"code": "PHOENIX_ID_UP", "since": since_iso()})


async def _issuer() -> str:
    from . import phoenix_id
    try:
        return (await phoenix_id.cfg())["issuer"]
    except Exception:  # noqa: BLE001 - settings unreadable: check the default issuer
        return phoenix_id.DEFAULT_ISSUER


async def check_once(url: str | None = None) -> tuple[bool, str | None]:
    url = url or f"{await _issuer()}/.well-known/openid-configuration"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as h:
            r = await h.get(url)
        if r.status_code != 200:
            return False, f"HTTP {r.status_code}"
        if not isinstance(r.json(), dict) or not r.json().get("issuer"):
            return False, "discovery document without issuer"
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, type(e).__name__


async def watch_loop() -> None:
    while True:
        _task["beat"] = time.time()
        try:
            ok, err = await check_once()
            record(ok, err)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the watcher never dies on a bad check
            log.exception("phoenix id watch error")
        _task["beat"] = time.time()
        await asyncio.sleep(INTERVAL)


def start() -> asyncio.Task:
    _task["beat"] = time.time()
    _task["t"] = asyncio.get_running_loop().create_task(watch_loop())
    return _task["t"]


def ensure_running() -> None:
    """Restart the watcher when it died or stalled (only once it was started by the lifespan)."""
    t = _task["t"]
    if t is None:
        return
    if t.done() or time.time() - _task["beat"] > STALE_AFTER:
        if not t.done():
            t.cancel()
        STATE["restarts"] += 1
        log.error("phoenix id watcher was %s; restarted", "stalled" if not t.done() else "stopped")
        try:
            from . import command
            command.emit("error", "phoenix_id.watch_restarted", "Phoenix ID watcher restarted", None, {"restarts": STATE["restarts"]})
        except Exception:  # noqa: BLE001
            pass
        start()


def stop() -> None:
    t = _task["t"]
    _task["t"] = None
    if t and not t.done():
        t.cancel()


class PhoenixIdGuardMiddleware:
    """Pure ASGI (covers HTTP and websockets). Placed inside ApiPrefixMiddleware, so paths are already canonical."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            ensure_running()
            if STATE["down"] and scope.get("method") != "OPTIONS" and not is_open(scope.get("path") or "/"):
                if scope["type"] == "websocket":
                    await receive()  # websocket.connect
                    await send({"type": "websocket.close", "code": 1013, "reason": "PHOENIX_ID_UNAVAILABLE"})
                    return
                from ..config import settings
                headers = {"Retry-After": str(INTERVAL)}
                if "*" in settings.cors_origins:
                    headers["Access-Control-Allow-Origin"] = "*"
                await JSONResponse(unavailable_body(), status_code=503, headers=headers)(scope, receive, send)
                return
        await self.app(scope, receive, send)
