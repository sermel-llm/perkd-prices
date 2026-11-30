import os

import pytest

from tracker.settings import get_settings

# Читается при импорте приложения (настройка cookie), поэтому задаём до импорта тестов:
# TestClient ходит по http, а Secure-cookie по http не возвращаются
os.environ["TRACKER_COOKIE_SECURE"] = "false"


@pytest.fixture(autouse=True)
def no_real_telegram(monkeypatch):
    """Тесты никогда не пишут в настоящий чат, даже если в .env есть токен."""
    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TRACKER_TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("TRACKER_SCHEDULER_ENABLED", "false")
    # Вход выключен по умолчанию (dev без пароля); тесты входа включают его сами
    monkeypatch.setenv("TRACKER_ENV", "dev")
    monkeypatch.setenv("TRACKER_AUTH", "internal")
    monkeypatch.delenv("TRACKER_PASSWORD_HASH", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def no_real_crawl(monkeypatch):
    """Кнопка «Обойти сейчас» в тестах не ходит в настоящие магазины и не пишет в dev-БД."""
    monkeypatch.setattr("tracker.app.run_crawl_in_background", lambda: None)
