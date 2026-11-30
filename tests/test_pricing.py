from datetime import UTC, datetime, timedelta

from tracker.models import Availability, Item, PricePoint, Source, ThresholdType
from tracker.pricing import best_price, chart_data, latest_point, threshold_price

T0 = datetime(2026, 11, 30, tzinfo=UTC)
IN, OUT = Availability.IN_STOCK, Availability.OUT_OF_STOCK


def point(price, hours=0, availability=IN, **kwargs):
    return PricePoint(
        effective_price=price,
        checked_at=T0 + timedelta(hours=hours),
        availability=availability,
        **kwargs,
    )


def source(domain, *points, enabled=True):
    return Source(url=f"https://{domain}/x", domain=domain, prices=list(points), enabled=enabled)


def test_latest_point_skips_errors():
    s = source("a.ru", point(100, 0), point(90, 1), point(None, 2, error="HTTP 403"))
    assert latest_point(s).effective_price == 90


def test_best_price_prefers_in_stock_and_ignores_suspicious_and_disabled():
    item = Item(
        sources=[
            source("a.ru", point(100)),
            source("b.ru", point(80, availability=OUT)),
            source("c.ru", point(50, suspicious=True)),
            source("d.ru", point(40), enabled=False),
        ]
    )
    best = best_price(item)
    assert best.price == 100
    assert best.source.domain == "a.ru"


def test_best_price_falls_back_to_out_of_stock():
    item = Item(sources=[source("b.ru", point(80, availability=OUT))])
    assert best_price(item).price == 80


def test_best_price_none_without_points():
    assert best_price(Item(sources=[source("a.ru")])) is None


def test_threshold_rub_and_percent():
    assert threshold_price(Item()) is None
    rub = Item(threshold_type=ThresholdType.RUB, threshold_value=2500000)
    assert threshold_price(rub) == 2500000
    item = Item(baseline_price=2663400, threshold_type=ThresholdType.PERCENT, threshold_value=1000)
    assert threshold_price(item) == 2397100  # −10% от 26 634 ₽ = 23 970,60 → 23 971 ₽
    item.baseline_price = None
    assert threshold_price(item) is None


def test_chart_data():
    item = Item(
        baseline_price=10000,
        threshold_type=ThresholdType.RUB,
        threshold_value=9000,
        sources=[source("a.ru", point(9500, 1), point(10000, 0), point(None, 2, error="капча"))],
    )
    data = chart_data(item)
    assert data["threshold"] == 90
    assert data["baseline"] == 100
    [line] = data["datasets"]
    assert line["label"] == "a.ru"
    assert [p["y"] for p in line["data"]] == [100, 95]  # по времени, без ошибочной точки
