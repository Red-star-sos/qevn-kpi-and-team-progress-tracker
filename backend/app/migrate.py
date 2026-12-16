"""Ordered, idempotent SQL migration runner.

    python -m app.migrate            # apply every pending db/migrations/NNN_*.sql in order
    python -m app.migrate --status   # list applied / pending

Each migration runs in its own transaction and is recorded in `schema_migrations` (version, checksum).
Fresh databases initialised from db/schema.sql are *baselined*: schema.sql already contains everything up to
the latest migration, so the runner records all migrations as applied instead of re-running them.
It never drops tables, databases, or volumes.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import sys
from pathlib import Path

import asyncpg

from app.db_url import configured_database_url, normalize_asyncpg_connect

LOCK_KEY = 7_340_007  # pg_advisory_lock key: serialises concurrent migrators (compose replicas)
_MIGRATED_OK = False
_LOOP_LOCKS: dict[int, asyncio.Lock] = {}


def _connect_params(dsn: str | None = None) -> tuple[str, dict]:
    url, kwargs = normalize_asyncpg_connect(dsn)
    if not url:
        raise RuntimeError("DATABASE_URL is required")
    return url, kwargs


def migrations_dir() -> Path:
    for cand in (
        os.environ.get("MIGRATIONS_DIR"),
        "/app/db/migrations",
        str(Path(__file__).resolve().parents[1] / "db" / "migrations"),
        str(Path(__file__).resolve().parents[2] / "db" / "migrations"),
    ):
        if cand and Path(cand).is_dir():
            return Path(cand)
    raise RuntimeError("migrations directory not found (set MIGRATIONS_DIR)")


def discover(directory: Path) -> list[tuple[str, Path]]:
    out = []
    for f in sorted(directory.glob("*.sql")):
        m = re.match(r"^(\d{3})_.+\.sql$", f.name)
        if m:
            out.append((f.stem, f))
    return out


def _checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def run(status_only: bool = False, directory: Path | None = None, dsn: str | None = None) -> dict:
    directory = directory or migrations_dir()
    url, connect_kwargs = _connect_params(dsn)
    conn = await asyncpg.connect(url, **connect_kwargs)
    applied_now: list[str] = []
    try:
        await conn.execute("SELECT pg_advisory_lock($1)", LOCK_KEY)
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r["version"]: r["checksum"] for r in await conn.fetch("SELECT version, checksum FROM schema_migrations")}
        migs = discover(directory)

        has_core = await conn.fetchval("SELECT to_regclass('public.organizations') IS NOT NULL")
        if not has_core and not status_only:
            # Brand-new database: schema.sql already contains everything up to the latest migration -> baseline.
            schema = directory.parent / "schema.sql"
            if not schema.is_file():
                raise SystemExit(f"{schema} not found; cannot initialise an empty database")
            async with conn.transaction():
                await conn.execute(schema.read_text(encoding="utf-8"))
                for version, path in migs:
                    await conn.execute("INSERT INTO schema_migrations(version, checksum) VALUES ($1,$2) ON CONFLICT DO NOTHING", version, _checksum(path))
            print(f"initialised empty database from schema.sql and baselined {len(migs)} migrations")
            done = {r["version"]: r["checksum"] for r in await conn.fetch("SELECT version, checksum FROM schema_migrations")}
        # Otherwise: a database that pre-dates the tracker. Every migration is idempotent (IF NOT EXISTS / OR REPLACE),
        # so replaying them in order is safe and brings old volumes current without touching data.

        for version, path in migs:
            if version in done:
                if done[version] != _checksum(path):
                    print(f"WARNING: {version} changed after it was applied (checksum drift); not re-running.", file=sys.stderr)
                continue
            if status_only:
                continue
            sql = re.sub(r"^\s*(BEGIN|COMMIT)\s*;\s*$", "", path.read_text(encoding="utf-8"), flags=re.M | re.I)  # runner owns the txn
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_migrations(version, checksum) VALUES ($1,$2)", version, _checksum(path))
            applied_now.append(version)
            print(f"applied {version}")
        done = {r["version"] for r in await conn.fetch("SELECT version FROM schema_migrations")}
        pending = [v for v, _ in migs if v not in done]
        return {"applied": applied_now, "pending": pending, "total": len(migs)}
    finally:
        try:
            await conn.execute("SELECT pg_advisory_unlock($1)", LOCK_KEY)
        finally:
            await conn.close()


async def ensure_migrated_once(dsn: str | None = None) -> None:
    """Fast per-process guard that initializes schema/migrations automatically when needed (e.g. Vercel serverless)."""
    global _MIGRATED_OK
    if _MIGRATED_OK or os.getenv("AUTO_MIGRATE", "true").strip().lower() in ("0", "false", "no"):
        return
    if not (dsn or configured_database_url()):
        return
    loop_id = id(asyncio.get_running_loop())
    lock = _LOOP_LOCKS.setdefault(loop_id, asyncio.Lock())
    async with lock:
        if _MIGRATED_OK:
            return
        directory = migrations_dir()
        migs = discover(directory)
        url, connect_kwargs = _connect_params(dsn)
        conn = await asyncpg.connect(url, **connect_kwargs)
        try:
            has_core = await conn.fetchval("SELECT to_regclass('public.organizations') IS NOT NULL")
            has_mig_table = await conn.fetchval("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            if has_core and has_mig_table:
                applied = {r["version"] for r in await conn.fetch("SELECT version FROM schema_migrations")}
                if all(v in applied for v, _ in migs):
                    _MIGRATED_OK = True
                    return
        finally:
            await conn.close()
        await run(status_only=False, directory=directory, dsn=dsn)
        _MIGRATED_OK = True


def main() -> None:
    status_only = "--status" in sys.argv
    res = asyncio.run(run(status_only=status_only))
    if status_only:
        print(f"{res['total'] - len(res['pending'])}/{res['total']} applied; pending: {', '.join(res['pending']) or 'none'}")
    elif not res["applied"]:
        print("database is up to date")


if __name__ == "__main__":
    main()
