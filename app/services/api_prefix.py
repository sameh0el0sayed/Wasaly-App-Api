"""C-20261209-38 (1): accept every route with and without the /api prefix.

The subdomain proxy (wasaly.phoenixsystems.online) passes /api/... unchanged, while some routes are declared without it
(/auth/phoenix-id/..., /control/v1, /health) and clients may call /auth/... without /api. When the requested path matches
no route but its twin (with /api added or removed) does, the path is rewritten to the twin.
Self-watch: every rewritten path shape is reported once to PCC (command.emit 'route.prefix_rewrite') and counted in STATS."""
from starlette.routing import Match

STATS = {"rewrites": 0, "seen": set()}
_cache: dict[tuple[str, str], str | None] = {}
_CACHE_MAX = 4000


def _matches(router, scope: dict, path: str) -> bool:
    probe = {**scope, "path": path, "root_path": ""}
    for route in router.routes:
        m, _ = route.matches(probe)
        if m != Match.NONE:
            return True
    return False


def _resolve(router, scope: dict) -> str | None:
    path = scope.get("path") or "/"
    key = (scope.get("method") or scope["type"], path)
    if key in _cache:
        return _cache[key]
    out = None
    if not _matches(router, scope, path):
        twin = path[4:] or "/" if path.startswith("/api/") else "/api" + path
        if _matches(router, scope, twin):
            out = twin
    if len(_cache) >= _CACHE_MAX:
        _cache.clear()
    _cache[key] = out
    return out


class ApiPrefixMiddleware:
    def __init__(self, app, router):
        self.app, self.router = app, router

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            twin = _resolve(self.router, scope)
            if twin:
                STATS["rewrites"] += 1
                shape = twin.split("/")[1:3]
                tag = "/" + "/".join(shape)
                if tag not in STATS["seen"] and len(STATS["seen"]) < 50:
                    STATS["seen"].add(tag)
                    try:
                        from . import command
                        command.emit("info", "route.prefix_rewrite", "Wasaly API: route reached with a different /api prefix",
                                     f"{scope.get('path')} served as {twin}", {"from": scope.get("path"), "to": twin})
                    except Exception:  # noqa: BLE001 - reporting must never break a request
                        pass
                scope = {**scope, "path": twin, "raw_path": twin.encode()}
        await self.app(scope, receive, send)
