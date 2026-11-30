"""Расчёты по ценам: последняя точка источника, лучшая цена товара, порог."""

from dataclasses import dataclass
from datetime import UTC, datetime

from tracker.models import Availability, Item, PricePoint, Source, ThresholdType


def latest_point(source: Source) -> PricePoint | None:
    """Последняя успешная (без ошибки) точка цены источника."""
    points = [p for p in source.prices if p.error is None and p.effective_price]
    return max(points, key=lambda p: p.checked_at, default=None)


@dataclass
class BestPrice:
    price: int
    source: Source
    point: PricePoint


def best_price(item: Item) -> BestPrice | None:
    """Минимальная фактическая цена среди включённых источников в наличии.

    Подозрительные точки не участвуют. Если ни один источник не в наличии —
    берётся минимум среди всех (лучше показать цену, чем ничего).
    """
    candidates = []
    for source in item.sources:
        point = latest_point(source)
        if source.enabled and point and not point.suspicious:
            candidates.append(BestPrice(point.effective_price, source, point))
    in_stock = [c for c in candidates if c.point.availability == Availability.IN_STOCK]
    return min(in_stock or candidates, key=lambda c: c.price, default=None)


def threshold_price(item: Item) -> int | None:
    """Порог в копейках: цена, ниже которой товар попадает в уведомления.

    rub — абсолютная цена; percent — снижение от базовой цены
    (threshold_value в сотых долях процента: 750 = 7,5%).
    """
    if item.threshold_type is None or item.threshold_value is None:
        return None
    if item.threshold_type == ThresholdType.RUB:
        return item.threshold_value
    if item.baseline_price is None:
        return None
    raw = item.baseline_price * (10000 - item.threshold_value) / 10000
    return round(raw / 100) * 100  # до целых рублей: копейки в пороге не нужны


def chart_data(item: Item) -> dict:
    """Данные для графика: линия на каждый источник (в рублях), порог и базовая цена."""
    datasets = []
    for source in item.sources:
        good = [p for p in source.prices if p.error is None and p.effective_price]
        points = sorted((p for p in good if not p.suspicious), key=lambda p: p.checked_at)
        datasets.append(
            {
                "label": source.domain,
                "data": [
                    {"x": _timestamp_ms(p.checked_at), "y": p.effective_price / 100} for p in points
                ],
            }
        )
    limit = threshold_price(item)
    return {
        "datasets": datasets,
        "threshold": limit / 100 if limit else None,
        "baseline": item.baseline_price / 100 if item.baseline_price else None,
    }


def _timestamp_ms(moment: datetime) -> int:
    if moment.tzinfo is None:  # SQLite возвращает время без пояса; в БД всегда UTC
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp() * 1000)
