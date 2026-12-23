"""Phoenix FX (C-20261223-02): every Arab currency, every conversion through Phoenix FX only.
List, names and decimals come from GET /fx?list=arab; rates are never stored here or taken from another provider.
Self-watch: when Phoenix FX fails the last good list/rates are served, the next call retries, and PCC gets one
alert per hour while it stays down (command.emit)."""
import time
from decimal import ROUND_HALF_UP, Decimal

import httpx

from . import command

BASE = "https://pay.phoenixsystems.online/fx"
TTL = 3600
# Decimals by ISO 4217 as listed in the circular; used only until Phoenix FX's own list answers (never rates).
_DEC_FALLBACK = {"BHD": 3, "KWD": 3, "OMR": 3, "JOD": 3, "IQD": 3, "LYD": 3, "TND": 3, "DJF": 0, "KMF": 0}
ARAB = ["BHD", "SAR", "AED", "KWD", "QAR", "OMR", "EGP", "JOD", "IQD", "LBP", "SYP", "YER", "ILS", "LYD", "TND", "DZD",
        "MAD", "SDG", "MRU", "SOS", "DJF", "KMF"]
SUPPORTED = [*ARAB, "USD"]  # base currency: the local one, the US dollar or any Arab currency (owner 2026-12-23)
_LIST: dict = {"at": 0.0, "data": None}
_WATCH: dict = {"fails": 0, "alerted_at": 0.0}


class FxUnavailable(Exception):
    pass


def _fail(what: str) -> None:
    _WATCH["fails"] += 1
    if _WATCH["fails"] >= 3 and time.time() - _WATCH["alerted_at"] > 3600:
        _WATCH["alerted_at"] = time.time()
        command.emit("warning", "fx.unavailable", "Phoenix FX not answering",
                     f"{what} failed {_WATCH['fails']} times in a row; serving the last good data", {"fails": _WATCH["fails"]})


def _ok() -> None:
    if _WATCH["fails"] >= 3:
        command.emit("info", "fx.recovered", "Phoenix FX answering again", None, {"fails": _WATCH["fails"]})
    _WATCH["fails"] = 0


async def _call(params: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(BASE, params=params)
        if r.status_code == 200:
            j = r.json()
            if isinstance(j, dict):
                _ok()
                return j
    except (httpx.HTTPError, ValueError):
        pass
    _fail(str(sorted(params)))
    raise FxUnavailable


def decimals(code: str) -> int:
    for c in (_LIST["data"] or {}).get("currencies") or []:
        if c.get("code") == code and isinstance(c.get("decimals"), int):
            return c["decimals"]
    return _DEC_FALLBACK.get(code, 2)


def quantize(amount: float | Decimal, code: str) -> str:
    d = decimals(code)
    q = Decimal(1).scaleb(-d)
    return str(Decimal(str(amount)).quantize(q, rounding=ROUND_HALF_UP))


async def currencies() -> dict:
    """{currencies: [{code, country, name, decimals, available}], source, rates_updated}."""
    if _LIST["data"] is None or time.time() - _LIST["at"] > TTL:
        _LIST["at"] = time.time()
        try:
            j = await _call({"list": "arab"})
            if isinstance(j.get("currencies"), list):
                _LIST["data"] = j
        except FxUnavailable:
            if _LIST["data"] is None:
                _LIST["at"] = time.time() - TTL + 60  # retry in a minute
    if _LIST["data"]:
        return _LIST["data"]
    # Phoenix FX has no list yet: codes and decimals only, no rates.
    return {"currencies": [{"code": c, "decimals": _DEC_FALLBACK.get(c, 2), "available": False} for c in ARAB],
            "source": None, "rates_updated": None}


async def convert(amount: float, frm: str, to: str) -> dict:
    """Display conversion: original first, converted as 'about', with the rate and rates_updated kept next to it."""
    frm, to = frm.upper(), to.upper()
    await currencies()
    if frm == to:
        return {"amount": quantize(amount, frm), "currency": frm, "converted": quantize(amount, to), "to": to,
                "rate": 1.0, "rates_updated": None, "approx": False, "source": "same currency"}
    j = await _call({"amount": amount, "from": frm, "to": to})
    if j.get("result") is None:
        raise FxUnavailable
    return {"amount": quantize(amount, frm), "currency": frm, "converted": quantize(j["result"], to), "to": to,
            "rate": j.get("rate"), "rates_updated": j.get("rates_updated"), "approx": True, "source": j.get("source")}


def base_currency(m) -> str:
    """The account's base (main) currency, chosen at sign-up in PCC and changeable by the owner later."""
    return str(((getattr(m, "onboarding", None) or {}).get("currency")) or "BHD").upper()


async def in_base(amount, frm: str, base: str) -> dict | None:
    """A total converted into the account's base currency for display; None while Phoenix FX cannot convert."""
    if frm.upper() == base.upper():
        return None
    try:
        return await convert(float(amount), frm, base)
    except FxUnavailable:
        return None
