from datetime import UTC, datetime, timedelta

from tracker.models import Availability, Item, PricePoint, Source, ThresholdType
from tracker.pricing import (
    best_price,
    chart_data,
    daily_minimums,
    last_known_point,
    latest_point,
    threshold_price,
)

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


def test_daily_minimums_across_stores():
    # 21:30 UTC = 00:30 МСК следующего дня: день считается по московскому времени
    def at(price, hour, availability=IN, **kw):
        return PricePoint(
            effective_price=price,
            checked_at=datetime(2026, 11, 30, hour, 30, tzinfo=UTC),
            availability=availability,
            **kw,
        )

    item = Item(
        sources=[
            source("a.ru", at(2800000, 10), at(2700000, 21)),
            source("b.ru", at(2750000, 12), at(2000000, 13, suspicious=True)),
            source("c.ru", at(2500000, 11, availability=OUT)),
        ]
    )
    days = daily_minimums(item, "Europe/Moscow")
    assert days == [
        {"date": "2026-11-30", "price": 27500.0, "store": "b.ru", "in_stock": True},
        {"date": "2026-12-01", "price": 27000.0, "store": "a.ru", "in_stock": True},
    ]


def test_daily_minimum_falls_back_to_out_of_stock():
    item = Item(sources=[source("c.ru", point(2500000, availability=OUT))])
    [day] = daily_minimums(item, "Europe/Moscow")
    assert (day["price"], day["in_stock"]) == (25000.0, False)


def test_chart_data():
    item = Item(
        baseline_price=10000,
        threshold_type=ThresholdType.RUB,
        threshold_value=9000,
        sources=[source("a.ru", point(9500, 1), point(10000, 0), point(None, 2, error="капча"))],
    )
    data = chart_data(item, "Europe/Moscow")
    assert data["threshold"] == 90
    assert data["baseline"] == 100
    [day] = data["days"]  # обе точки в один день → минимум 95 ₽
    assert (day["price"], day["store"]) == (95, "a.ru")


def test_all_time_low_ignores_suspicious_and_out_of_stock():
    from tracker.pricing import all_time_low

    item = Item(name="x")
    source = Source(item=item, url="https://a.ru/1", domain="a.ru")
    t = datetime(2026, 11, 1, tzinfo=UTC)
    source.prices = [
        PricePoint(effective_price=500, checked_at=t, availability=Availability.IN_STOCK),
        PricePoint(effective_price=100, checked_at=t, availability=Availability.OUT_OF_STOCK),
        PricePoint(
            effective_price=200, checked_at=t, suspicious=True, availability=Availability.IN_STOCK
        ),
        PricePoint(effective_price=400, checked_at=t, availability=Availability.IN_STOCK),
    ]
    low = all_time_low(item)
    assert low.price == 400 and low.source is source
    assert all_time_low(Item(name="пусто")) is None


def test_last_known_point_includes_old_manual_but_not_today():
    from tracker.models import SourceMethod, utcnow

    old_manual = point(2599900, 0, method=SourceMethod.MANUAL)
    today_manual = PricePoint(
        effective_price=2500000, checked_at=utcnow(), method=SourceMethod.MANUAL
    )
    s = source("dns-shop.ru", old_manual, point(None, 5, error="HTTP 401"), today_manual)
    assert latest_point(s) is today_manual  # старая ручная цена уже не действует
    assert last_known_point(s) is old_manual  # но как «предыдущая» подсказывается


def test_daily_minimum_carries_previous_day_until_crawl():
    """Утром до обхода — только ручная цена; минимум дня не должен её завышать."""
    from tracker.models import SourceMethod

    item = Item(name="RAM")
    item.sources = [
        source("xcom-shop.ru", point(3036700, 20)),  # 30.11 20:00 UTC = 23:00 МСК
        source("onlinetrade.ru", point(3200000, 24 + 0, method=SourceMethod.MANUAL)),
    ]
    days = daily_minimums(item, "Europe/Moscow")
    assert [(d["date"], d["price"], d["store"]) for d in days] == [
        ("2026-11-30", 30367.0, "xcom-shop.ru"),
        ("2026-12-01", 30367.0, "xcom-shop.ru"),  # вчерашняя цена xcom ещё в силе
    ]


def test_manual_price_is_not_carried_to_next_day():
    from tracker.models import SourceMethod

    item = Item(name="RAM")
    item.sources = [
        source("dns-shop.ru", point(2500000, 0, method=SourceMethod.MANUAL)),
        source("xcom-shop.ru", point(3000000, 24)),
    ]
    days = daily_minimums(item, "UTC")
    assert [(d["date"], d["price"]) for d in days] == [
        ("2026-11-30", 25000.0),
        ("2026-12-01", 30000.0),  # ручная цена дальше дня ввода не действует
    ]


def test_carried_price_survives_days_without_crawl_but_not_errors():
    from tracker.models import SourceMethod

    item = Item(name="RAM")
    xcom = source("xcom-shop.ru", point(3000000, 0))  # 30.11, потом обходов нет
    oldi = source("oldi.ru", point(2900000, 0), point(None, 30, error="капча"))
    manual = point(3500000, 24 * 5, method=SourceMethod.MANUAL)  # 05.12
    item.sources = [xcom, oldi, source("dns-shop.ru", manual)]
    days = {d["date"]: (d["price"], d["store"]) for d in daily_minimums(item, "UTC")}
    assert days["2026-11-30"] == (29000.0, "oldi.ru")
    # 05.12: xcom без новых проверок — его цена в силе; oldi после капчи — нет
    assert days["2026-12-05"] == (30000.0, "xcom-shop.ru")
