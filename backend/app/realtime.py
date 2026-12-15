"""Real-time Server-Sent Events (SSE) broadcaster backed by Redis Pub/Sub.

Events are published best-effort after PostgreSQL transactions commit so connected
dashboards, attendance widgets, notifications, and team collaboration workspaces
stay synchronized live without ever coupling DB correctness to Redis availability.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_principal
from app.domain.rbac import Principal

router = APIRouter(prefix="/realtime", tags=["realtime"])


def _redis_url() -> str:
    return os.getenv("REDIS_URL", "redis://redis:6379/0")


def _channel_for(org_id: str) -> str:
    return f"qevn:org:{org_id}:events"


async def publish_org_event(org_id: str, event_type: str, data: dict[str, Any] | None = None) -> None:
    """Publish a lightweight workspace event to Redis Pub/Sub (graceful no-op if unavailable)."""
    try:
        from redis.asyncio import Redis

        client = Redis.from_url(_redis_url(), socket_connect_timeout=1.5, socket_timeout=1.5)
        payload = json.dumps(
            {
                "type": event_type,
                "org_id": str(org_id),
                "at": datetime.now(timezone.utc).isoformat(),
                "data": data or {},
            },
            default=str,
        )
        await client.publish(_channel_for(str(org_id)), payload)
        await client.aclose()
    except Exception:
        return


def _sse_frame(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, default=str)}\n\n"


@router.get("/stream")
async def realtime_stream(request: Request, p: Principal = Depends(get_principal)):
    """Authenticated SSE stream scoped strictly to the principal's organization."""
    org_id = str(p.user.org_id)
    user_id = str(p.user.user_id)

    async def event_generator() -> AsyncIterator[str]:
        yield _sse_frame(
            "connected",
            {"org_id": org_id, "user_id": user_id, "server_time": datetime.now(timezone.utc).isoformat()},
        )
        pubsub = None
        client = None
        try:
            from redis.asyncio import Redis

            client = Redis.from_url(_redis_url(), socket_connect_timeout=2.0)
            pubsub = client.pubsub()
            await pubsub.subscribe(_channel_for(org_id))

            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=12.0)
                if msg and msg.get("type") == "message":
                    raw = msg.get("data")
                    if isinstance(raw, (bytes, bytearray)):
                        raw = raw.decode("utf-8", errors="replace")
                    try:
                        parsed = json.loads(raw) if isinstance(raw, str) else {}
                    except Exception:
                        parsed = {"type": "update"}
                    ev_type = str(parsed.get("type") or "update")
                    yield _sse_frame(ev_type, parsed)
                else:
                    yield _sse_frame("heartbeat", {"server_time": datetime.now(timezone.utc).isoformat()})
        except asyncio.CancelledError:
            return
        except Exception:
            # Fallback heartbeat loop if Redis restarts mid-stream
            while True:
                if await request.is_disconnected():
                    break
                yield _sse_frame("heartbeat", {"server_time": datetime.now(timezone.utc).isoformat()})
                await asyncio.sleep(15.0)
        finally:
            try:
                if pubsub is not None:
                    await pubsub.unsubscribe(_channel_for(org_id))
                    await pubsub.aclose()
            except Exception:
                pass
            try:
                if client is not None:
                    await client.aclose()
            except Exception:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
