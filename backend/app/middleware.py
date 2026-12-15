"""Pure-ASGI middleware: request id + structured JSON access log (secrets redacted), security headers, Redis sliding-window rate limit."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import uuid
from typing import Any

from app.config import is_production
from app.services import metrics

access_log = logging.getLogger("qevn.access")
_SECRET_KEYS = re.compile(r"(token|secret|password|passwd|authorization|api[_-]?key|credential|code|signature|dsn)", re.I)
_QUERY_SECRET = re.compile(r"((?:token|code|key|secret|password|state)=)[^&\s]+", re.I)
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I)
_JWT = re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return _JWT.sub("[REDACTED_JWT]", _BEARER.sub(r"\1[REDACTED]", _QUERY_SECRET.sub(r"\1[REDACTED]", value)))
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if _SECRET_KEYS.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z", "level": record.levelname.lower(),
                   "logger": record.name, "msg": redact(record.getMessage())}
        extra = getattr(record, "fields", None)
        if extra:
            payload.update(redact(extra))
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    root = logging.getLogger()
    if any(getattr(h, "_qevn", False) for h in root.handlers):
        return
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    h._qevn = True  # type: ignore[attr-defined]
    root.handlers = [h]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    logging.getLogger("uvicorn.access").disabled = True      # replaced by our structured access log


def _header(scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or []:
        if k == name:
            return v.decode("latin-1")
    return None


def client_ip(scope) -> str:
    if os.getenv("TRUST_PROXY_HEADERS", "").lower() in ("1", "true", "yes"):
        xff = _header(scope, b"x-forwarded-for")
        if xff:
            return xff.split(",")[0].strip()
    c = scope.get("client")
    return c[0] if c else "unknown"


class ObservabilityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        rid = (_header(scope, b"x-request-id") or "")[:64] or uuid.uuid4().hex
        if not re.fullmatch(r"[A-Za-z0-9._\-]{1,64}", rid):
            rid = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = rid
        start = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            dur = time.perf_counter() - start
            route = getattr(scope.get("route"), "path", None) or ("unmatched" if status["code"] == 404 else scope.get("path", ""))
            if route not in ("/metrics",):
                metrics.observe_request(scope["method"], route, status["code"], dur)
            if route not in ("/health", "/metrics"):
                st = scope.get("state", {})
                access_log.info("request", extra={"fields": {"request_id": rid, "method": scope["method"], "path": route if route != "unmatched" else scope.get("path"),
                                                             "status": status["code"], "latency_ms": round(dur * 1000, 1), "org_id": st.get("org_id"), "user_id": st.get("user_id"),
                                                             "ip": client_ip(scope)}})


class SecurityHeadersMiddleware:
    API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        https = scope.get("scheme") == "https" or (_header(scope, b"x-forwarded-proto") or "").lower() == "https"
        docs = scope.get("path", "").startswith(("/docs", "/redoc", "/openapi"))

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                h = message.setdefault("headers", [])
                names = {k.lower() for k, _ in h}
                add = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"strict-origin-when-cross-origin"),
                       (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"), (b"cross-origin-opener-policy", b"same-origin")]
                if not docs:
                    add.append((b"content-security-policy", self.API_CSP.encode()))
                if https or is_production():
                    add.append((b"strict-transport-security", b"max-age=63072000; includeSubDomains"))
                h.extend((k, v) for k, v in add if k not in names)
            await send(message)

        await self.app(scope, receive, send_wrapper)


RULES: list[tuple[str, int, int]] = [   # (path prefix, limit, window seconds) — first match wins, keyed per client IP
    ("/auth/login", 10, 60), ("/auth/signup", 10, 60), ("/auth/forgot-password", 5, 60), ("/auth/reset-password", 10, 60),
    ("/auth/accept-invite", 10, 60), ("/auth/", 60, 60),
    ("/github/webhook", 300, 60), ("/assistant/", 60, 60), ("/", 600, 60),
]
_redis = None


async def _redis_client():
    global _redis
    if _redis is None:
        from redis.asyncio import Redis
        _redis = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"), socket_connect_timeout=0.5, socket_timeout=0.5)
    return _redis


async def sliding_window_hit(key: str, limit: int, window: int, *, now: float | None = None) -> tuple[bool, int]:
    """Sorted-set sliding window. Returns (allowed, retry_after_seconds). Fails OPEN if Redis is unavailable."""
    try:
        r = await _redis_client()
        t = now if now is not None else time.time()
        pipe = r.pipeline()
        pipe.zremrangebyscore(key, 0, t - window)
        pipe.zadd(key, {f"{t}:{uuid.uuid4().hex[:8]}": t})
        pipe.zcard(key)
        pipe.expire(key, window + 1)
        _, _, count, _ = await pipe.execute()
        if count > limit:
            oldest = await r.zrange(key, 0, 0, withscores=True)
            retry = max(1, int(window - (t - oldest[0][1])) + 1) if oldest else window
            return False, retry
        return True, 0
    except Exception:
        return True, 0


class RateLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or os.getenv("RATE_LIMIT_DISABLED", "").lower() in ("1", "true", "yes"):
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path in ("/health", "/health/ready", "/metrics") or path.startswith("/realtime/stream"):
            return await self.app(scope, receive, send)
        for prefix, limit, window in RULES:
            if path.startswith(prefix):
                break
        ip = client_ip(scope)
        ok, retry = await sliding_window_hit(f"qevn:rl:{prefix}:{ip}", limit, window)
        if ok:
            return await self.app(scope, receive, send)
        body = json.dumps({"detail": "Too many requests. Please slow down and try again shortly.", "retry_after": retry}).encode()
        await send({"type": "http.response.start", "status": 429, "headers": [(b"content-type", b"application/json"), (b"retry-after", str(retry).encode()), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
