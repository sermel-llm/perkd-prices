"""Настройки приложения: читаются из переменных окружения и файла .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="TRACKER_", extra="ignore")

    # dev — разработка, prod — рабочая версия на хостинге
    env: str = "dev"
    database_path: Path = Path("data/tracker.db")
    timezone: str = "Europe/Moscow"
    # Обходы по расписанию; выключается, например, для второго экземпляра приложения
    scheduler_enabled: bool = True

    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path}"


@lru_cache
def get_settings() -> Settings:
    """Настройки читаются один раз и дальше берутся из кэша."""
    return Settings()
