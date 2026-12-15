"""Environment helpers shared by the API, worker and middleware. Production is the *default* (fail closed)."""
from __future__ import annotations

import os


def env_name() -> str:
    return os.getenv("QEVN_ENV", "production").strip().lower() or "production"


def is_production() -> bool:
    return env_name() == "production"


def is_local() -> bool:
    return env_name() == "local"


def app_base_url() -> str:
    """Public web origin used in emails / OAuth redirects (no trailing slash)."""
    return (
        os.getenv("QEVN_FRONTEND_URL", "").strip()
        or os.getenv("APP_BASE_URL", "http://localhost:3000").strip()
    ).rstrip("/")


def cors_origins() -> list[str]:
    raw = os.getenv("CORS_ORIGINS")
    if raw is None:
        raw = "" if is_production() else "http://localhost:3000"      # production never falls back to a dev origin
    origins = [x.strip() for x in raw.split(",") if x.strip()]
    # With credentialed requests a wildcard origin is invalid and unsafe: drop it rather than reflect it.
    return [o for o in origins if o != "*"]
