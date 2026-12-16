"""Database URL normalization for cloud PostgreSQL providers (Neon, Supabase, Vercel Postgres) and local Docker."""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


def normalize_asyncpg_url(raw: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return `(sqlalchemy_asyncpg_url, connect_args)` safe for SQLAlchemy `create_async_engine`."""
    url = (raw or os.environ.get("DATABASE_URL") or "postgresql+asyncpg://qevn:qevn@localhost/qevn").strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    parsed = urlparse(url)
    q = dict(parse_qsl(parsed.query, keep_blank_values=True))
    sslmode = (q.pop("sslmode", "") or "").lower()
    q.pop("channel_binding", None)
    ssl_param = (q.pop("ssl", "") or "").lower()

    connect_args: dict[str, Any] = {}
    if sslmode in ("require", "verify-ca", "verify-full") or ssl_param in ("true", "1", "require"):
        connect_args["ssl"] = "require"
    elif sslmode == "disable":
        connect_args["ssl"] = False
    elif os.environ.get("VERCEL") and parsed.hostname not in (None, "localhost", "127.0.0.1", "db"):
        connect_args["ssl"] = "require"

    clean_query = urlencode(list(q.items()))
    clean_url = urlunparse(parsed._replace(query=clean_query))
    return clean_url, connect_args


def normalize_libpq_dsn(raw: str | None = None) -> str:
    """Return a plain `postgresql://` DSN compatible with `asyncpg.connect` and `node-postgres`."""
    url = (raw or os.environ.get("DATABASE_URL") or "").strip()
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url
