import json
from datetime import UTC, datetime, time, timedelta

import pytest
import respx
from sqlalchemy.orm import Session

from tracker.crawl import CrawlReport
from tracker.db import Base, make_engine
from tracker.models import (
    AppSettings,
    Availability,
    Category,
    Item,
    NotificationLog,
    PricePoint,
    Source,
    ThresholdType,
    utcnow,
)
from tracker.notify import messages, service
from tracker.rules import Event, EventKind
from tracker.settings import get_settings

TOKEN = "1:T"
API = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
IN = Availability.IN_STOCK


@pytest.fixture
def telegram_on(monkeypatch):
    monkeypatch.setenv("TRACKER_TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TRACKER_TELEGRAM_CHAT_ID", "42")
    get_settings.cache_clear()


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(AppSettings(id=1, quiet_start="23:00", quiet_end="08:00"))
        session.commit()
        yield session


def make_item(session, prices, name="SSD <1TB>", **kwargs):
    """prices: список (цена ₽, часов назад) для одного источника."""
    source = Source(url="https://kns.ru/ssd", domain="kns.ru")
    now = utcnow()
    for price, hours in prices:
        source.prices.append(
            PricePoint(
                effective_price=price * 100,
                checked_at=now - timedelta(hours=hours),
                availability=IN,
            )
        )
    category = session.query(Category).filter_by(name="ПК").first() or Category(name="ПК")
    source.url += f"/{name}"  # у каждого товара своя ссылка
    item = Item(name=name, category=category, sources=[source], **kwargs)
    session.add(item)
    session.commit()
    return item


def sent_texts(route):
    return [json.loads(call.request.content)["text"] for call in route.calls]


@pytest.mark.parametrize(
    ("now", "quiet"),
    [("23:30", True), ("03:00", True), ("07:59", True), ("08:00", False), ("12:00", False)],
)
def test_is_quiet_over_midnight(now, quiet):
    assert service.is_quiet(time.fromisoformat(now), "23:00", "08:00") is quiet


def test_is_quiet_same_day_and_disabled():
    assert service.is_quiet(time(14), "13:00", "15:00")
    assert not service.is_quiet(time(14), "00:00", "00:00")


def test_urgent_message_text(session):
    item = make_item(
        session,
        [(30000, 48), (27000, 0)],
        baseline_price=2900000,
        threshold_type=ThresholdType.RUB,
        threshold_value=2750000,
    )
    event = Event(EventKind.NEW_ALL_TIME_LOW, item, 2700000, 3000000, item.sources[0])
    message = messages.urgent_low(event)
    assert "SSD &lt;1TB&gt;" in message.text  # имя экранировано для HTML
    assert "27 000 ₽" in message.text and "был 30 000 ₽" in message.text
    assert "от базовой −6,9%" in message.text and "ниже порога ✅" in message.text
    assert message.buttons == [("Открыть kns.ru", "https://kns.ru/ssd/SSD <1TB>")]
    assert message.key == f"low:{item.id}:2700000"


@respx.mock
def test_urgent_waits_for_quiet_hours_then_sent_once(session, telegram_on):
    route = respx.post(API).respond(200, json={"ok": True})
    item = make_item(session, [(30000, 48), (27000, 0)])
    event = Event(EventKind.NEW_ALL_TIME_LOW, item, 2700000, 3000000, item.sources[0])
    report = CrawlReport(events=[event])

    service.notify_report(session, report)
    night = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
    assert service.flush(session, now=night) == 0  # тихие часы — ждём
    assert route.call_count == 0

    service.notify_report(session, report)  # то же событие ещё раз — дубль не создаётся
    morning = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    assert service.flush(session, now=morning) == 1
    assert "Новый исторический минимум" in sent_texts(route)[0]
    assert session.query(NotificationLog).one().status == "sent"


@respx.mock
def test_failed_send_is_retried(session, telegram_on):
    route = respx.post(API)
    route.side_effect = [
        respx.MockResponse(502, json={"description": "Bad Gateway"}),
        respx.MockResponse(200, json={"ok": True}),
    ]
    service.queue(session, "problem", messages.Message("x", [], key="k"))
    noon = datetime(2026, 12, 1, 12, tzinfo=UTC)
    assert service.flush(session, now=noon) == 0
    entry = session.query(NotificationLog).one()
    assert (entry.status, entry.error) == ("failed", "Telegram 502: Bad Gateway")
    assert service.flush(session, now=noon) == 1
    assert entry.attempts == 2 and entry.status == "sent"


def test_nothing_sent_without_token(session):
    service.queue(session, "problem", messages.Message("x", []))
    assert service.flush(session) == 0
    assert session.query(NotificationLog).one().status == "pending"


def test_digest_content(session):
    make_item(
        session,
        [(28000, 30), (26000, 0)],
        name="SSD",
        baseline_price=2800000,
        threshold_type=ThresholdType.PERCENT,
        threshold_value=500,  # −5% от 28 000 = 26 600
    )
    make_item(session, [(5000, 30), (5000, 0)], name="Мышь")
    items = session.query(Item).all()
    message = messages.digest(items, utcnow(), "01.12", only_changes=False, heartbeat=True)
    assert "Сводка цен — 01.12" in message.text
    assert "↓ за сутки 28 000 ₽ → 26 000 ₽" in message.text
    assert "от базовой −7,1%" in message.text and "✅ ниже порога" in message.text
    assert "Мышь" in message.text
    assert len(message.buttons) == 2
    assert "Не обработано" not in message.text  # ошибок нет — строки нет

    only = messages.digest(items, utcnow(), "01.12", only_changes=True, heartbeat=True)
    assert "Мышь" not in only.text and "Без изменений: 1 товаров" in only.text


def test_digest_heartbeat_and_silence(session):
    make_item(session, [(5000, 30), (5000, 0)], name="Мышь")
    items = session.query(Item).all()
    beat = messages.digest(items, utcnow(), "01.12", only_changes=True, heartbeat=True)
    assert beat.text.startswith("✅ Трекер работает")
    assert messages.digest(items, utcnow(), "01.12", only_changes=True, heartbeat=False) is None


@respx.mock
def test_send_digest_goes_out_even_in_quiet_hours(session, telegram_on, monkeypatch):
    route = respx.post(API).respond(200, json={"ok": True})
    make_item(session, [(28000, 30), (26000, 0)], name="SSD")
    night = datetime(2026, 12, 1, 0, 30, tzinfo=UTC)  # 03:30 по Москве
    monkeypatch.setattr(
        service, "local_now", lambda: night.astimezone(service.ZoneInfo("Europe/Moscow"))
    )
    assert service.send_digest(session)
    assert "Сводка цен" in sent_texts(route)[0]
    assert not service.send_digest(session)  # та же сводка в ту же минуту — не дублируется


@respx.mock
def test_crawl_where_everything_fails_raises_alarm(session, telegram_on, monkeypatch):
    route = respx.post(API).respond(200, json={"ok": True})
    report = CrawlReport(checked=3, failed=3)
    monkeypatch.setattr(service, "crawl_all", lambda s: report)
    monkeypatch.setattr(service, "local_now", lambda: datetime(2026, 12, 1, 12, tzinfo=UTC))
    service.crawl_and_notify(session)
    assert "Обход не выполнен" in sent_texts(route)[0]


def test_digest_shows_only_error_count(session):
    item = make_item(session, [(28000, 30), (26000, 0)], name="SSD")
    for number, error in enumerate(["HTTP 401", "капча"]):
        item.sources.append(
            Source(url=f"https://shop{number}.ru/x", domain=f"shop{number}.ru", last_error=error)
        )
    item.sources.append(
        Source(url="https://off.ru/x", domain="off.ru", last_error="x", enabled=False)
    )
    session.commit()
    message = messages.digest([item], utcnow(), "01.12", only_changes=False, heartbeat=True)
    assert "⚠️ Не обработано (ошибки): 2" in message.text
    assert "HTTP 401" not in message.text and "shop0.ru" not in message.text


def test_heartbeat_mentions_error_count(session):
    item = make_item(session, [(5000, 30), (5000, 0)], name="Мышь")
    item.sources[0].last_error = "капча"
    session.commit()
    beat = messages.digest([item], utcnow(), "01.12", only_changes=True, heartbeat=True)
    assert beat.text.endswith("Не обработано (ошибки): 1")
