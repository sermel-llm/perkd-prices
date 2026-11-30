"""Тексты сообщений в Telegram (HTML). Только форматирование — никаких отправок."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from tracker.models import Availability, Item, Source
from tracker.notify.telegram import escape
from tracker.pricing import best_price, threshold_price
from tracker.rules import Event, history_min, price_at

Buttons = list[tuple[str, str]]


@dataclass
class Message:
    text: str
    buttons: Buttons
    key: str | None = None  # защита от повторной отправки того же события


def rub(kopecks: int | None) -> str:
    if kopecks is None:
        return "—"
    return f"{kopecks // 100:,}".replace(",", " ") + " ₽"


def percent_change(new: int, old: int | None) -> str:
    """26 634 → 25 768: «−3,3%»."""
    if not old:
        return ""
    value = (new - old) / old * 100
    sign = "−" if value < 0 else "+"
    return f"{sign}{abs(value):.1f}%".replace(".", ",")


def _store_button(source: Source) -> tuple[str, str]:
    return (f"Открыть {source.domain}", source.url)


def urgent_low(event: Event) -> Message:
    """🔥 Новый исторический минимум — отправляется сразу (или после тихих часов)."""
    item, source = event.item, event.source
    lines = [
        "🔥 <b>Новый исторический минимум</b>",
        f"{escape(item.name)}: <b>{rub(event.price)}</b> на {escape(source.domain)}",
        f"был {rub(event.previous)}",
    ]
    details = []
    if item.baseline_price:
        details.append(f"от базовой {percent_change(event.price, item.baseline_price)}")
    limit = threshold_price(item)
    if limit is not None:
        details.append("ниже порога ✅" if event.price <= limit else f"порог {rub(limit)}")
    if details:
        lines[-1] += " · " + " · ".join(details)
    return Message("\n".join(lines), [_store_button(source)], key=f"low:{item.id}:{event.price}")


def source_failing(event: Event) -> Message:
    source = event.source
    text = (
        f"⚠️ <b>{escape(source.domain)}</b> не проверяется {source.fail_streak} раза подряд\n"
        f"Товар: {escape(event.item.name)}\n"
        f"Причина: {escape(source.last_error or 'неизвестно')}"
    )
    since = source.last_success_at.date().isoformat() if source.last_success_at else "never"
    return Message(text, [_store_button(source)], key=f"failing:{source.id}:{since}")


def crawl_failed(error: str, when: datetime) -> Message:
    text = f"❌ <b>Обход не выполнен</b>\n{escape(error)}"
    return Message(text, [], key=f"crawl-failed:{when:%Y-%m-%dT%H}")


@dataclass
class DigestLine:
    item: Item
    price: int
    source: Source
    changed: bool
    text: str


def _digest_line(item: Item, now: datetime) -> DigestLine | None:
    best = best_price(item)
    if best is None:
        return None
    price = best.price
    day_ago = price_at(item, now - timedelta(days=1))
    month_min = history_min(item, now - timedelta(days=30), now + timedelta(seconds=1))
    all_time = history_min(item, None, now + timedelta(seconds=1))
    limit = threshold_price(item)

    head = f"<b>{escape(item.name)}</b>\n{rub(price)} — {escape(best.source.domain)}"
    if best.point.availability != Availability.IN_STOCK:
        head += " (нигде нет в наличии)"
    facts = []
    if day_ago and day_ago != price:
        arrow = "↓" if price < day_ago else "↑"
        facts.append(f"{arrow} за сутки {rub(day_ago)} → {rub(price)}")
    if item.baseline_price:
        facts.append(f"от базовой {percent_change(price, item.baseline_price)}")
    if limit is not None:
        facts.append("✅ ниже порога" if price <= limit else f"порог {rub(limit)}")
    if all_time is not None and price <= all_time:
        facts.append("🔥 исторический минимум")
    elif month_min is not None and price <= month_min:
        facts.append("минимум за 30 дней")
    elif all_time is not None:
        facts.append(f"ист. минимум {rub(all_time)}")

    changed = bool(day_ago and day_ago != price) or (limit is not None and price <= limit)
    return DigestLine(item, price, best.source, changed, head + "\n" + " · ".join(facts))


def digest(
    items: list[Item], now: datetime, local_date: str, only_changes: bool, heartbeat: bool
) -> Message | None:
    """Ежедневная сводка. None — отправлять нечего (нет изменений и выключен heartbeat)."""
    lines = [line for item in items if (line := _digest_line(item, now))]
    shown = [line for line in lines if line.changed] if only_changes else lines
    # Подробности ошибок — в интерфейсе (⚠️ у источника); в сводке только их число
    errors = sum(1 for i in items for s in i.sources if s.enabled and s.last_error)
    errors_line = f"⚠️ Не обработано (ошибки): {errors}" if errors else ""
    key = f"digest:{local_date}:{now:%H%M}"
    if not shown:
        if not heartbeat:
            return None  # о сломанных источниках и так приходит отдельное сообщение
        text = f"✅ Трекер работает. За сутки изменений нет ({local_date})."
        return Message("\n".join(filter(None, [text, errors_line])), [], key=key)

    parts = [f"📊 <b>Сводка цен — {local_date}</b>"]
    parts += [line.text for line in shown]
    if only_changes and len(shown) < len(lines):
        parts.append(f"<i>Без изменений: {len(lines) - len(shown)} товаров</i>")
    if errors_line:
        parts.append(errors_line)
    buttons = [(f"{line.item.name[:24]}: {line.source.domain}", line.source.url) for line in shown]
    return Message("\n\n".join(parts), buttons[:10], key=key)
