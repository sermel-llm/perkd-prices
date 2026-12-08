"""Таблицы базы данных. Все цены хранятся в копейках (целые числа)."""

import enum
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from tracker.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator):
    """Время в UTC. SQLite не хранит часовой пояс, поэтому при чтении он добавляется заново.

    Без этого прочитанное из БД время «без пояса» нельзя сравнить со свежим «с поясом».
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


def str_enum(enum_class: type[enum.StrEnum]) -> Enum:
    """Enum, который хранит в базе значения ('rub'), а не имена ('RUB')."""
    return Enum(
        enum_class,
        native_enum=False,
        values_callable=lambda members: [m.value for m in members],
    )


class ThresholdType(enum.StrEnum):
    RUB = "rub"
    PERCENT = "percent"


class SourceMethod(enum.StrEnum):
    PARSER = "parser"
    LLM = "llm"
    MANUAL = "manual"  # цену ввёл пользователь (источник с ошибкой обхода); действует один день


class Availability(enum.StrEnum):
    IN_STOCK = "in_stock"
    OUT_OF_STOCK = "out_of_stock"
    PREORDER = "preorder"
    UNKNOWN = "unknown"


class Category(Base):
    __tablename__ = "category"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)

    items: Mapped[list["Item"]] = relationship(back_populates="category")


class Item(Base):
    __tablename__ = "item"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category_id: Mapped[int] = mapped_column(ForeignKey("category.id"))
    # Цена на момент добавления: от неё считается порог в процентах
    baseline_price: Mapped[int | None] = mapped_column(Integer)
    # Порог уведомления: в копейках (rub) или в сотых долях процента (percent: 750 = 7,5%)
    threshold_type: Mapped[ThresholdType | None] = mapped_column(str_enum(ThresholdType))
    threshold_value: Mapped[int | None] = mapped_column(Integer)
    # «Отслеживается»: товар в сводке и в срочных сообщениях Telegram; цены собираются всегда
    in_digest: Mapped[bool] = mapped_column(Boolean, default=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)

    category: Mapped[Category] = relationship(back_populates="items")
    sources: Mapped[list["Source"]] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )
    image: Mapped["ItemImage | None"] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )


class ItemImage(Base):
    """Картинка товара: WebP до 512 px. В базе, а не файлом, — попадает в бэкап."""

    __tablename__ = "item_image"

    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), primary_key=True)
    # Сами байты читаются только при отдаче картинки, а не при каждом списке товаров
    data: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    content_type: Mapped[str] = mapped_column(String(50), default="image/webp")
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)

    item: Mapped[Item] = relationship(back_populates="image")


class Source(Base):
    __tablename__ = "source"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"))
    url: Mapped[str] = mapped_column(Text, unique=True)
    domain: Mapped[str] = mapped_column(String(100))
    method: Mapped[SourceMethod] = mapped_column(
        str_enum(SourceMethod), default=SourceMethod.PARSER
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    fail_streak: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_success_at: Mapped[datetime | None] = mapped_column(UtcDateTime())

    item: Mapped[Item] = relationship(back_populates="sources")
    prices: Mapped[list["PricePoint"]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )


class PricePoint(Base):
    __tablename__ = "price_point"
    __table_args__ = (Index("ix_price_point_source_time", "source_id", "checked_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("source.id"))
    checked_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    regular_price: Mapped[int | None] = mapped_column(Integer)
    sale_price: Mapped[int | None] = mapped_column(Integer)
    # Фактическая цена: sale_price, если есть скидка, иначе regular_price
    effective_price: Mapped[int | None] = mapped_column(Integer)
    availability: Mapped[Availability] = mapped_column(
        str_enum(Availability), default=Availability.UNKNOWN
    )
    method: Mapped[SourceMethod] = mapped_column(
        str_enum(SourceMethod), default=SourceMethod.PARSER
    )
    # Ошибка сканирования (капча, HTTP 403, цена не найдена); цены при этом пустые
    error: Mapped[str | None] = mapped_column(Text)
    # Подозрительный скачок: не участвует в минимумах
    suspicious: Mapped[bool] = mapped_column(Boolean, default=False)

    source: Mapped[Source] = relationship(back_populates="prices")


class AppSettings(Base):
    """Глобальные настройки: одна строка с id=1, меняются на странице «Настройки»."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Время обходов и сводок по местному времени, через запятую: «08:00, 14:00, 20:00»
    crawl_times: Mapped[str] = mapped_column(String(200), default="08:00, 14:00, 20:00")
    digest_times: Mapped[str] = mapped_column(String(200), default="20:30")
    # Тихие часы: срочные сообщения откладываются до их окончания
    quiet_start: Mapped[str] = mapped_column(String(5), default="23:00")
    quiet_end: Mapped[str] = mapped_column(String(5), default="08:00")
    # Содержание сводки: все товары или только те, где что-то изменилось
    digest_only_changes: Mapped[bool] = mapped_column(Boolean, default=False)
    # Ежедневное «я жив», даже если событий нет
    heartbeat: Mapped[bool] = mapped_column(Boolean, default=True)
    # Сколько раз в день можно звать Claude, когда парсер не справился
    llm_daily_limit: Mapped[int] = mapped_column(Integer, default=20)


class LlmCall(Base):
    """Вызовы Claude: для дневного лимита и разбора ошибок."""

    __tablename__ = "llm_call"

    id: Mapped[int] = mapped_column(primary_key=True)
    called_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow, index=True)
    url: Mapped[str] = mapped_column(Text)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)


class NotificationStatus(enum.StrEnum):
    PENDING = "pending"  # ждёт отправки (например, тихие часы)
    SENT = "sent"
    FAILED = "failed"  # будет повторена


class NotificationLog(Base):
    """Журнал сообщений в Telegram: очередь, история и защита от повторов."""

    __tablename__ = "notification_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    # urgent — новый минимум; problem — сбой источника или обхода; digest — сводка
    kind: Mapped[str] = mapped_column(String(20))
    # Ключ защиты от повторов: одно и то же событие не отправляется дважды
    key: Mapped[str | None] = mapped_column(String(200), unique=True)
    text: Mapped[str] = mapped_column(Text)
    # Кнопки-ссылки: JSON-список пар [текст, url]
    buttons: Mapped[str | None] = mapped_column(Text)
    # Можно ли отправлять в тихие часы (сводка — да: её время выбрано явно)
    quiet_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[NotificationStatus] = mapped_column(
        str_enum(NotificationStatus), default=NotificationStatus.PENDING
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class CrawlRun(Base):
    """Итог обхода: переживает перезапуск сервиса (главная, «События»)."""

    __tablename__ = "crawl_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime())
    finished_at: Mapped[datetime] = mapped_column(UtcDateTime(), index=True)
    checked: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    # Тексты ошибок источников и события обхода: [{"text": "...", "urgent": true}]
    errors: Mapped[list] = mapped_column(JSON, default=list)
    events: Mapped[list] = mapped_column(JSON, default=list)
