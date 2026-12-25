"""Phoenix FX for the app (C-20261223-02): currency list with decimals, and display conversions."""
from fastapi import APIRouter, HTTPException, Query

from ..services import fx

router = APIRouter(prefix="/api/fx", tags=["fx"])


@router.get("/currencies")
async def currencies():
    return await fx.currencies()


@router.get("/convert")
async def convert(amount: float = Query(..., ge=0, le=1e12), from_: str = Query(..., alias="from", min_length=3, max_length=3),
                  to: str = Query(..., min_length=3, max_length=3)):
    try:
        return await fx.convert(amount, from_, to)
    except fx.FxUnavailable:
        raise HTTPException(503, {"detail": "Currency conversion is not available right now.", "code": "FX_UNAVAILABLE",
                                  "status": 503}) from None
