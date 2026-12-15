from app.services.jwks import jwks_url


def test_jwks_url_uses_frontend_service_binding(monkeypatch):
    monkeypatch.setenv("QEVN_FRONTEND_URL", "https://frontend.internal/")
    monkeypatch.setenv("JWT_JWKS_URL", "http://web:3000/api/auth/jwks")

    assert jwks_url() == "https://frontend.internal/api/auth/jwks"


def test_jwks_url_falls_back_to_configured_url(monkeypatch):
    monkeypatch.delenv("QEVN_FRONTEND_URL", raising=False)
    monkeypatch.setenv("JWT_JWKS_URL", "http://web:3000/api/auth/jwks")

    assert jwks_url() == "http://web:3000/api/auth/jwks"
