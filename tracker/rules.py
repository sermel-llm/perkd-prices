"""Правила: что считать событием по истории цен.

Цена товара в момент времени — минимальная фактическая цена среди его источников
(последняя удачная точка каждого источника; в наличии, если такие есть).
Подозрительные точки нигде не участвуют.
"""

import enum
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tracker.models import Availability, Item, PricePoint, Source
from tracker.pricing import best_price, threshold_price

# Скачок больше 40% за одну проверку — скорее ошибка разбора, чем реальная цена
SUSPICIOUS_JUMP = 0.40
# После стольких неудач подряд источник считается сломанным (сообщаем один раз)
FAILING_STREAK = 3


def is_suspicious(previous: int | None, new: int) -> bool:
    if not previous:
        return False
    return abs(new - previous) / previous > SUSPICIOUS_JUMP


class EventKind(enum.StrEnum):
    NEW_ALL_TIME_LOW = "new_all_time_low"  # срочно
    BELOW_THRESHOLD = "below_threshold"
    LOW_30_DAYS = "low_30_days"
    PRICE_DROP = "price_drop"
    SOURCE_FAILING = "source_failing"

    @property
    def urgent(self) -> bool:
        return self is EventKind.NEW_ALL_TIME_LOW


@dataclass
class Event:
    kind: EventKind
    item: Item
    price: int | None = None  # текущая цена товара, копейки
    previous: int | None = None  # с чем сравнивали
    source: Source | None = None

    def describe(self) -> str:
        """Короткое описание для интерфейса и журнала."""
        rub = _rub
        match self.kind:
            case EventKind.NEW_ALL_TIME_LOW:
                return (
                    f"{self.item.name}: новый исторический минимум {rub(self.price)} "
                    f"(был {rub(self.previous)})"
                )
            case EventKind.BELOW_THRESHOLD:
                return f"{self.item.name}: {rub(self.price)} — ниже порога {rub(self.previous)}"
            case EventKind.LOW_30_DAYS:
                return f"{self.item.name}: минимум за 30 дней {rub(self.price)}"
            case EventKind.PRICE_DROP:
                return f"{self.item.name}: цена снизилась {rub(self.previous)} → {rub(self.price)}"
            case EventKind.SOURCE_FAILING:
                return (
                    f"{self.item.name}: {self.source.domain} не проверяется "
                    f"{self.source.fail_streak} раза подряд — {self.source.last_error}"
                )


def _rub(kopecks: int | None) -> str:
    return "—" if kopecks is None else f"{kopecks // 100:,} ₽".replace(",", " ")


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _good(point: PricePoint) -> bool:
    return point.error is None and bool(point.effective_price) and not point.suspicious


def price_at(item: Item, moment: datetime) -> int | None:
    """Цена товара по состоянию на момент `moment` (только точки строго раньше него)."""
    latest: list[PricePoint] = []
    for source in item.sources:
        if not source.enabled:
            continue
        points = [p for p in source.prices if _good(p) and _aware(p.checked_at) < moment]
        if points:
            latest.append(max(points, key=lambda p: _aware(p.checked_at)))
    in_stock = [p for p in latest if p.availability == Availability.IN_STOCK]
    return min((p.effective_price for p in in_stock or latest), default=None)


def previous_price(item: Item, now: datetime) -> tuple[int, bool] | None:
    """С чем сравнивать текущую цену: (цена, это_вчера).

    Цена сутки назад; если за вчера данных нет — предыдущее значение в базе
    (по состоянию на момент перед последней удачной точкой).
    """
    yesterday = price_at(item, now - timedelta(days=1))
    if yesterday is not None:
        return yesterday, True
    times = sorted(
        {_aware(p.checked_at) for s in item.sources if s.enabled for p in s.prices if _good(p)}
    )
    if len(times) < 2:
        return None
    earlier = price_at(item, times[-1])
    return (earlier, False) if earlier is not None else None


def history_min(item: Item, start: datetime | None, end: datetime) -> int | None:
    """Минимум среди точек в наличии в интервале [start, end)."""
    prices = [
        p.effective_price
        for source in item.sources
        for p in source.prices
        if _good(p)
        and p.availability == Availability.IN_STOCK
        and _aware(p.checked_at) < end
        and (start is None or _aware(p.checked_at) >= start)
    ]
    return min(prices, default=None)


def item_events(item: Item, crawl_started: datetime) -> list[Event]:
    """События товара по итогам обхода, начатого в `crawl_started`."""
    events: list[Event] = []
    for source in item.sources:
        if source.enabled and source.fail_streak == FAILING_STREAK:
            events.append(Event(EventKind.SOURCE_FAILING, item, source=source))

    best = best_price(item)
    if best is None or best.point.availability != Availability.IN_STOCK:
        return events
    price = best.price

    all_time = history_min(item, None, crawl_started)
    if all_time is not None and price < all_time:
        events.append(Event(EventKind.NEW_ALL_TIME_LOW, item, price, all_time, best.source))
    else:
        month = history_min(item, crawl_started - timedelta(days=30), crawl_started)
        if month is not None and price < month:
            events.append(Event(EventKind.LOW_30_DAYS, item, price, month, best.source))

    previous = price_at(item, crawl_started)
    if previous is not None and price < previous:
        events.append(Event(EventKind.PRICE_DROP, item, price, previous, best.source))

    limit = threshold_price(item)
    if limit is not None and price <= limit:
        events.append(Event(EventKind.BELOW_THRESHOLD, item, price, limit, best.source))
    return events
