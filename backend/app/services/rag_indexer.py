"""RAG Indexer — populates knowledge_chunks from all source types with RBAC-safe visibility.

Embedding strategy:
  1. OPENAI_API_KEY set → call text-embedding-3-small (384-dim via dimensions param)
  2. Otherwise → lightweight deterministic hash projection (no external deps)
     - Splits text into trigrams, hashes each, accumulates into 384-d float vector, L2-normalises
     - Deterministic: same text always produces same vector
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import struct
import sys
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

EMBED_DIM = 384
_EMBEDDING_AVAILABLE: bool | None = None  # cached after first check


# ─── embedding ───────────────────────────────────────────────────────────────

def _hash_embed(txt: str) -> list[float]:
    """Deterministic 384-d projection from text using SHA-256 trigram hashing."""
    tokens = [txt[i:i + 3] for i in range(len(txt))] or ["<empty>"]
    vec = [0.0] * EMBED_DIM
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        for i in range(EMBED_DIM):
            byte_pair = digest[(i * 2) % len(digest)], digest[(i * 2 + 1) % len(digest)]
            vec[i] += struct.unpack("H", bytes(byte_pair))[0] / 65535.0 - 0.5
    # L2 normalise
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


async def _openai_embed(texts: list[str]) -> list[list[float]] | None:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        return None
    try:
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={"model": "text-embedding-3-small", "input": texts, "dimensions": EMBED_DIM},
            )
            if r.status_code == 200:
                data = r.json()
                return [item["embedding"] for item in data["data"]]
    except Exception:
        pass
    return None


async def _embed(texts: list[str]) -> list[list[float]]:
    openai = await _openai_embed(texts)
    if openai:
        return openai
    return [_hash_embed(t) for t in texts]


async def _embedding_col_exists(session: AsyncSession) -> bool:
    global _EMBEDDING_AVAILABLE
    if _EMBEDDING_AVAILABLE is None:
        row = (await session.execute(text(
            "SELECT 1 FROM information_schema.columns WHERE table_name='knowledge_chunks' AND column_name='embedding'")
        )).scalar()
        _EMBEDDING_AVAILABLE = bool(row)
    return _EMBEDDING_AVAILABLE


# ─── core upsert ─────────────────────────────────────────────────────────────

async def _upsert_chunk(
    session: AsyncSession,
    org_id: str,
    source_type: str,
    source_id: str | None,
    owner_user_id: str | None,
    team_id: str | None,
    visibility: str,
    title: str,
    content: str,
    metadata: dict[str, Any],
    embed_text: str | None = None,
) -> None:
    """Delete existing chunk(s) for this (org, source_type, source_id) then insert fresh."""
    if source_id:
        await session.execute(
            text("DELETE FROM knowledge_chunks WHERE org_id=:o AND source_type=:st AND source_id=:sid"),
            {"o": org_id, "st": source_type, "sid": source_id},
        )
    full_text = (embed_text or f"{title} {content}").strip()[:8000]
    emb_col = await _embedding_col_exists(session)
    if emb_col:
        emb = (await _embed([full_text]))[0]
        emb_literal = "[" + ",".join(str(v) for v in emb) + "]"
        await session.execute(
            text("""INSERT INTO knowledge_chunks
                   (org_id,source_type,source_id,owner_user_id,team_id,visibility,title,content,metadata,embedding,indexed_at)
                   VALUES (:o,:st,:sid,:uid,:tid,:vis,:title,:content,CAST(:meta AS jsonb),CAST(:emb AS vector),now())"""),
            {"o": org_id, "st": source_type, "sid": source_id, "uid": owner_user_id, "tid": team_id,
             "vis": visibility, "title": title[:500], "content": content[:8000],
             "meta": json.dumps(metadata), "emb": emb_literal},
        )
    else:
        await session.execute(
            text("""INSERT INTO knowledge_chunks
                   (org_id,source_type,source_id,owner_user_id,team_id,visibility,title,content,metadata,indexed_at)
                   VALUES (:o,:st,:sid,:uid,:tid,:vis,:title,:content,CAST(:meta AS jsonb),now())"""),
            {"o": org_id, "st": source_type, "sid": source_id, "uid": owner_user_id, "tid": team_id,
             "vis": visibility, "title": title[:500], "content": content[:8000],
             "meta": json.dumps(metadata)},
        )


# ─── per-source indexers ─────────────────────────────────────────────────────

async def _index_task(session: AsyncSession, org_id: str, task_id: str) -> int:
    row = (await session.execute(text("""
        SELECT t.id, t.org_id, t.title, t.description, t.status, t.priority,
               t.primary_owner_id, t.team_queue_id, t.reviewer_id,
               own.name AS owner_name, rev.name AS reviewer_name,
               t.due_at, t.blocker_reason
          FROM tasks t
          LEFT JOIN users own ON own.id = t.primary_owner_id
          LEFT JOIN users rev ON rev.id = t.reviewer_id
         WHERE t.id=:tid AND t.org_id=:o AND t.archived_at IS NULL
    """), {"tid": task_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    acceptance = (await session.execute(text(
        "SELECT text, is_met FROM task_acceptance_items WHERE task_id=:t AND is_active=true"), {"t": task_id}
    )).mappings().all()
    checklist = " | ".join(f"{'✓' if r['is_met'] else '○'} {r['text']}" for r in acceptance)
    content = (
        f"Status: {row['status']}. Priority: {row['priority']}. "
        f"Owner: {row['owner_name'] or 'Unassigned'}. Reviewer: {row['reviewer_name'] or 'None'}. "
        f"Due: {row['due_at'] or 'None'}. Blocker: {row['blocker_reason'] or 'None'}. "
        f"Checklist: {checklist or 'None'}. Description: {(row['description'] or '')[:500]}"
    )
    vis = "team" if row["team_queue_id"] else "self"
    await _upsert_chunk(session, org_id, "task", task_id, row["primary_owner_id"],
                        row["team_queue_id"], vis, row["title"] or "", content,
                        {"status": row["status"], "priority": row["priority"], "owner_name": row["owner_name"]})
    return 1


async def _index_eod_update(session: AsyncSession, org_id: str, eod_id: str) -> int:
    row = (await session.execute(text("""
        SELECT e.id, e.user_id, e.workday, e.body, u.name AS user_name, u.org_id
          FROM eod_updates e JOIN users u ON u.id=e.user_id
         WHERE e.id=:eid AND u.org_id=:o
    """), {"eid": eod_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    body = row["body"] or {}
    done = "; ".join(body.get("accomplishments", []))
    nxt = "; ".join(body.get("next_priorities", []))
    blockers = "; ".join(body.get("blockers", []))
    extra = f" Working on: {body.get('currently_working_on')}." if body.get("currently_working_on") else ""
    extra += f" Summary: {body.get('summary')}." if body.get("summary") else ""
    content = (f"Author: {row['user_name']}. Date: {row['workday']}. "
               f"Done: {done}. Next: {nxt}. Blockers: {blockers}.{extra}")
    title = f"EOD {row['workday']} — {row['user_name']}"
    await _upsert_chunk(session, org_id, "eod_update", eod_id, row["user_id"], None,
                        "manager", title, content,
                        {"user_name": row["user_name"], "workday": str(row["workday"])})
    return 1


async def _index_collab_message(session: AsyncSession, org_id: str, msg_id: str) -> int:
    row = (await session.execute(text("""
        SELECT m.id, m.project_id, m.org_id, m.author_id, m.channel, m.body,
               m.created_at, u.name AS author_name, p.name AS project_name, p.team_id
          FROM collab_messages m
          JOIN users u ON u.id=m.author_id
          JOIN collab_projects p ON p.id=m.project_id
         WHERE m.id=:mid AND m.org_id=:o
    """), {"mid": msg_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    title = f"[{row['project_name']} #{row['channel']}] {row['author_name']}"
    content = f"Project: {row['project_name']}. Channel: {row['channel']}. Author: {row['author_name']}. Message: {(row['body'] or '')[:600]}"
    await _upsert_chunk(session, org_id, "collab_message", msg_id, row["author_id"],
                        row["team_id"], "org_wide", title, content,
                        {"project_name": row["project_name"], "channel": row["channel"], "author_name": row["author_name"]})
    return 1


async def _index_collab_idea(session: AsyncSession, org_id: str, idea_id: str) -> int:
    row = (await session.execute(text("""
        SELECT i.id, i.project_id, i.org_id, i.author_id, i.title, i.description,
               i.category, i.status, u.name AS author_name, p.name AS project_name
          FROM collab_ideas i
          JOIN users u ON u.id=i.author_id
          JOIN collab_projects p ON p.id=i.project_id
         WHERE i.id=:iid AND i.org_id=:o
    """), {"iid": idea_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    content = (f"Project: {row['project_name']}. Author: {row['author_name']}. "
               f"Category: {row['category']}. Status: {row['status']}. {(row['description'] or '')[:500]}")
    await _upsert_chunk(session, org_id, "collab_idea", idea_id, row["author_id"], None,
                        "org_wide", row["title"] or "", content,
                        {"project_name": row["project_name"], "category": row["category"], "author_name": row["author_name"]})
    return 1


async def _index_milestone(session: AsyncSession, org_id: str, ms_id: str) -> int:
    row = (await session.execute(text("""
        SELECT m.id, m.project_id, m.org_id, m.title, m.description, m.phase,
               m.status, m.due_date, p.name AS project_name
          FROM collab_milestones m
          JOIN collab_projects p ON p.id=m.project_id
         WHERE m.id=:mid AND m.org_id=:o
    """), {"mid": ms_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    content = (f"Project: {row['project_name']}. Phase: {row['phase']}. "
               f"Status: {row['status']}. Due: {row['due_date'] or 'None'}. {(row['description'] or '')[:500]}")
    await _upsert_chunk(session, org_id, "milestone", ms_id, None, None,
                        "org_wide", row["title"] or "", content,
                        {"project_name": row["project_name"], "phase": row["phase"], "status": row["status"]})
    return 1


async def _index_kpi_assignment(session: AsyncSession, org_id: str, cka_id: str) -> int:
    row = (await session.execute(text("""
        SELECT ca.id, ca.user_id, ca.target, ca.target_level, ca.kpi_snapshot,
               k.name AS kpi_name, k.unit, k.description AS kpi_desc,
               u.name AS user_name, u.team_id,
               kf.status AS forecast_status, kf.projected_attainment,
               x.value AS actual_value, x.source AS actual_source
          FROM cycle_kpi_assignments ca
          JOIN kpis k ON k.id=ca.kpi_id
          JOIN users u ON u.id=ca.user_id
          LEFT JOIN kpi_forecasts kf ON kf.kpi_assignment_id=ca.id
            AND kf.calc_version=(SELECT MAX(calc_version) FROM kpi_forecasts WHERE kpi_assignment_id=ca.id)
          LEFT JOIN kpi_actuals x ON x.assignment_id=ca.id
            AND x.entered_at=(SELECT MAX(entered_at) FROM kpi_actuals WHERE assignment_id=ca.id)
         WHERE ca.id=:cid AND u.org_id=:o
    """), {"cid": cka_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    title = f"KPI: {row['kpi_name']} — {row['user_name']}"
    content = (f"User: {row['user_name']}. KPI: {row['kpi_name']}. Unit: {row['unit']}. "
               f"Target: {row['target']} ({row['target_level']}). "
               f"Actual: {row['actual_value'] or 'not submitted'}. Source: {row['actual_source'] or ''}. "
               f"Forecast: {row['forecast_status'] or 'N/A'} ({row['projected_attainment'] or ''}). "
               f"Description: {(row['kpi_desc'] or '')[:300]}")
    await _upsert_chunk(session, org_id, "kpi_assignment", cka_id, row["user_id"], row["team_id"],
                        "self", title, content,
                        {"kpi_name": row["kpi_name"], "user_name": row["user_name"],
                         "forecast_status": row["forecast_status"], "target": str(row["target"])})
    return 1


async def _index_manager_note(session: AsyncSession, org_id: str, note_id: str) -> int:
    row = (await session.execute(text("""
        SELECT n.id, n.subject_user_id, n.author_id, n.body, n.created_at,
               s.name AS subject_name, s.team_id AS subject_team_id, s.org_id,
               a.name AS author_name
          FROM manager_notes n
          JOIN users s ON s.id=n.subject_user_id
          JOIN users a ON a.id=n.author_id
         WHERE n.id=:nid AND s.org_id=:o
    """), {"nid": note_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    title = f"Manager note on {row['subject_name']} by {row['author_name']}"
    content = f"Subject: {row['subject_name']}. Author: {row['author_name']}. Note: {row['body'][:600]}"
    # Manager notes are always private (manager + admin only); owner = author so interns cannot see it
    await _upsert_chunk(session, org_id, "manager_note", note_id, row["author_id"],
                        row["subject_team_id"], "manager", title, content,
                        {"subject_name": row["subject_name"], "author_name": row["author_name"]})
    return 1


async def _index_git_activity(session: AsyncSession, org_id: str, ga_id: str) -> int:
    row = (await session.execute(text("""
        SELECT ga.id, ga.project_id, ga.org_id, ga.event_type, ga.title,
               ga.author_name, ga.user_id, ga.branch, ga.state, ga.sha,
               ga.additions, ga.deletions, ga.commits_count, ga.occurred_at,
               p.name AS project_name
          FROM project_git_activities ga
          JOIN collab_projects p ON p.id=ga.project_id
         WHERE ga.id=:gid AND ga.org_id=:o
    """), {"gid": ga_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    title = f"[{row['event_type']}] {row['title'] or row['sha'] or ''} — {row['project_name']}"
    content = (f"Project: {row['project_name']}. Event: {row['event_type']}. "
               f"Author: {row['author_name']}. Branch: {row['branch']}. "
               f"+{row['additions'] or 0}/-{row['deletions'] or 0} lines. "
               f"State: {row['state'] or ''}. When: {row['occurred_at']}.")
    await _upsert_chunk(session, org_id, "git_activity", ga_id, row["user_id"], None,
                        "org_wide", title[:500], content,
                        {"event_type": row["event_type"], "project_name": row["project_name"],
                         "author_name": row["author_name"]})
    return 1


async def _index_policy_doc(session: AsyncSession, org_id: str, policy_id: str) -> int:
    """Index attendance policy as a policy_doc chunk (source_id = policy id)."""
    row = (await session.execute(text("""
        SELECT p.id, p.group_key, p.timezone, p.target_seconds, p.workdays,
               p.workday_cutoff, p.break_types
          FROM attendance_policies p
         WHERE p.id=:pid AND p.org_id=:o
    """), {"pid": policy_id, "o": org_id})).mappings().first()
    if not row:
        return 0
    target_h = round((row["target_seconds"] or 21600) / 3600, 1)
    days = ", ".join(str(d) for d in (row["workdays"] or []))
    title = f"Attendance Policy: {row['group_key']} ({row['timezone']})"
    content = (f"Group: {row['group_key']}. Timezone: {row['timezone']}. "
               f"Target daily hours: {target_h}h. Workdays: {days}. "
               f"Cutoff: {row['workday_cutoff']}. Break types: {json.dumps(row['break_types'] or {})}")
    await _upsert_chunk(session, org_id, "policy_doc", str(policy_id), None, None,
                        "org_wide", title, content,
                        {"group_key": row["group_key"], "timezone": row["timezone"]})
    return 1


# ─── public API ──────────────────────────────────────────────────────────────

_INDEXERS = {
    "task": _index_task,
    "eod_update": _index_eod_update,
    "collab_message": _index_collab_message,
    "collab_idea": _index_collab_idea,
    "milestone": _index_milestone,
    "kpi_assignment": _index_kpi_assignment,
    "manager_note": _index_manager_note,
    "git_activity": _index_git_activity,
    "policy_doc": _index_policy_doc,
}


async def index_source(session: AsyncSession, org_id: str, source_type: str, source_id: str) -> int:
    """Index or re-index a single source entity. Best-effort — caller may fire-and-forget."""
    fn = _INDEXERS.get(source_type)
    if not fn:
        return 0
    async with session.begin():
        return await fn(session, org_id, source_id)


async def backfill_org_rag(session: AsyncSession, org_id: str) -> dict[str, Any]:
    """Index all active entities for an org. Records progress in rag_index_jobs."""
    # Create job record
    async with session.begin():
        job_id = (await session.execute(
            text("INSERT INTO rag_index_jobs(org_id,status,started_at) VALUES(:o,'running',now()) RETURNING id"),
            {"o": org_id}
        )).scalar()

    total = 0
    errors = []

    async def _run_batch(source_type: str, ids: list[str]) -> int:
        fn = _INDEXERS.get(source_type)
        if not fn:
            return 0
        count = 0
        for sid in ids:
            try:
                async with session.begin():
                    count += await fn(session, org_id, sid)
            except Exception as exc:
                errors.append(f"{source_type}/{sid}: {exc}")
        return count

    try:
        async with session.begin():
            task_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT id FROM tasks WHERE org_id=:o AND archived_at IS NULL"), {"o": org_id}
            )).all()]
        total += await _run_batch("task", task_ids)

        async with session.begin():
            eod_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT e.id FROM eod_updates e JOIN users u ON u.id=e.user_id WHERE u.org_id=:o"), {"o": org_id}
            )).all()]
        total += await _run_batch("eod_update", eod_ids)

        async with session.begin():
            msg_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT id FROM collab_messages WHERE org_id=:o ORDER BY created_at DESC LIMIT 500"), {"o": org_id}
            )).all()]
        total += await _run_batch("collab_message", msg_ids)

        async with session.begin():
            idea_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT id FROM collab_ideas WHERE org_id=:o"), {"o": org_id}
            )).all()]
        total += await _run_batch("collab_idea", idea_ids)

        async with session.begin():
            ms_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT id FROM collab_milestones WHERE org_id=:o"), {"o": org_id}
            )).all()]
        total += await _run_batch("milestone", ms_ids)

        async with session.begin():
            kpi_ids = [str(r[0]) for r in (await session.execute(
                text("""SELECT ca.id FROM cycle_kpi_assignments ca
                         JOIN users u ON u.id=ca.user_id WHERE u.org_id=:o"""), {"o": org_id}
            )).all()]
        total += await _run_batch("kpi_assignment", kpi_ids)

        async with session.begin():
            note_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT n.id FROM manager_notes n JOIN users u ON u.id=n.subject_user_id WHERE u.org_id=:o"), {"o": org_id}
            )).all()]
        total += await _run_batch("manager_note", note_ids)

        async with session.begin():
            ga_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT id FROM project_git_activities WHERE org_id=:o ORDER BY occurred_at DESC LIMIT 500"), {"o": org_id}
            )).all()]
        total += await _run_batch("git_activity", ga_ids)

        async with session.begin():
            pol_ids = [str(r[0]) for r in (await session.execute(
                text("SELECT id FROM attendance_policies WHERE org_id=:o"), {"o": org_id}
            )).all()]
        total += await _run_batch("policy_doc", pol_ids)

        # Mark done
        async with session.begin():
            await session.execute(
                text("UPDATE rag_index_jobs SET status='done',chunks_upserted=:n,finished_at=now() WHERE id=:j"),
                {"n": total, "j": job_id}
            )
        print(json.dumps({"event": "rag_backfill_done", "org_id": org_id, "chunks_upserted": total,
                          "errors": len(errors)}), flush=True)
        return {"chunks_upserted": total, "errors": errors, "job_id": str(job_id)}

    except Exception as exc:
        async with session.begin():
            await session.execute(
                text("UPDATE rag_index_jobs SET status='failed',error=:e,finished_at=now() WHERE id=:j"),
                {"e": str(exc)[:500], "j": job_id}
            )
        raise


# ─── CLI entry point ──────────────────────────────────────────────────────────

async def _cli_backfill() -> None:
    db_url = os.getenv("DATABASE_URL", "postgresql+asyncpg://qevn:qevn@localhost:5432/qevn")
    engine = create_async_engine(db_url, pool_pre_ping=True)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False, autobegin=False)
    async with SessionLocal() as session:
        async with session.begin():
            orgs = [str(r[0]) for r in (await session.execute(text("SELECT id FROM organizations"))).all()]
    for org_id in orgs:
        async with SessionLocal() as session:
            result = await backfill_org_rag(session, org_id)
            print(json.dumps({"org_id": org_id, **result}), flush=True)
    await engine.dispose()


if __name__ == "__main__" or (len(sys.argv) > 1 and "--backfill-now" in sys.argv):
    asyncio.run(_cli_backfill())
