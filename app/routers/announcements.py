"""'What's new' (C-20261217-01): active announcements the owner writes in PCC > What's new, shown once per user."""
import time

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..deps import current_user
from ..models import AnnouncementSeen, User
from ..services import command
from ..services.phoenix360 import pcc_call

router = APIRouter(prefix="/api/app/announcements", tags=["announcements"])
_CACHE: dict = {"at": 0.0, "items": []}
TTL = 300


async def _active() -> list[dict]:
    if time.time() - _CACHE["at"] < TTL:
        return _CACHE["items"]
    st, j = await pcc_call("GET", f"/sys360/{command.SYSTEM_CODE}/announcements")
    items = j.get("items") if isinstance(j, dict) else j
    if st == 200 and isinstance(items, list):
        _CACHE["items"] = [i for i in items if isinstance(i, dict) and i.get("id") is not None and i.get("active", True)]
        _CACHE["at"] = time.time()
    elif not _CACHE["items"]:
        _CACHE["at"] = time.time() - TTL + 60  # PCC unreachable: try again in a minute, show nothing meanwhile
    return _CACHE["items"]


@router.get("")
async def unseen(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Active announcements this user has not seen yet (texts in both languages; the app picks *_ar or *_en)."""
    items = await _active()
    if not items:
        return {"items": []}
    seen = set((await db.execute(select(AnnouncementSeen.announcement_id).where(AnnouncementSeen.user_id == user.id))).scalars())
    return {"items": [i for i in items if str(i["id"]) not in seen]}


@router.post("/{announcement_id}/seen")
async def mark_seen(announcement_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await db.execute(insert(AnnouncementSeen).values(user_id=user.id, announcement_id=announcement_id[:64])
                     .on_conflict_do_nothing(constraint="uq_announcement_seen"))
    await db.commit()
    return {"success": True}
