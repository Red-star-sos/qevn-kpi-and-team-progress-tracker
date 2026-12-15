#!/usr/bin/env python3
"""Seed scrypt password hashes for local demo accounts.

Admin:    admin@qevn.local          → password 001
Interns:  neha.intern@qevn.local    → password 002
          rohan.intern@qevn.local   → password 002
Devs:     arjun.demo@qevn.local     → password 002
          maya.demo@qevn.local      → password 002

Usage (inside docker compose network):
  docker compose run --rm api python /app/scripts/seed-demo-passwords.py
Or directly against postgres:
  DATABASE_URL=postgresql://qevn:qevn-local-only@localhost:5432/qevn python scripts/seed-demo-passwords.py
"""
from __future__ import annotations
import base64
import hashlib
import os
import sys

DEMO_ACCOUNTS = [
    ("admin@qevn.local", "001"),
    ("neha.intern@qevn.local", "002"),
    ("rohan.intern@qevn.local", "002"),
    ("arjun.demo@qevn.local", "002"),
    ("maya.demo@qevn.local", "002"),
]


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 16384, 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def main() -> None:
    env = os.getenv("QEVN_ENV", "local").strip().lower()
    if env == "production":
        print("ERROR: seed-demo-passwords must NOT run in production (QEVN_ENV=production).", file=sys.stderr)
        sys.exit(1)

    db_url = os.getenv("DATABASE_URL", "postgresql://qevn:qevn-local-only@db:5432/qevn")
    # Strip asyncpg driver prefix if present
    sync_url = db_url.replace("postgresql+asyncpg://", "postgresql://")

    try:
        import psycopg2  # type: ignore
    except ImportError:
        # Fall back to subprocess psql
        _seed_via_psql(sync_url)
        return

    conn = psycopg2.connect(sync_url)
    conn.autocommit = True
    cur = conn.cursor()
    for email, password in DEMO_ACCOUNTS:
        h = hash_password(password)
        cur.execute(
            "UPDATE users SET password_hash=%s, onboarding_completed=TRUE, auth_provider='scrypt' WHERE email=%s",
            (h, email),
        )
        if cur.rowcount:
            print(f"  ✓  {email}  →  password '{password}'")
        else:
            print(f"  –  {email} not found, skipping")
    cur.close()
    conn.close()
    print("Done.")


def _seed_via_psql(db_url: str) -> None:
    """Generate SQL and print it, then pipe via psql via os.system."""
    import subprocess
    lines = []
    for email, password in DEMO_ACCOUNTS:
        h = hash_password(password)
        h_esc = h.replace("'", "''")
        email_esc = email.replace("'", "''")
        lines.append(
            f"UPDATE users SET password_hash='{h_esc}', onboarding_completed=TRUE, auth_provider='scrypt' WHERE email='{email_esc}';"
        )
    sql = "\n".join(lines)
    print("Running SQL via psql...")
    result = subprocess.run(["psql", db_url, "-c", sql], capture_output=True, text=True)
    if result.returncode != 0:
        print("psql error:", result.stderr, file=sys.stderr)
        sys.exit(result.returncode)
    print(result.stdout)
    print("Done.")


if __name__ == "__main__":
    main()
