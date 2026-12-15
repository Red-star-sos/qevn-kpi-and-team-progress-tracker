"""Shared helpers for collaboration projects."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

STARTER_MILESTONES = (
    ("Plan", "Agree scope, owners and acceptance criteria.", "plan"),
    ("Build", "Deliver the work and attach verifiable evidence.", "build"),
    ("Release", "Review, ship and capture follow-up ideas.", "launch"),
)
WELCOME = ("Welcome to this project room. Use #general to coordinate, the Plan tab for milestones, Files for deliverables and "
           "Idea Lab for proposals. Type @qevn to ask the workspace assistant about tasks, attendance, KPIs and GitHub progress.")


async def seed_project_starter(s: AsyncSession, org_id: str, project_id: str, author_id: str) -> None:
    """Make sure a project never opens empty: a pinned welcome message and Plan/Build/Release milestones.
    Idempotent — only fills what is missing, so an existing populated project is left untouched."""
    if not (await s.execute(text("SELECT 1 FROM collab_messages WHERE project_id=:p AND is_pinned LIMIT 1"), {"p": project_id})).scalar():
        await s.execute(text("""INSERT INTO collab_messages(project_id, org_id, author_id, channel, body, is_pinned)
                                VALUES (:p,:o,:a,'general',:b,true)"""), {"p": project_id, "o": org_id, "a": author_id, "b": WELCOME})
    if not (await s.execute(text("SELECT 1 FROM collab_milestones WHERE project_id=:p LIMIT 1"), {"p": project_id})).scalar():
        for idx, (title, desc, phase) in enumerate(STARTER_MILESTONES):
            await s.execute(text("""INSERT INTO collab_milestones(project_id, org_id, title, description, phase, status, owner_id, position, created_by)
                                    VALUES (:p,:o,:t,:d,:ph,'todo',:a,:pos,:a)"""),
                            {"p": project_id, "o": org_id, "t": title, "d": desc, "ph": phase, "a": author_id, "pos": idx})
