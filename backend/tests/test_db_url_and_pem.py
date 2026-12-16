import pytest
from fastapi import HTTPException

from app.api.auth import issue_user_token
from app.api.deps import get_session
from app.db_url import normalize_asyncpg_connect, normalize_asyncpg_url
from app.services.jwks import _normalize_pem


def test_db_url_strips_pooler_params_and_sets_statement_cache(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?pgbouncer=true&sslmode=require&channel_binding=require&connection_limit=5",
    )
    sa_url, sa_args = normalize_asyncpg_url()
    assert sa_url.startswith("postgresql+asyncpg://")
    assert "pgbouncer" not in sa_url
    assert "sslmode" not in sa_url
    assert "channel_binding" not in sa_url
    assert "connection_limit" not in sa_url
    assert sa_args["ssl"] == "require"
    assert sa_args["statement_cache_size"] == 0
    assert sa_args["prepared_statement_cache_size"] == 0
    assert callable(sa_args["prepared_statement_name_func"])
    assert sa_args["prepared_statement_name_func"]() != sa_args["prepared_statement_name_func"]()

    raw_dsn, raw_args = normalize_asyncpg_connect()
    assert raw_dsn.startswith("postgresql://")
    assert raw_args["ssl"] == "require"
    assert raw_args["statement_cache_size"] == 0


def test_normalize_pem_handles_quotes_and_escaped_newlines():
    quoted = '"-----BEGIN PRIVATE KEY-----\\nABC\\nDEF\\n-----END PRIVATE KEY-----"'
    out = _normalize_pem(quoted)
    assert out == "-----BEGIN PRIVATE KEY-----\nABC\nDEF\n-----END PRIVATE KEY-----"

    spaced = "-----BEGIN PUBLIC KEY----- MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A -----END PUBLIC KEY-----"
    out_spaced = _normalize_pem(spaced)
    assert "\nMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A\n" in out_spaced


def test_issue_user_token_malformed_key_raises_503_not_500(monkeypatch):
    monkeypatch.setenv("QEVN_ENV", "production")
    monkeypatch.setenv("JWT_PRIVATE_KEY", "not-a-valid-pem-key")
    with pytest.raises(HTTPException) as exc:
        issue_user_token("email:test")
    assert exc.value.status_code == 503
    assert "JWT_PRIVATE_KEY" in exc.value.detail


@pytest.mark.asyncio
async def test_get_session_vercel_missing_database_url_raises_503(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    gen = get_session()
    with pytest.raises(HTTPException) as exc:
        await gen.__anext__()
    assert exc.value.status_code == 503
    assert "DATABASE_URL" in exc.value.detail
