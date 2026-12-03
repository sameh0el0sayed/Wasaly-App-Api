"""Daily retention job (C-20261202-01 item 8), run in the 02:00-05:00 window. Every run is logged.
- chats: 2 years after the conversation's last activity
- driver location history: 30 days (live location is only kept while online)
- technical logs (login events, app errors, app opens): 90 days
- orders, payments and tax invoices: kept (law); deleted accounts are anonymised by the account-deletion job."""
import logging
from datetime import date, timedelta

from sqlalchemy import delete, select

from ..models import AppErrorLog, AppOpenEvent, ChatConversation, ChatMessage, LocationSnapshot, LoginEvent, utcnow

log = logging.getLogger("retention")
_last: dict = {"day": None}


async def run(db) -> dict | None:
    today = date.today().isoformat()
    if _last["day"] == today:
        return None
    now = utcnow()
    old_conv = select(ChatConversation.id).where(ChatConversation.updated_at < now - timedelta(days=730))
    out = {"chat_messages": (await db.execute(delete(ChatMessage).where(ChatMessage.conversation_id.in_(old_conv)))).rowcount,
           "chat_conversations": (await db.execute(delete(ChatConversation).where(ChatConversation.updated_at < now - timedelta(days=730)))).rowcount,
           "location_snapshots": (await db.execute(delete(LocationSnapshot).where(LocationSnapshot.created_at < now - timedelta(days=30)))).rowcount}
    for name, model in (("login_events", LoginEvent), ("app_errors", AppErrorLog), ("app_opens", AppOpenEvent)):
        out[name] = (await db.execute(delete(model).where(model.created_at < now - timedelta(days=90)))).rowcount
    await db.commit()
    _last["day"] = today
    log.info("retention run %s: %s", today, out)
    return out
