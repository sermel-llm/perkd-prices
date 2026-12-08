from pathlib import Path

import pytest

from tracker.models import Availability
from tracker.parsers import parse

FIXTURES = Path(__file__).parent / "fixtures"
IN, OUT = Availability.IN_STOCK, Availability.OUT_OF_STOCK
PRE = Availability.PREORDER


@pytest.mark.parametrize(
    ("fixture", "url", "regular", "sale", "availability"),
    [
        ("germantools_1", "https://www.germantools.ru/p/", 18494, 12021, IN),
        ("germantools_3", "https://www.germantools.ru/p/", 5214, 3911, PRE),
        ("germantools_2", "https://www.germantools.ru/p/", 10098, None, IN),
        ("technov_2", "https://technov-shop.ru/product/3070", 7500, None, IN),
        ("kns_1", "https://www.kns.ru/p/", 36518, 33198, IN),
        ("kns_2", "https://www.kns.ru/p/", 29564, 26634, IN),
        ("nix_1", "https://www.nix.ru/p", 33545, None, IN),
        ("nix_2", "https://www.nix.ru/p", 28974, None, IN),
        ("oldi_1", "https://www.oldi.ru/p", 32120, None, IN),
        ("oldi_2", "https://www.oldi.ru/p", 26590, None, IN),
        ("regard_1", "https://www.regard.ru/p", 34590, None, OUT),
        ("regard_2", "https://www.regard.ru/p", 27490, None, IN),
        ("regard_3", "https://www.regard.ru/p", 33340, None, IN),
        ("xcom-shop_1", "https://www.xcom-shop.ru/p", 32096, None, IN),
        ("xcom-shop_2", "https://www.xcom-shop.ru/p", 25768, None, IN),
    ],
)
def test_real_pages(fixture, url, regular, sale, availability):
    path = FIXTURES / f"{fixture}.html"
    if not path.exists():
        path = FIXTURES / f"{fixture}.json"  # сайты, где цена в JSON (SITE_APIS)
    html = path.read_text(encoding="utf-8")
    result = parse(url, html)
    assert result.regular_price == regular * 100
    assert result.sale_price == (sale * 100 if sale else None)
    assert result.availability == availability
