from datetime import UTC, datetime, timedelta

from tracker.models import Availability, Item, PricePoint, Source, ThresholdType
from tracker.rules import EventKind, is_suspicious, item_events

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
IN, OUT = Availability.IN_STOCK, Availability.OUT_OF_STOCK


def pt(price, days_ago=0.0, availability=IN, **kwargs):
    return PricePoint(
        effective_price=price * 100,
        checked_at=NOW - timedelta(days=days_ago),
        availability=availability,
        **kwargs,
    )


def item_with(*sources, **kwargs):
    return Item(name="SSD", sources=list(sources), **kwargs)


def src(domain, *points, fail_streak=0, last_error=None):
    return Source(
        url=f"https://{domain}/",
        domain=domain,
        prices=list(points),
        enabled=True,
        fail_streak=fail_streak,
        last_error=last_error,
    )


def kinds(item, started=NOW - timedelta(minutes=5)):
    return {e.kind for e in item_events(item, started)}


def test_is_suspicious():
    assert not is_suspicious(None, 100)
    assert not is_suspicious(1000, 1300)
    assert is_suspicious(1000, 1500)
    assert is_suspicious(1000, 500)


def test_new_all_time_low_is_urgent_and_also_a_drop():
    item = item_with(src("a.ru", pt(30000, 40), pt(28000, 1), pt(27000)))
    assert kinds(item) == {EventKind.NEW_ALL_TIME_LOW, EventKind.PRICE_DROP}
    assert EventKind.NEW_ALL_TIME_LOW.urgent and not EventKind.PRICE_DROP.urgent


def test_low_30_days_without_all_time_low():
    item = item_with(src("a.ru", pt(25000, 60), pt(29000, 10), pt(28000)))
    assert kinds(item) == {EventKind.LOW_30_DAYS, EventKind.PRICE_DROP}


def test_no_events_when_price_unchanged():
    item = item_with(src("a.ru", pt(28000, 1), pt(28000)))
    assert kinds(item) == set()


def test_first_check_is_not_an_event():
    assert kinds(item_with(src("a.ru", pt(28000)))) == set()


def test_drop_compares_item_price_across_sources():
    # раньше лучшая была 27 000 на b.ru; теперь a.ru упал до 27 500 — для товара это не снижение
    item = item_with(
        src("a.ru", pt(29000, 1), pt(27500)),
        src("b.ru", pt(27000, 1), pt(27000)),
    )
    assert kinds(item) == set()


def test_suspicious_and_out_of_stock_points_ignored():
    item = item_with(
        src("a.ru", pt(28000, 1), pt(28000)),
        src("b.ru", pt(10000, 0, suspicious=True)),
        src("c.ru", pt(20000, 0, availability=OUT)),
    )
    assert kinds(item) == set()


def test_below_threshold_percent():
    item = item_with(
        src("a.ru", pt(28000, 1), pt(25000)),
        baseline_price=2800000,
        threshold_type=ThresholdType.PERCENT,
        threshold_value=1000,  # −10% от 28 000 = 25 200
    )
    assert EventKind.BELOW_THRESHOLD in kinds(item)


def test_source_failing_reported_once_at_third_failure():
    failing = src("dns-shop.ru", fail_streak=3, last_error="HTTP 401")
    item = item_with(src("a.ru", pt(28000)), failing)
    [event] = item_events(item, NOW)
    assert event.kind == EventKind.SOURCE_FAILING
    assert "dns-shop.ru" in event.describe() and "HTTP 401" in event.describe()
    failing.fail_streak = 4
    assert item_events(item, NOW) == []


def test_describe_all_time_low():
    item = item_with(src("a.ru", pt(30000, 3), pt(27000)))
    low = next(e for e in item_events(item, NOW - timedelta(minutes=1)) if e.kind.urgent)
    assert low.describe() == "SSD: новый исторический минимум 27 000 ₽ (был 30 000 ₽)"
