"""Phoenix 360 Store theme spec v1 (C-20261213-12): data only, never code.

normalize() turns any stored spec (v1 or the older flat {background,text,accent,radius,font}) into a safe v1 spec:
hex colours only, https images only, Google Fonts family name or "system", radius 0-28, density compact|regular,
unknown fields dropped, text darkened/lightened until it reaches 4.5:1 on background and surface.
Returns None when the spec is unusable; callers then use the default Wasaly theme.
"""
from __future__ import annotations

import re

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
_FONT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{0,59}$")
COLOR_KEYS = ("primary", "accent", "background", "surface", "text", "muted")
MIN_CONTRAST = 4.5


def _hex(v) -> str | None:
    m = _HEX.match(str(v or "").strip())
    return f"#{m.group(1).upper()}" if m else None


def _https(v) -> str | None:
    s = str(v or "").strip()
    return s[:500] if s.startswith("https://") and len(s) <= 500 and " " not in s else None


def _lum(h: str) -> float:
    def ch(i: int) -> float:
        c = int(h[i:i + 2], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(1) + 0.7152 * ch(3) + 0.0722 * ch(5)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(h: str, target: int, t: float) -> str:
    return "#" + "".join(f"{round(int(h[i:i + 2], 16) * (1 - t) + target * t):02X}" for i in (1, 3, 5))


def readable(text: str, *bgs: str) -> str:
    """Darken (light backgrounds) or lighten (dark backgrounds) text until it reaches 4.5:1 on every background."""
    bgs = tuple(b for b in bgs if b)
    if not bgs or all(contrast(text, b) >= MIN_CONTRAST for b in bgs):
        return text
    target = 0 if sum(_lum(b) for b in bgs) / len(bgs) > 0.18 else 255
    for step in range(1, 21):
        c = _mix(text, target, step / 20)
        if all(contrast(c, b) >= MIN_CONTRAST for b in bgs):
            return c
    return "#000000" if target == 0 else "#FFFFFF"


def normalize(spec) -> dict | None:
    if not isinstance(spec, dict):
        return None
    try:
        src = spec.get("colors") if isinstance(spec.get("colors"), dict) else spec  # older flat specs
        colors = {k: c for k in COLOR_KEYS if (c := _hex(src.get(k)))}
        if not colors:
            return None
        bg, surface = colors.get("background"), colors.get("surface")
        if "text" in colors:
            colors["text"] = readable(colors["text"], bg, surface)
        out: dict = {"v": 1, "colors": colors}
        font = str(spec.get("font") or "").strip()
        if font and (font.lower() == "system" or _FONT.match(font)):
            out["font"] = "system" if font.lower() == "system" else font
        r = spec.get("radius")
        if isinstance(r, (int, float)) and not isinstance(r, bool):
            out["radius"] = max(0, min(28, int(r)))
        if spec.get("density") in ("compact", "regular"):
            out["density"] = spec["density"]
        imgs = spec.get("images") if isinstance(spec.get("images"), dict) else {}
        images = {k: u for k in ("hero", "pattern") if (u := _https(imgs.get(k)))}
        if images:
            out["images"] = images
        return out
    except Exception:  # noqa: BLE001 - any bad spec falls back to the default theme
        return None


def looks_like_theme(spec) -> bool:
    return isinstance(spec, dict) and (isinstance(spec.get("colors"), dict) or spec.get("v") == 1)
