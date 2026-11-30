from pathlib import Path

from tracker.settings import Settings


def test_defaults_without_env_file(monkeypatch):
    monkeypatch.delenv("TRACKER_DATABASE_PATH", raising=False)

    settings = Settings(_env_file=None)

    assert settings.env == "dev"
    assert settings.database_url == "sqlite:///data/tracker.db"


def test_values_from_environment(monkeypatch):
    monkeypatch.setenv("TRACKER_DATABASE_PATH", "/tmp/test.db")
    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", "123:secret")

    settings = Settings(_env_file=None)

    assert settings.database_path == Path("/tmp/test.db")
    assert settings.telegram_bot_token.get_secret_value() == "123:secret"
    assert "123:secret" not in repr(settings)
