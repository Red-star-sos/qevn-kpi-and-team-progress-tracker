from app.services.jwks import jwks_url


def test_jwks_url_uses_frontend_origin_environment(monkeypatch):
    monkeypatch.setenv("QEVN_ENV", "production")
    monkeypatch.setenv("QEVN_FRONTEND_URL", "https://qevn.example/")
    monkeypatch.setenv("JWT_JWKS_URL", "http://web:3000/api/auth/jwks")

    assert jwks_url() == "https://qevn.example/api/auth/jwks"


def test_jwks_url_uses_local_explicit_override(monkeypatch):
    monkeypatch.setenv("QEVN_ENV", "local")
    monkeypatch.setenv("QEVN_FRONTEND_URL", "http://localhost:3000/")
    monkeypatch.setenv("JWT_JWKS_URL", "http://web:3000/api/auth/jwks")

    assert jwks_url() == "http://web:3000/api/auth/jwks"


def test_jwks_url_falls_back_to_explicit_override(monkeypatch):
    monkeypatch.setenv("QEVN_ENV", "production")
    monkeypatch.delenv("QEVN_FRONTEND_URL", raising=False)
    monkeypatch.setenv("JWT_JWKS_URL", "http://web:3000/api/auth/jwks")

    assert jwks_url() == "http://web:3000/api/auth/jwks"
