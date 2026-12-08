import json
from pathlib import Path

import respx

from tracker.check import check_source
from tracker.models import Availability
from tracker.parsers import fetch_url, parse, site_image
from tracker.parsers.sites.technov import parse_technov

FIXTURES = Path(__file__).parent / "fixtures"
PAGE = "https://technov-shop.ru/product/785"
API = "https://technov-shop.ru/api/products/785"


def test_fetch_url_maps_page_to_api():
    assert fetch_url(PAGE) == API
    assert fetch_url("https://technov-shop.ru/catalog") == "https://technov-shop.ru/catalog"
    assert fetch_url("https://www.kns.ru/p/") == "https://www.kns.ru/p/"


def test_out_of_stock_product():
    result = parse(PAGE, (FIXTURES / "technov_1.json").read_text(encoding="utf-8"))
    assert result.regular_price == 15_200_000
    assert result.availability == Availability.OUT_OF_STOCK


def test_old_price_is_regular():
    text = json.dumps({"product": {"price": 9500, "oldPrice": 13800, "inStock": True}})
    result = parse_technov(text)
    assert (result.regular_price, result.sale_price) == (1_380_000, 950_000)


def test_not_json_or_no_price():
    assert parse_technov("<html></html>") is None
    assert parse_technov('{"product": {"price": null}}') is None


def test_site_image():
    text = (FIXTURES / "technov_1.json").read_text(encoding="utf-8")
    assert site_image(PAGE, text).startswith("https://technov-shop.ru/assets/uploads/products/")


@respx.mock
def test_check_source_downloads_api():
    respx.get(API).respond(200, text=(FIXTURES / "technov_1.json").read_text(encoding="utf-8"))
    result = check_source(PAGE)
    assert result.ok and result.price.regular_price == 15_200_000
