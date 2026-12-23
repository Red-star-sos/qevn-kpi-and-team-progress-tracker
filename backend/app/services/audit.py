"""Tiny helper for append-only audit_logs inserts from API handlers (metadata only — never secrets or message bodies)."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text


async def audit(s, org_id: str, actor_id: str | None, action: str, entity_type: str, entity_id: Any, after: dict | None = None) -> None:
    await s.execute(
        text("INSERT INTO audit_logs(org_id,actor_id,action,entity_type,entity_id,after) VALUES (:o,:a,:ac,:et,:ei,CAST(:af AS jsonb))"),
        {"o": org_id, "a": actor_id, "ac": action, "et": entity_type, "ei": str(entity_id), "af": json.dumps(after or {}, default=str)},
    )
