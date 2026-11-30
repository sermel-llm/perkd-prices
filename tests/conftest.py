import pytest

from tracker.settings import get_settings


@pytest.fixture(autouse=True)
def no_real_telegram(monkeypatch):
    """Тесты никогда не пишут в настоящий чат, даже если в .env есть токен."""
    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TRACKER_TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("TRACKER_SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
