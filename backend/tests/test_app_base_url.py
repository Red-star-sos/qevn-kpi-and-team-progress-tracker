from app.config import app_base_url


def test_app_base_url_prefers_frontend_origin(monkeypatch):
    monkeypatch.setenv("QEVN_FRONTEND_URL", "https://qevn.example/")
    monkeypatch.setenv("APP_BASE_URL", "https://legacy.example/")

    assert app_base_url() == "https://qevn.example"


def test_app_base_url_falls_back_to_legacy_setting(monkeypatch):
    monkeypatch.delenv("QEVN_FRONTEND_URL", raising=False)
    monkeypatch.setenv("APP_BASE_URL", "https://legacy.example/")

    assert app_base_url() == "https://legacy.example"
