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
    # Настоящий Claude в тестах не вызывается; тесты Claude подставляют свой Backend
    monkeypatch.setenv("TRACKER_LLM", "off")
    # Ссылки в сводке берутся из .env разработчика — в тестах их нет
    monkeypatch.setenv("TRACKER_PERKD_URL", "")
    monkeypatch.setenv("TRACKER_PUBLIC_URL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def no_real_crawl(monkeypatch):
    """Кнопка «Обойти сейчас» в тестах не ходит в настоящие магазины и не пишет в dev-БД."""
    monkeypatch.setattr("tracker.app.run_crawl_in_background", lambda: None)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Каждый тест — со своей пустой БД: настоящая data/tracker.db тестам недоступна."""
    from sqlalchemy.orm import sessionmaker

    from tracker.app import app, get_session
    from tracker.db import Base, make_engine

    path = tmp_path / "isolated" / "tracker.db"
    path.parent.mkdir()
    monkeypatch.setenv("TRACKER_DATABASE_PATH", str(path))
    get_settings.cache_clear()
    engine = make_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)

    def override():
        with TestSession() as session:
            yield session

    app.dependency_overrides[get_session] = override
    yield
    app.dependency_overrides.clear()
