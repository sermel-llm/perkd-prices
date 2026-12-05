"""Настройки приложения: читаются из переменных окружения и файла .env."""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="TRACKER_", extra="ignore")

    # dev — разработка, prod — рабочая версия на хостинге
    env: str = "dev"
    database_path: Path = Path("data/tracker.db")
    timezone: str = "Europe/Moscow"
    # Обходы по расписанию; выключается, например, для второго экземпляра приложения
    scheduler_enabled: bool = True

    # Вход в интерфейс. internal — свой пароль; proxy — вход обеспечивает общий прокси perkd
    auth: Literal["internal", "proxy"] = "internal"
    # argon2-хэш пароля: сгенерировать командой `tracker hash-password`
    password_hash: SecretStr | None = None
    # Секрет подписи cookie сессии (длинная случайная строка); без него сессии живут до перезапуска
    secret_key: SecretStr | None = None
    # Cookie только по HTTPS. false — только для локальной разработки по http
    cookie_secure: bool = True

    # Бэкап: публичный ключ age (age1...) — копии шифруются; без него — не шифруются
    backup_age_recipient: str | None = None
    # Приватный git-репозиторий для копий (только зашифрованных), например
    # git@github.com:me/price-tracker-data.git; ключ доступа — backup_ssh_key
    backup_git_remote: str | None = None
    backup_ssh_key: Path | None = None
    # Сколько ежедневных копий хранить рядом с базой
    backup_keep: int = 14

    # Запасной вариант через Claude: claude-cli — `claude -p` под аккаунтом пользователя
    # (вход: claude setup-token → CLAUDE_CODE_OAUTH_TOKEN); off — не использовать
    llm: Literal["off", "claude-cli"] = "claude-cli"
    llm_command: str = "claude"
    llm_model: str = "haiku"
    # Дата выпуска токена `claude setup-token` (ГГГГ-ММ-ДД): токен действует год, из самого
    # токена срок не прочитать — по этой дате трекер напомнит о перевыпуске
    claude_token_issued: date | None = None

    # Адреса для ссылок в сообщениях: страница perkd и рабочий сервер трекера
    perkd_url: str | None = None
    public_url: str | None = None

    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    @field_validator("claude_token_issued", mode="before")
    @classmethod
    def _empty_date(cls, value):
        # Пустая строка из .env.example означает «не задано»
        return value or None

    @property
    def backup_dir(self) -> Path:
        return self.database_path.parent / "backups"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path}"


@lru_cache
def get_settings() -> Settings:
    """Настройки читаются один раз и дальше берутся из кэша."""
    return Settings()
