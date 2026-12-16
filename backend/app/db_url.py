"""Database URL normalization for cloud PostgreSQL providers (Neon, Supabase, Vercel Postgres) and local Docker."""
from __future__ import annotations

import os
import uuid
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


def configured_database_url() -> str:
    """Return the first configured PostgreSQL URL across standard and Vercel/Supabase env names."""
    for key in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL", "POSTGRES_URL_NON_POOLING"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return ""


def _clean_db_url_and_args(raw: str | None, *, scheme_prefix: str) -> tuple[str, dict[str, Any]]:
    """Strip pooler/libpq URL params incompatible with asyncpg and build safe `connect_args`."""
    url = (raw or configured_database_url() or f"{scheme_prefix}qevn:qevn@localhost/qevn").strip()
    if url.startswith("postgres://"):
        url = scheme_prefix + url[len("postgres://") :]
    elif url.startswith("postgresql+asyncpg://"):
        url = scheme_prefix + url[len("postgresql+asyncpg://") :]
    elif url.startswith("postgresql://"):
        url = scheme_prefix + url[len("postgresql://") :]

    parsed = urlparse(url)
    q = dict(parse_qsl(parsed.query, keep_blank_values=True))
    sslmode = (q.pop("sslmode", "") or "").lower()
    q.pop("channel_binding", None)
    ssl_param = (q.pop("ssl", "") or "").lower()
    pgbouncer = (q.pop("pgbouncer", "") or "").lower()
    for pooler_key in ("connection_limit", "pool_timeout", "schema", "supa"):
        q.pop(pooler_key, None)

    connect_args: dict[str, Any] = {}
    if sslmode in ("require", "verify-ca", "verify-full") or ssl_param in ("true", "1", "require"):
        connect_args["ssl"] = "require"
    elif sslmode == "disable":
        connect_args["ssl"] = False
    elif os.environ.get("VERCEL") and parsed.hostname not in (None, "localhost", "127.0.0.1", "db"):
        connect_args["ssl"] = "require"

    # Transaction poolers (PgBouncer / Supabase :6543 / Neon -pooler) reject prepared statements.
    host = (parsed.hostname or "").lower()
    if pgbouncer in ("true", "1", "yes") or "-pooler" in host or parsed.port == 6543 or os.environ.get("VERCEL"):
        connect_args["statement_cache_size"] = 0

    clean_query = urlencode(list(q.items()))
    clean_url = urlunparse(parsed._replace(query=clean_query))
    return clean_url, connect_args


def normalize_asyncpg_url(raw: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return `(sqlalchemy_asyncpg_url, connect_args)` safe for SQLAlchemy `create_async_engine`."""
    url, args = _clean_db_url_and_args(raw, scheme_prefix="postgresql+asyncpg://")
    if "statement_cache_size" in args:
        args["prepared_statement_cache_size"] = 0
        args["prepared_statement_name_func"] = lambda: f"__asyncpg_{uuid.uuid4().hex}__"
    return url, args


def normalize_asyncpg_connect(raw: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return `(postgresql_dsn, connect_args)` safe for direct `asyncpg.connect(...)`."""
    if not (raw or configured_database_url()):
        return "", {}
    return _clean_db_url_and_args(raw, scheme_prefix="postgresql://")


def normalize_libpq_dsn(raw: str | None = None) -> str:
    """Return a plain `postgresql://` DSN compatible with `asyncpg.connect` and `node-postgres`."""
    url, _ = normalize_asyncpg_connect(raw)
    return url
