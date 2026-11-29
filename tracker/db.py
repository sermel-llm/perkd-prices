"""Подключение к базе данных SQLite."""

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from tracker.settings import get_settings


class Base(DeclarativeBase):
    """Общий предок всех моделей: по нему Alembic находит таблицы."""


def make_engine(url: str | None = None):
    url = url or get_settings().database_url
    # check_same_thread=False: веб-сервер и планировщик работают в разных потоках
    return create_engine(url, connect_args={"check_same_thread": False})


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
