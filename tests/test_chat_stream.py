"""C-20261214-20 backend: POST /api/chat/stream (SSE steps + deltas + done/error) and POST /api/chat/feedback. Gemini is mocked."""
import json

import pytest_asyncio

from app.constants import AccountStatus, Role
from app.database import SessionLocal
from app.models import AdminAuditLog, User
from app.security import create_access_token

from .conftest import auth


@pytest_asyncio.fixture
async def customer(client, monkeypatch):
    import app.routers.chat as chat_module
    from app.services import command

    async def fake_gemini():
        return {"key": "test-key", "model": "gemini-3.5-flash-lite", "fallbacks": [], "timeout": 5.0}

    monkeypatch.setattr(command, "gemini", fake_gemini)
    calls: list[str] = []

    def chunk(parts):
        return "data: " + json.dumps({"candidates": [{"content": {"role": "model", "parts": parts}}]})

    class Resp:
        def __init__(self, lines=None, body=None):
            self.lines, self.body = lines or [], body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

        async def aiter_lines(self):
            for line in self.lines:
                yield line

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, url, headers, json):  # POST /api/chat (no streaming)
            calls.append(url)
            return Resp(body={"candidates": [{"content": {"role": "model", "parts": [{"text": "Plain **answer**"}]}}]})

        def stream(self, method, url, headers, json):
            calls.append(url)
            if len(calls) == 1:  # first round: the model asks for a tool
                return Resp([chunk([{"functionCall": {"name": "get_profile", "args": {}}}])])
            return Resp(["", chunk([{"text": "Hello "}]), chunk([{"text": "**there**"}])])

    monkeypatch.setattr(chat_module.httpx, "AsyncClient", lambda **kw: FakeClient())
    async with SessionLocal() as db:
        u = User(full_name="Chat Customer", phone="+97333111111", password_hash="x", role=Role.CUSTOMER, account_status=AccountStatus.APPROVED,
                 language="ar")
        db.add(u)
        await db.commit()
        return u.id, create_access_token(u.id, 0), calls


def _events(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


async def test_stream_steps_deltas_done(client, customer):
    uid, token, calls = customer
    r = await client.post("/api/chat/stream", headers=auth(token), json={"message": "Who am I?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    ev = _events(r.text)
    kinds = [e["type"] for e in ev]
    assert kinds == ["step", "step", "step", "step", "delta", "delta", "done"], ev
    assert [e["text"] for e in ev if e["type"] == "step"] == ["قراءة بيانات حسابك", "التفكير في سؤالك", "مراجعة حسابك", "كتابة الرد"]  # user language ar
    assert [e["text"] for e in ev if e["type"] == "delta"] == ["Hello ", "there"]
    done = ev[-1]
    assert done["success"] is True and done["reply"] == "Hello there" and len(done["conversation_id"]) == 36
    assert all(":streamGenerateContent?alt=sse" in u for u in calls)

    en = _events((await client.post("/api/chat/stream", headers=auth(token),
                                    json={"message": "again", "conversation_id": done["conversation_id"], "context": {"lang": "en"}})).text)
    assert en[0] == {"type": "step", "text": "Reading your account"}

    bad = _events((await client.post("/api/chat/stream", headers=auth(token), json={"message": "x", "conversation_id": "0" * 36})).text)
    assert bad == [{"type": "error", "code": "CONVERSATION_NOT_FOUND", "message": "Conversation not found.", "status": 404}]

    plain = await client.post("/api/chat", headers=auth(token), json={"message": "Hi"})  # unchanged JSON endpoint
    assert plain.status_code == 200 and plain.json()["reply"] == "Plain answer" and set(plain.json()) == {"success", "conversation_id", "reply"}

    fb = await client.post("/api/chat/feedback", headers=auth(token), json={"chat_id": done["conversation_id"], "rating": "down", "comment": "Too slow"})
    assert fb.status_code == 200 and fb.json() == {"success": True}
    assert (await client.post("/api/chat/feedback", headers=auth(token), json={"chat_id": done["conversation_id"], "rating": "meh"})).json()["code"] == "INVALID_RATING"
    assert (await client.post("/api/chat/feedback", headers=auth(token), json={"rating": "up"})).json()["code"] == "FEEDBACK_TARGET_REQUIRED"
    assert (await client.post("/api/chat/feedback", headers=auth(token), json={"message_id": 999999, "rating": "up"})).json()["code"] == "MESSAGE_NOT_FOUND"
    async with SessionLocal() as db:
        row = (await db.execute(AdminAuditLog.__table__.select().where(AdminAuditLog.action == "CHAT_FEEDBACK"))).first()
        assert row.entity_id == done["conversation_id"] and row.details["rating"] == "down" and row.details["comment"] == "Too slow"
