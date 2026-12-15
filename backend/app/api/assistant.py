"""QEVN Assistant API: ask, thread history, @mention / slash autocomplete. Threads are private to each user."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_principal, get_session
from app.domain.rbac import Principal
from app.services import chatbot

router = APIRouter(prefix="/assistant", tags=["assistant"])


class AskBody(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    project_id: str | None = None


async def ask_and_store(s: AsyncSession, p: Principal, message: str, project_id: str | None) -> dict:
    """Run the engine and persist both turns. Opens its own transaction."""
    async with s.begin():
        if project_id and not (await s.execute(text("SELECT 1 FROM collab_projects WHERE id=:p AND org_id=:o"), {"p": project_id, "o": p.user.org_id})).scalar():
            project_id = None
        await s.execute(text("INSERT INTO assistant_messages(org_id,user_id,project_id,role,body) VALUES (:o,:u,:p,'user',:b)"),
                        {"o": p.user.org_id, "u": p.user.user_id, "p": project_id, "b": message})
        reply = await chatbot.answer(s, p, message, project_id)
        row = (await s.execute(text("""INSERT INTO assistant_messages(org_id,user_id,project_id,role,body,intent,cards,suggestions)
                                       VALUES (:o,:u,:p,'assistant',:b,:i,CAST(:c AS jsonb),CAST(:s AS jsonb)) RETURNING id, created_at"""),
                               {"o": p.user.org_id, "u": p.user.user_id, "p": project_id, "b": reply.body, "i": reply.intent,
                                "c": json.dumps(reply.cards, default=str), "s": json.dumps(reply.suggestions)})).mappings().one()
    return {"id": str(row["id"]), "role": "assistant", "body": reply.body, "intent": reply.intent, "cards": reply.cards,
            "suggestions": reply.suggestions, "created_at": row["created_at"].isoformat()}


@router.post("/ask")
async def ask(b: AskBody, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    if not b.message.strip():
        raise HTTPException(422, "Message cannot be blank.")
    return await ask_and_store(s, p, b.message.strip(), b.project_id)


@router.get("/history")
async def history(project_id: str | None = None, limit: int = Query(50, ge=1, le=200), p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        rows = (await s.execute(text("""SELECT id, role, body, intent, cards, suggestions, created_at FROM assistant_messages
                                        WHERE user_id=:u AND org_id=:o AND project_id IS NOT DISTINCT FROM CAST(:p AS uuid)
                                        ORDER BY created_at DESC LIMIT :l"""), {"u": p.user.user_id, "o": p.user.org_id, "p": project_id, "l": limit})).mappings().all()
    return [{**dict(r), "id": str(r["id"]), "created_at": r["created_at"].isoformat()} for r in reversed(rows)]


@router.delete("/history", status_code=204)
async def clear_history(project_id: str | None = None, p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        await s.execute(text("DELETE FROM assistant_messages WHERE user_id=:u AND org_id=:o AND project_id IS NOT DISTINCT FROM CAST(:p AS uuid)"),
                        {"u": p.user.user_id, "o": p.user.org_id, "p": project_id})


@router.get("/suggest")
async def suggest(q: str = Query("", max_length=60), p: Principal = Depends(get_principal), s: AsyncSession = Depends(get_session)):
    async with s.begin():
        return await chatbot.suggest_mentions(s, p, q)


@router.get("/commands")
async def commands(p: Principal = Depends(get_principal)):
    return {"commands": chatbot.COMMANDS, "suggestions": chatbot.DEFAULT_SUGGESTIONS}
