"""Business types (C-20261208-08): ONE catalog for all Phoenix apps, read from PCC; Wasaly keeps no list of its own.

The merchant/partner side of Wasaly follows the type: its own colors, icons, home, menu order, names of things and
features. Wasaly only maps a type to an experience profile (how Wasaly looks for it), never the list of types itself.
"""
import time

import httpx

CATALOG_URL = "https://phoenixsystems.online/control-api/api/v1/public/business-types"
_cache: dict = {"at": 0.0, "v": None}

# Experience profiles. Type-specific features first, shared ones after (owner can reorder/hide in the portal).
SHARED = ["deliveries", "new_delivery", "tracking", "team", "statements", "api", "settings"]
PROFILES = {
    "food": {"color": "#FF6B35", "icon": "fork_knife", "terms": {"item": "dish", "items": "menu", "customer": "customer"},
             "features": ["menu", "prep_time", "rush_hours"]},
    "grocery": {"color": "#34C759", "icon": "cart", "terms": {"item": "product", "items": "catalog", "customer": "customer"},
                "features": ["catalog", "stock", "substitutions"]},
    "pharmacy": {"color": "#00A3A3", "icon": "cross_case", "terms": {"item": "product", "items": "catalog", "customer": "patient"},
                 "features": ["catalog", "stock", "substitutions", "prescriptions"]},
    "gifts": {"color": "#FF2D55", "icon": "gift", "terms": {"item": "gift", "items": "catalog", "customer": "recipient"},
              "features": ["scheduled_delivery", "card_message", "catalog"]},
    "logistics": {"color": "#5856D6", "icon": "car", "terms": {"item": "parcel", "items": "parcels", "customer": "client"},
                  "features": ["fleet", "zones", "bulk_orders"]},
    "general": {"color": "#007AFF", "icon": "bag", "terms": {"item": "item", "items": "items", "customer": "customer"}, "features": []},
}
BY_CODE = {"restaurant": "food", "cafe": "food", "cloud_kitchen": "food", "juice": "food", "food_truck": "food", "catering": "food",
           "bakery": "food", "sweets": "food", "supermarket": "grocery", "grocery": "grocery", "butcher": "grocery", "fish": "grocery",
           "vegetables": "grocery", "pharmacy": "pharmacy", "flowers": "gifts", "jewelry": "gifts", "perfume": "gifts",
           "delivery": "logistics", "transport": "logistics"}
BY_GROUP = {"food": "food", "logistics": "logistics"}


async def catalog() -> dict:
    """PCC catalog, cached 10 minutes; the last good copy is used while PCC is unreachable."""
    if _cache["v"] is not None and time.time() - _cache["at"] < 600:
        return _cache["v"]
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(CATALOG_URL)
        v = r.json() if r.status_code == 200 else None
    except Exception:  # noqa: BLE001
        v = None
    if isinstance(v, dict) and isinstance(v.get("groups"), list):
        _cache.update(at=time.time(), v=v)
    if _cache["v"] is None:
        from fastapi import HTTPException
        raise HTTPException(503, {"code": "BUSINESS_TYPES_UNAVAILABLE", "message": "Business types are not available right now. Try again later."})
    return _cache["v"]


async def types() -> dict[str, dict]:
    """code -> {code, group, en, ar}."""
    out = {}
    for g in (await catalog()).get("groups") or []:
        for t in g.get("types") or []:
            if t.get("code"):
                out[t["code"]] = {**t, "group": g.get("group")}
    return out


def profile_key(code: str | None, group: str | None = None) -> str:
    return BY_CODE.get(code or "") or BY_GROUP.get(group or "") or "general"


def experience(code: str | None, group: str | None = None) -> dict:
    key = profile_key(code, group)
    p = PROFILES[key]
    return {"business_type": code, "group": group, "profile": key, "color": p["color"], "icon": p["icon"], "terms": p["terms"],
            "menu": p["features"] + [s for s in SHARED if s not in p["features"]], "type_features": p["features"]}
