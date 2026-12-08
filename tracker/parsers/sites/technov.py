"""technov-shop.ru: страница — React-приложение без цены в HTML.

Цена берётся из того же открытого JSON, который загружает сама страница:
https://technov-shop.ru/product/785 → https://technov-shop.ru/api/products/785
"""

import json
import re
from urllib.parse import urljoin

from tracker.models import Availability
from tracker.parsers.base import PriceResult

BASE = "https://technov-shop.ru"
_PRODUCT = re.compile(r"/product/(\d+)")


def technov_api_url(url: str) -> str | None:
    """Адрес JSON товара по ссылке на его страницу."""
    match = _PRODUCT.search(url)
    return f"{BASE}/api/products/{match.group(1)}" if match else None


def _product(text: str) -> dict | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    product = data.get("product") if isinstance(data, dict) else None
    return product if isinstance(product, dict) else None


def parse_technov(text: str) -> PriceResult | None:
    product = _product(text)
    if product is None or not product.get("price"):
        return None
    price = round(float(product["price"]) * 100)  # в JSON — рубли
    old = product.get("oldPrice")
    old = round(float(old) * 100) if old else None
    availability = Availability.IN_STOCK if product.get("inStock") else Availability.OUT_OF_STOCK
    if old and old > price:
        return PriceResult(regular_price=old, sale_price=price, availability=availability)
    return PriceResult(regular_price=price, availability=availability)


def technov_image(text: str) -> str | None:
    product = _product(text)
    image = product.get("image") if product else None
    return urljoin(BASE, image) if image else None
