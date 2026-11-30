import pytest

from tracker.parsers.base import PriceResult, parse_price


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12 990 ₽", 1299000),
        ("12\xa0990\xa0₽", 1299000),
        ("12\u202f990 руб.", 1299000),
        ("1 299,50", 129950),
        ("12990.00", 1299000),
        ("от 5 490 ₽", 549000),
        (12990, 1299000),
        (1299.5, 129950),
        ("нет цены", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_price(text, expected):
    assert parse_price(text) == expected


def test_effective_price_prefers_sale():
    assert PriceResult(regular_price=1000, sale_price=900).effective_price == 900
    assert PriceResult(regular_price=1000).effective_price == 1000
